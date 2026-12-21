# Isolated child PowerShell. Never invokes VMware or production helpers.
$ErrorActionPreference='Stop'
$dir=Join-Path $env:TEMP ('launch-'+[guid]::NewGuid().ToString('N'))
$home21=Join-Path $dir Phone21
New-Item -ItemType Directory $home21,(Join-Path $dir TEST_ONLY)|Out-Null
Set-Content "$dir\TEST_ONLY\Oshsky.vmx" 'changed'
Set-Content "$home21\HostH.ps1" "Set-Content '$dir\called' 'unexpected'"
Set-Content "$home21\Phone21H.iso" 'fixture'
$body=Get-Content "$PSScriptRoot\Invoke-OshskyPhoneLab.ps1" -Raw
$body=$body.Replace('Local\OshskyPhoneTESTONLY21','Local\'+[guid]::NewGuid())
foreach($item in 'HostH.ps1','Phone21H.iso'){
 $hash=(Get-FileHash "$home21\$item").Hash
 $old=if($item -like '*.iso'){'44449525926e49a034daa6b5bcea37cd5ece6fa46b9fd0ae26917494cae2ce6a'}else{[regex]::Match(($body -split '\$helpers=@')[1],"H='([a-f0-9]{64})'").Groups[1].Value}
 $body=$body.Replace($old,$hash)
}
$body=$body.Replace('$running=@(Get-Process vmware-vmx,vmplayer,vmware -ErrorAction SilentlyContinue)','$running=@()')
Set-Content "$dir\probe.ps1" $body -Encoding UTF8
foreach($verb in 'Status','Check','Start'){
 $p=Start-Process "$PSHOME\powershell.exe" -ArgumentList "-NoProfile -File `"$dir\probe.ps1`" -Home21 `"$home21`" -Action $verb" -WindowStyle Hidden -RedirectStandardOutput "$dir\$verb.out" -RedirectStandardError "$dir\$verb.err" -PassThru -Wait
 $row=Get-Content "$home21\journal.txt" -Tail 1|ConvertFrom-Json
 if(($p.ExitCode -eq 0) -ne ($verb -eq 'Status') -or $row.stage -ne 'VMX differs' -or $row.action -ne $verb -or (Test-Path "$dir\called")){throw "$verb unexpected exit $($p.ExitCode) or stage"}
 "$verb exit $($p.ExitCode), VMX differs, no helper"
}
