# TEST_ONLY Windows PowerShell. All data and SQL callbacks stay in memory or a fresh temporary folder.
$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest
$homeTest=Join-Path ([IO.Path]::GetTempPath()) ('OshskyQueue-'+[guid]::NewGuid().ToString('N'))
$inbox=New-Item -ItemType Directory -Path "$homeTest\in"
$receipts=New-Item -ItemType Directory -Path "$homeTest\out"
$worker=Join-Path $PSScriptRoot '..\assets\scada\oshsky-phone-20261220\ArchiveBatch.ps1'
$labQueueTestState=@{ rows=@(); attempts=0; accepted=0; mode='normal' }
function Put([int]$seq,[string]$hz='35000') {
 $id="17_$seq"
 $line="Q1|$id|1700000001000|3800|4300|48000|18000|42000|16000|0|0|$hz|11000|END$id"
 [IO.File]::WriteAllText("$inbox\oshq_$id.txt",$line+"`r`n",[Text.Encoding]::ASCII)
}
$read={
 param($query)
 if($query -notmatch 'FROM oshsky_phone_test_only\.reading WHERE'){throw 'unexpected table'}
 foreach($r in $labQueueTestState.rows){
  $fields=$r.Split(',')
  if($query.Contains("($($fields[0]),$($fields[1]))")){$r}
 }
}
$write={
 param($query)
 $labQueueTestState.attempts++
 if($labQueueTestState.mode -eq 'offline'){throw 'unavailable'}
 if(!$query.StartsWith('INSERT INTO oshsky_phone_test_only.reading ')){throw 'unexpected query'}
 $tuples=[regex]::Matches(($query -split ' VALUES ')[1],'\(([^()]*)\)')
 if(!$tuples.Count -or $tuples.Count%4){throw 'invalid batch'}
 foreach($t in $tuples){$labQueueTestState.rows+= $t.Groups[1].Value}
 if($labQueueTestState.mode -eq 'lost'){throw 'lost response'}
}
function RunBatch {& $worker -Inbox $inbox.FullName -Receipts $receipts.FullName -ReadSql $read -WriteSql $write -OnFrame {$labQueueTestState.accepted++} -WarningAction SilentlyContinue}
function Reject([string]$reason){
 try {RunBatch|Out-Null;throw 'unexpected acceptance'}catch{if($_.Exception.Message -notlike "*$reason*"){throw}}
}
function Check([bool]$ok,[string]$name){if(!$ok){throw $name};"PASS $name"}
Put 1
$labQueueTestState.mode='offline'
Reject 'unavailable'
Check ((Test-Path "$inbox\oshq_17_1.txt") -and !$labQueueTestState.rows.Count) 'source survives offline'
$labQueueTestState.mode='lost'
Reject 'lost response'
Check ($labQueueTestState.rows.Count -eq 4 -and (Test-Path "$inbox\oshq_17_1.txt")) 'commit with lost response'
$labQueueTestState.mode='normal'
$r=RunBatch
Check ($r.Verified -eq 1 -and $labQueueTestState.attempts -eq 2 -and $labQueueTestState.accepted -eq 3) 'readback without second insert'
Put 1
$r=RunBatch
Check ($r.Verified -eq 1 -and @(Get-ChildItem $receipts.FullName).Count -eq 2 -and $labQueueTestState.attempts -eq 2) 'duplicate retained'
Put 1 '34000'
Reject 'Archive conflict'
Check ($labQueueTestState.rows.Count -eq 4 -and (Test-Path "$inbox\oshq_17_1.txt")) 'conflict retained'
Move-Item "$inbox\oshq_17_1.txt" "$homeTest\conflict.txt"
Put 1
$labQueueTestState.rows=$labQueueTestState.rows[0..2]
Reject 'Incomplete archive'
Check ($labQueueTestState.rows.Count -eq 3 -and (Test-Path "$inbox\oshq_17_1.txt")) 'partial preserved'
Move-Item "$inbox\oshq_17_1.txt" "$homeTest\partial.txt"
[IO.File]::WriteAllText("$inbox\oshq_17_2.txt",'Q1|17_2')
Put 3 '-'
Put 4 '0'
$r=RunBatch
Check ($r.Deferred -eq 1 -and $r.Verified -eq 2 -and (Test-Path "$inbox\oshq_17_2.txt")) 'incomplete file deferred'
Check (($labQueueTestState.rows -contains '17,3,4,1700000001000,NULL,11.000,3.800,4.300') -and ($labQueueTestState.rows -contains '17,4,4,1700000001000,0.000,11.000,3.800,4.300')) 'null distinct from zero'
