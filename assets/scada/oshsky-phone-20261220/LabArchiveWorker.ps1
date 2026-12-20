$ErrorActionPreference='Stop'
if($env:COMPUTERNAME -ne 'SCADA-LAB' -or (Get-NetAdapter -ea 0)){throw 'isolated guest only'}
$base='C:\Lab\DB20'
$bin=Get-Content "$base\bin.txt"
$src=[Environment]::GetFolderPath('MyDocuments')+'\Simple-Scada 2 (time-demo)\Projects\LAB_A\User files'
$log='C:\Lab\hist26'
$receiptsDir="$log\receipts"
$null=New-Item -ItemType Directory -Force -Path $receiptsDir
$lock=[IO.File]::Open("$log\lock",[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::Write,[IO.FileShare]::None)
try{
 $reader={
  param($sql)
  $sql|& "$bin\mysql.exe" "--defaults-file=$base\view.ini" -N -B 2>>"$log\db.err"
  if($LASTEXITCODE){throw 'readback error'}
 }
 $writer={
  param($sql)
  $sql|& "$bin\mysql.exe" "--defaults-file=$base\publish.ini" -N -B 2>>"$log\db.err"
  if($LASTEXITCODE){throw 'write error'}
 }
 $onframe={
  param($r,$s,$ms)
  [IO.File]::AppendAllText("$log\received.csv","$r,$s,$ms"+[environment]::NewLine)
 }
 if(!(Test-Path "$log\received.csv")){Set-Content "$log\received.csv" 'run_id,seq,observed_ms' -Encoding ascii}
 while(!(Test-Path "$log\stop")){
  try{
   if(!(Test-Path "$log\pause")){
    $r=& "$PSScriptRoot\ArchiveBatch.ps1" -Inbox $src -Receipts $receiptsDir -ReadSql $reader -WriteSql $writer -OnFrame $onframe -BatchSize 100
    Add-Content "$log\batch.log" "$(Get-Date -Format o) $($r.Verified) $($r.Deferred)"
   }
  }catch{Add-Content "$log\err.log" "$(Get-Date -Format o) $($_.Exception.Message)"}
  Start-Sleep -Milliseconds 3500
 }
}finally{$lock.Dispose()}