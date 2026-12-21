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
$script:pages=0;$script:last=513;$script:short=$false
function ReadRows($q){
 if($q -match 'GROUP BY run_id'){
  if($sparse){return "[20261221172514,514,$total,2]"}
  return "[20261221172514,$last,$($last*4),$last]"
 }
 if($q -notmatch 'run_id=20261221172514 AND seq BETWEEN (\d+) AND (\d+)'){throw 'range'}
 $count=4*([int]$Matches[2]-[int]$Matches[1]+1)
 if($sparse){$count=4}
 $script:pages++
 if($short){$count--}
 return (('[1,2,3,4,5,6,7,8],'*$count).TrimEnd(','))
}
SyncReadings
SyncReadings
if($pages -ne 2 -or $chunks.Count -ne 2){throw 'repeat'}
$script:last=514;$script:short=$true
try{SyncReadings;throw 'accepted partial group'}catch{if($_.Exception.Message -ne 'incomplete page'){throw}}
if($loaded['20261221172514'] -ne 513){throw 'advanced'}
$script:short=$false
SyncReadings
if($pages -ne 4 -or $loaded['20261221172514'] -ne 514){throw 'retry'}
'PASS 512+1, unchanged, partial, retry'


$sparse=$true;$total=7;$loaded=@{};$chunks.Clear()
try{SyncReadings;throw 'accepted incomplete'}catch{if($_.Exception.Message -ne 'incomplete run'){throw}}
$total=8
SyncReadings
if($chunks.Count -ne 2 -or $loaded['20261221172514'] -ne 514){throw 'gap'}
'PASS sparse run and partial group'
