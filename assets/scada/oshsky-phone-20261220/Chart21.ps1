$ErrorActionPreference='Stop'
if($env:COMPUTERNAME -ne 'SCADA-LAB' -or (Get-NetAdapter -ea 0)){throw 'Guest only'}
$base='C:\Lab\DB20'
$bin=Get-Content "$base\bin.txt"
$d=[Environment]::GetFolderPath('MyDocuments')+'\Simple-Scada 2 (time-demo)'
$dest="$d\Projects\LAB_B\User files\chart.txt"
$clock=[cultureinfo]::InvariantCulture
$log='C:\Lab\hist26'
function ReadLabSql($q){
 $result=$q | & "$bin\mysql.exe" "--defaults-file=$base\view.ini" -N -B
 if($LASTEXITCODE){throw 'read failure'}
 return $result
}
while(!(Test-Path "$log\stop")){
 try{
  $pick='1797793534969 4 0'
  if($pick -notmatch '^([0-9]{1,18}) ([1-4]) (-?[0-9]{1,4})$'){throw 'selection'}
  $id=$Matches[1];$pump=$Matches[2];$shift=$Matches[3]
  $q=Get-Content "$PSScriptRoot\MINUTES.SQL" -Raw
  foreach($n in $id,$pump,$shift){$q=([regex]'\?').Replace($q,$n,1)}
  $rows=@(ReadLabSql $q)
  if($rows.count -ne 30){throw 'incomplete'}
  $series='';$j=0
  foreach($line in $rows){
   $v=$line -split "\t"
   if($v.count -ne 20 -or [int]$v[2] -ne $j){throw 'slot'}
   if($j -eq 0){$when=[datetimeoffset]::FromUnixTimeMilliseconds([long]$v[3]).ToLocalTime().ToString('dd.MM HH:mm')}
   $value='---'
   if($v[8] -in 'OK','PARTIAL' -and $v[16] -eq '1'){
    $x=[decimal]::Parse($v[10],$clock)
    if($x -ge 0 -and $x -le 100){$value=([int]$x).ToString('000')}
   }
   $series+=$value;$j++
  }
  $last=ReadLabSql 'select coalesce(max(observed_ms),0) from reading;'
  $stamp=[datetimeoffset]::FromUnixTimeMilliseconds([long]$last).ToLocalTime().ToString('HH:mm:ss')
  $event='Нет событий ПЧ4';$state='Нет данных о квитировании'
  $filter=if($id -eq '0'){"drive=$pump"}else{"episode_id=$id"}
  $e=ReadLabSql "select started_ms,drive,kind,coalesce(fault_code,0),coalesce(cleared_ms,0),coalesce(acknowledged_ms,0) from feed where $filter order by started_ms desc limit 1"
  if($e){
   $p=$e -split "\t"
   $whenEP=[datetimeoffset]::FromUnixTimeMilliseconds([long]$p[0]).ToLocalTime().ToString('dd.MM HH:mm:ss')
   $reason=if($p[2] -eq 'FAULT'){"Код "+$p[3]}else{$p[2]}
   $event="ПЧ$($p[1]) $whenEP $reason"
   if([long]$p[4]){$state='Восстановлен '+[datetimeoffset]::FromUnixTimeMilliseconds([long]$p[4]).ToLocalTime().ToString('HH:mm:ss')}else{$state='Активно'}
  }
  $lines=@((Get-Date -Format yyyyMMddHHmmss),"ПЧ$pump  $when  30 мин","Макс. Гц / до $stamp",$event,$state,$series,('END'+$series))
  [IO.File]::WriteAllLines("$dest.tmp",[string[]]$lines,[Text.UTF8Encoding]::new($false))
  if(Test-Path $dest){[IO.File]::Replace("$dest.tmp",$dest,"$dest.prev")}else{[IO.File]::Move("$dest.tmp",$dest)}
 }catch{Add-Content "$log\chart.err" "$((Get-Date).ToString('s')) $($_.InvocationInfo.ScriptLineNumber)"}
 Start-Sleep -Seconds 8
}
