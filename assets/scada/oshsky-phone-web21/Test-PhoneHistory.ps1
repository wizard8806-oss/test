# Offline fixtures only. Do not load guest SQL helpers.
$ErrorActionPreference='Stop'
$script:launches=0
function Begin23 { $script:launches++ }
. "$PSScriptRoot\LAB.PS1"
function Assert-Phone21Offline {}
function querylab($key,$query){
 if($key -ne 'view' -or $query -notmatch '^select '){throw 'unexpected query'}
 $script:LASTEXITCODE=0
 $script:fixture
}
$fixture=@(
 foreach($series in '20261220173956 1513 1 1874','20261220182101 1478 1 1601','20261220213432 99 14 123','20261220214935 2602 1 2602','20261221022307 2522 1 2522','20261221103246 3148 1 3148','20261221135305 1772 1 1772','20261221172514 2633 1 2633','20261221190726 1400 1 1400'){
  $id,$n,$first,$last=$series.Split(' ')
  for($i=0;$i -lt [int]$n;$i++){
   $seq=if($i -eq ([int]$n-1)){$last}else{[int]$first+$i}
   "$id`t$seq`t1797870205136`t1797870205136`t4`t4`t1,2,3,4"
  }
 }
)
Confirm-PhoneHistory
$good=$fixture[0]
foreach($bad in $good.Replace('1,2,3,4','1,2,2,4'),$good.Replace("5136`t4","5137`t4"),$fixture[1]){
 $fixture[0]=$bad
 try{Confirm-PhoneHistory;throw 'bad history accepted'}catch{if($_.Exception.Message -notmatch 'invalid history|unexpected sequence'){throw}}
}
'PASS invalid drive, timestamp and duplicate'

function Assert-PhonePublisherIdle {
 if($script:busy){throw 'Publisher running'}
}
function Check-Rejection($cause){
 try{Begin23;throw 'Launch unexpectedly allowed'}
 catch{if($_.Exception.Message -ne $cause){throw}}
}
$script:PhoneArchiveReady=$false
Check-Rejection 'Archive not ready'
$script:PhoneArchiveReady=$true
$script:busy=$true
Check-Rejection 'Publisher running'
$script:busy=$false
Check-Rejection 'unexpected sequence 20261220173956/2'
if($script:launches){throw 'Invalid launch'}
$fixture[0]=$good
Begin23
Check-Rejection 'Archive not ready'
if($script:launches -ne 1){throw 'Launch count'}
'PASS blocked early, active, corrupt and repeated launch'

# No actual SQL, process start, or guest paths.
function Prior21 {}
function Assert-PhonePublisherIdle {}
function Get-PhoneRunRoot { $script:scratch }
function Start-Process { $script:starts++; if($script:starts -eq $script:failAt){throw 'worker failure'} }
function Confirm-PhoneHistory {
 $script:checks++
 if($script:checks -eq $script:badAt){throw 'damaged quartet'}
}
$script:scratch=Join-Path $env:TEMP ('view-'+[guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $scratch|Out-Null
$cd20=$PSScriptRoot
$script:PhoneArchiveReady=$true
$script:checks=0;$script:badAt=1;$script:starts=0
if(!(Get-Content "$PSScriptRoot\LAB.PS1" -Raw).Contains('Get-PhoneRunRoot')){throw 'unguarded fixed guest folder'}
try{StartView;throw 'accepted invalid history'}catch{if($_.Exception.Message -ne 'damaged quartet'){throw}}
if($starts -or (Test-Path "$scratch\viewer")){throw 'effects before check'}
$script:failAt=2
try{StartView;throw 'missing worker failure'}catch{if($_.Exception.Message -ne 'worker failure'){throw}}
if((Test-Path "$scratch\viewer") -or !(Get-ChildItem $scratch -Filter 'failed-*')){throw 'failed attempt not preserved'}
$script:badAt=$script:checks+2
try{StartView;throw 'second check missing'}catch{if($_.Exception.Message -ne 'damaged quartet'){throw}}
if(Test-Path "$scratch\viewer"){throw 'late failure blocked retry'}
StartView
if($script:launches -ne 2 -or !(Test-Path "$scratch\viewer\INDEX.HTM")){throw 'retry failed'}
'PASS early and late history rejection, worker failure, retained attempt and retry'
