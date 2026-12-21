# Offline checks using the actual parser and page loop without MySQL or any adapter.
$ErrorActionPreference='Stop'
$source=Get-Content "$PSScriptRoot\READER.PS1" -Raw
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput($source,[ref]$tokens,[ref]$errors)
if($errors){throw $errors[0]}
$fn=$ast.FindAll({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'SyncReadings'},$true)
if($fn.Count -ne 1){throw 'missing SyncReadings'}
. ([scriptblock]::Create($fn[0].Extent.Text))
$loaded=@{};$chunks=[Collections.Generic.List[string]]::new()
$root=Join-Path $env:TEMP ([guid]::NewGuid().ToString())
$script:pages=0
$script:index=@{}
$run='20261221190726'
function ReadRows($q){
 if($fail){throw '3024'}
 if($q -match 'GROUP BY run_id'){
  return (@(foreach($id in $indexModel.Keys){
    $seq=$indexModel[$id]
    "[$id,$($seq[-1]),$($seq.Count*4),$($seq.Count)]"
  }) -join ',')
 }
 if($q -notmatch 'run_id=(\d+) AND seq BETWEEN (\d+) AND (\d+)'){throw 'range'}
 $key=$Matches[1];$lo=[int]$Matches[2];$hi=[int]$Matches[3]
 if($hi-$lo -ge 512){throw 'oversize'}
 $script:pages++
 if($emptyPage){return ''}
 $values=foreach($i in $indexModel[$key]){
  if($i -lt $lo -or $i -gt $hi){continue}
  foreach($d in 1..4){
   if($partial -and $d -eq 4){continue}
   $drive=if($duplicate -and $d -eq 4){3}else{$d}
   "[1797870205000,$key,$i,$drive,0,0,3.8,4.3]"
  }
 }
 return ($values -join ',')
}
function Reject($why){
 try{SyncReadings}catch{if($_.Exception.Message -eq $why){return};throw}
 throw "accepted $why"
}
$indexModel=@{}
SyncReadings
$indexModel[$run]=1..512
SyncReadings
if($pages -ne 1 -or $loaded[$run] -ne 512){throw '512'}
$indexModel[$run]=1..513
$duplicate=$true;Reject 'invalid quartet';$duplicate=$false
$partial=$true;Reject 'incomplete page';$partial=$false
$emptyPage=$true;Reject 'incomplete page';$emptyPage=$false
if($loaded[$run] -ne 512){throw 'advanced'}
SyncReadings
SyncReadings
if($pages -ne 5 -or $chunks.Count -ne 2 -or $loaded[$run] -ne 513){throw 'retry'}
$indexModel[$run]=1..512;Reject 'series regressed'
$indexModel[$run]=1..513
$fail=$true;Reject '3024';$fail=$false
foreach($i in 1..8){$indexModel["2026122119071$i"]=@(14,16,514)}
SyncReadings
$n=$pages;SyncReadings
if($pages -ne $n -or $chunks.Count -ne 18){throw 'repeat nine'}
$indexModel[$run]=1..514;SyncReadings
if($pages -ne $n+1){throw 'append'}
$indexModel.Remove('20261221190718');Reject 'missing series'
$indexModel['20261221190718']=@(14,15,16,514)
Reject 'archive changed, rebuilding'
SyncReadings
if($loaded['n20261221190718'] -ne 4){throw 'backfill'}
$indexModel=@{};Reject 'missing archive'
'PASS empty, 1/9 runs, 512/513, duplicate drive, missing page, partial, retry, regression, 3024, loss, backfill'
