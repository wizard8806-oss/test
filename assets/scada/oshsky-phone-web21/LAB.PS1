function Confirm-PhoneHistory {
 Assert-Phone21Offline
 $prior=@{
  '20261220173956'=1513; '20261220182101'=1478; '20261220213432'=99
  '20261220214935'=2602; '20261221022307'=2522; '20261221103246'=3148
  '20261221135305'=1772; '20261221172514'=2633; '20261221190726'=1400
 }
 $sql='select run_id,seq,min(observed_ms),max(observed_ms),count(*),count(observed_ms),group_concat(drive order by drive) from reading where run_id in ('+($prior.Keys -join ',')+') group by run_id,seq order by run_id,seq'
 $rows=@(querylab view $sql)
 if($LASTEXITCODE){throw 'history query failed'}
 $bounds=@{'20261220173956'=@(1,1874);'20261220182101'=@(1,1601);'20261220213432'=@(14,123)}
 $last=@{}; $first=@{}; $count=@{}
 foreach($line in $rows){
  $v=$line -split "`t"
  $id=$v[0]; $seq=[long]$v[1]
  if($v.Count -ne 7 -or !$prior.ContainsKey($id) -or $v[2] -notmatch '^\d{13}$' -or $v[2] -ne $v[3] -or $v[4] -ne '4' -or $v[5] -ne '4' -or $v[6] -ne '1,2,3,4'){throw "invalid history $id/$seq"}
  if(!$last.ContainsKey($id)){$first[$id]=$seq}
  if($seq -le [long]$last[$id]){throw "unexpected sequence $id/$seq"}
  if($seq -ne (1+[long]$last[$id]) -and !$bounds.ContainsKey($id)){throw "history gap $id/$seq"}
  $last[$id]=$seq; $count[$id]++
 }
 foreach($id in $prior.Keys){
  if($bounds.ContainsKey($id) -and ($first[$id] -ne $bounds[$id][0] -or $last[$id] -ne $bounds[$id][1])){throw "history bounds $id"}
  if($count[$id] -ne $prior[$id]){throw "history count $id"}
 }
 'Nine series checked'
}
function Export-PhoneQueue([string]$RunId){
 Assert-Phone21Offline
 if($RunId -notmatch '^\d{14}$'){throw 'run id required'}
 $root='C:\Lab\hist26'
 $out=Join-Path $root ("proof-"+$RunId+'-'+[datetime]::UtcNow.Ticks)
 New-Item -ItemType Directory -Path $out -ErrorAction Stop|Out-Null
 $rows=@(querylab view "select seq,observed_ms,drive from reading where run_id=$RunId order by seq,drive")
 if($LASTEXITCODE -or !$rows.Count){throw 'queue SQL unavailable'}
 $rows|ForEach-Object {
  $v=$_ -split "`t"
  [pscustomobject]@{run_id=$RunId;seq=$v[0];observed_ms=$v[1];drive=$v[2]}
 }|Export-Csv "$out\sql.csv" -NoTypeInformation -Encoding UTF8
 Import-Csv "$root\received.csv" -ErrorAction Stop|Where-Object run_id -eq $RunId|Select-Object run_id,seq,observed_ms|Export-Csv "$out\received.csv" -NoTypeInformation -Encoding UTF8
 Select-String -Path "$d\logs\server-log.txt" -Pattern "TEST_ONLY Q $RunId (\d+) (\d{13})" -AllMatches -ErrorAction Stop|ForEach-Object {
  foreach($hit in $_.Matches){
   [pscustomobject]@{run_id=$RunId;seq=$hit.Groups[1].Value;observed_ms=$hit.Groups[2].Value}
  }
 }|Export-Csv "$out\published.csv" -NoTypeInformation -Encoding UTF8
 $out
}
function Prior21 {
 $n=@(querylab view 'select count(distinct seq),count(*),count(distinct seq,drive) from reading where run_id=20261221103246')
 $n
 if($LASTEXITCODE -or $n[0] -ne "3148`t12592`t12592"){throw 'previous run mismatch'}
 $ev=@(querylab view 'select episode_id,cleared_ms,acknowledged_ms from feed where episode_id in (1797839325662,1797839505709) and drive=4 and fault_code=9 and acknowledged_ms is null')
 $ev
 if($LASTEXITCODE -or $ev.Count -ne 2){throw 'previous events mismatch'}
}
# Capture the original, hash-checked guest launcher before installing the guard.
if(Get-Command Begin23 -CommandType Function -ErrorAction SilentlyContinue){
 if(Get-Variable PhonePublisher -Scope Script -ErrorAction SilentlyContinue){throw 'Use a fresh session'}
 $script:PhonePublisher=(Get-Command Begin23 -CommandType Function).ScriptBlock
 function Begin23 {
  Assert-Phone21Offline
  if(!$script:PhoneArchiveReady){throw 'Archive not ready'}
  Assert-PhonePublisherIdle
  Confirm-PhoneHistory
  $script:PhoneArchiveReady=$false
  & $script:PhonePublisher
 }
}
function Assert-PhonePublisherIdle {
 if((Get-Process Server,Client,Editor -ErrorAction SilentlyContinue) -or !(Get-Process mysqld -ErrorAction SilentlyContinue)){throw 'Check applications'}
 if(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction Stop|Where-Object CommandLine -match '(BRIDGE|CHART|WORK|OLD)\.PS1'){throw 'Publisher running'}
 if(Test-Path 'C:\Lab\hist26\stop'){throw 'Closed series'}
}
function Get-PhoneRunRoot { 'C:\Lab\hist26' }
function StartView {
 Assert-Phone21Offline
 if(!$script:PhoneArchiveReady){throw 'Archive not ready'}
 Assert-PhonePublisherIdle
 $root=Get-PhoneRunRoot
 $folder=Join-Path $root viewer
 if(Test-Path -LiteralPath $folder){throw 'Existing run'}
 Prior21
 Confirm-PhoneHistory
 $attempt=[guid]::NewGuid().ToString('N')
 $signal=Join-Path $root "cancel-$attempt"
 $priorSignal=$env:PHONE21_CANCEL
 $workers=@()
 $created=$false
 try{
  New-Item -ItemType Directory -Path $folder -ErrorAction Stop|Out-Null
  $created=$true
  foreach($f in 'INDEX.HTM','VIEW.JS','GUARD.JS'){Copy-Item -LiteralPath "$cd20\$f" -Destination "$folder\$f" -ErrorAction Stop}
  $env:PHONE21_CANCEL=$signal
  foreach($name in 'READER','EPISODE'){
   $workers+=@(Start-Process powershell.exe -ArgumentList "-NoProfile -File $cd20\$name.PS1" -WindowStyle Hidden -PassThru -ErrorAction Stop)
  }
  Begin23
 }catch{
  if($created){
   New-Item -ItemType File -Path $signal -ErrorAction Stop|Out-Null
   foreach($worker in $workers){
    if(!$worker.WaitForExit(30000)){throw "Cancellation pending, keep current files. PID $($worker.Id)"}
   }
   if(!$script:PhoneArchiveReady){throw 'Publisher attempted. Preserve queue and inspect Server before recovery.'}
   Rename-Item -LiteralPath $folder -NewName "failed-$attempt" -ErrorAction Stop
  }
  throw
 }finally{$env:PHONE21_CANCEL=$priorSignal}
}
function Look21{
 Assert-Phone21Offline
 $folder='C:\Lab\hist26\viewer'
 $edge="$([Environment]::GetFolderPath('ProgramFilesX86'))\Microsoft\Edge\Application\msedge.exe"
 Start-Process $edge -ArgumentList "--user-data-dir=$folder\profile --no-first-run --disable-background-networking --app=file:///C:/Lab/hist26/viewer/INDEX.HTM --window-size=405,720"
}
function VStat{
 cls
 Get-ChildItem C:\Lab\hist26\viewer -File | Format-Table Name,Length,LastWriteTime
 Get-Content C:\Lab\hist26\viewer.err -Tail 2 -ea 0
 Get-Content C:\Lab\hist26\errors.txt -Tail 2 -ea 0
 Status21
}
