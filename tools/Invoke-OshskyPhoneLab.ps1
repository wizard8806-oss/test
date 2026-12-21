# Host only. No guest credentials or input. Finish is allowed after guest shutdown.
[CmdletBinding()]
param(
 [Parameter(Mandatory)][string]$Home21,
 [ValidateSet('H','I','J','K')][string]$Media='H',
 [ValidateSet('Check','Start','Status','Finish')][string]$Action='Status'
)
$ErrorActionPreference='Stop'
$Home21=(Resolve-Path -LiteralPath $Home21).Path
$vm=Join-Path (Split-Path $Home21) 'TEST_ONLY'
$vmx=Join-Path $vm 'Oshsky.vmx'
$original='8d10943a270acaa2582d47df2ec7df87fd5c20b192cc6ebf8141c27cc548383b'
$helper=Join-Path $Home21 "Host$Media.ps1"
$iso=Join-Path $Home21 "Phone21$Media.iso"
$expected=@{
 K='44883f3d344007b9cf9f229d2728cf3f1480bf14d758406021e871cdf7717db2'
 H='44449525926e49a034daa6b5bcea37cd5ece6fa46b9fd0ae26917494cae2ce6a'
 I='579ecdcbcb2b3ae26065756b914a3589609f8022ff1e465f3e7b2db41a4f20d4'
 J='3ecd1e3afc4173d91e0527a092da9401af5d0cbfdeeba0363f8095692a0acb5e'
}
$helpers=@{
 K='36a8249e7c5da37ec1fe443a8e8e924ea3cc67ccd978854b67ba8be47bcc1ed4'
 H='aa5aaa5cafa5555c8b9912396ff467f2236097fcb20aa54b6fa14e20ab326f1f'
 I='7289df9ece09990c262f246a4703763f1170740831d80dd6a07495d8483bf2ac'
 J='76b7e0cdf765814abdba2a50b9ded39d25872d52a826b3e84a0bb4d5b17c4a6e'
}
$lock=[Threading.Mutex]::new($false,'Local\OshskyPhoneTESTONLY21')
$owned=$false
$clock=[diagnostics.stopwatch]::StartNew()
$last='none'
function Show-Stage($stage,$next){
 $record=[pscustomobject]@{time=Get-Date -Format o;media=$Media;action=$Action;last=$last;stage=$stage;elapsed_s=[math]::Round($clock.Elapsed.TotalSeconds,2);next=$next}
 $record|ConvertTo-Json -Compress|Add-Content -LiteralPath (Join-Path $Home21 'journal.txt') -Encoding UTF8
 $record
}
try{
 try{$owned=$lock.WaitOne(0)}catch [Threading.AbandonedMutexException]{$owned=$true}
 if(!$owned){throw 'Another host operation is active'}
 if((Get-FileHash $helper).Hash -ne $helpers[$Media] -or (Get-FileHash $iso).Hash -ne $expected[$Media]){throw 'Media or launcher mismatch'}
 $last='media checked'
 $running=@(Get-Process vmware-vmx,vmplayer,vmware -ErrorAction SilentlyContinue)
 $busy=@(Get-ChildItem $vm -Filter '*.lck')
 if($running.Count -or $busy.Count){
  Show-Stage 'VMware or lock present' 'Inspect console and owner. Close clients, drain queue, Stop21, verify SQL shutdown, then shut down Windows in guest.'
  if($Action -ne 'Status'){throw 'Busy. No action taken'}
  return
 }
 if((Get-FileHash $vmx).Hash -ne $original){
  if($Action -ne 'Finish'){Show-Stage 'VMX differs' 'Review closed guest and mounted media before Finish';if($Action -ne 'Status'){throw 'VMX differs'};return}
  $cfg=Get-Content $vmx -Raw
  if(!$cfg.Contains($iso) -or $cfg -notmatch '(?im)^softPowerOff\s*=\s*"TRUE"' -or (Get-ChildItem $vm -Filter '*.vmss')){throw 'Normal shutdown and selected medium required'}
  & $helper Detach
 }
 & $helper Check
 $last='VM offline, initial VMX, checked ISO'
 if($Action -ne 'Start'){Show-Stage 'offline' 'Start with interactive guest access available';return}
 Show-Stage 'starting' 'Observe VMware console'
 & $helper Start
 while($clock.Elapsed.TotalSeconds -lt 120){
  if((Get-Process vmware-vmx -ErrorAction SilentlyContinue) -and (Test-Path "$vmx.lck")){
   $last='VMX process and guest lock'
   Show-Stage 'power on' 'Check Windows console. Sign in locally if prompted. Guest readiness unknown.'
   return
  }
  Start-Sleep -Seconds 2
 }
 throw 'No VMX and lock confirmation within 120s. Inspect before retry.'
}finally{if($owned){$lock.ReleaseMutex()};$lock.Dispose()}
