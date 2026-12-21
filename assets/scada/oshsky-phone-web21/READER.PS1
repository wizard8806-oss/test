$ErrorActionPreference='Stop'
. "$PSScriptRoot\POLICY.PS1"
. "$PSScriptRoot\GUARD.PS1"
Assert-Phone21Offline
$root='C:\Lab\hist26'
$out="$root\viewer"
$bin=Get-Content 'C:\Lab\DB20\bin.txt'
$enc=[Text.UTF8Encoding]::new($false)
function ReadRows([string]$sql){
 $data=$sql | & "$bin\mysql.exe" '--defaults-file=C:\Lab\DB20\view.ini' -N -B --connect-timeout=3 2>>"$root\reader.err"
 if($LASTEXITCODE){throw 'reader'}
 return ($data -join ',')
}
while(!(Test-Path "$root\stop")){
 try{
  Assert-Phone21Offline
  $events=ReadRows 'SELECT /*+ MAX_EXECUTION_TIME(3000) */ JSON_ARRAY(episode_id,drive,kind,fault_code,started_ms,cleared_ms,acknowledged_ms) FROM feed ORDER BY started_ms DESC,episode_id DESC LIMIT 100'
  $rows=ReadRows 'SELECT /*+ MAX_EXECUTION_TIME(5000) */ JSON_ARRAY(observed_ms,run_id,seq,drive,hz,amps,pressure_bar,accepted_bar) FROM reading WHERE run_id=20261220214935 OR run_id=(SELECT MAX(run_id) FROM reading) OR run_id=20261221103246 ORDER BY observed_ms,run_id,seq,drive'
  $at=[datetimeoffset]::Now.ToUnixTimeMilliseconds()
  $file="$out\PAST.JS"
  [IO.File]::WriteAllText("$file.tmp","snapshot({at:$at,events:[$events],rows:[$rows]});",$enc)
  if(Test-Path $file){[IO.File]::Replace("$file.tmp",$file,"$file.prev")}else{[IO.File]::Move("$file.tmp",$file)}
 }catch{Add-Content "$root\viewer.err" "$(Get-Date -Format o) $($_.Exception.GetType().Name) $($_.Exception.Message)"}
 Start-Sleep -Seconds 12
}