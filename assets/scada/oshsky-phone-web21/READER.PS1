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
# Rows are append-only in this lab. Fetch only new, complete four-drive groups.
$loaded=@{}
$chunks=[Collections.Generic.List[string]]::new()
function SyncReadings {
 $index=ReadRows 'SELECT /*+ MAX_EXECUTION_TIME(3000) */ JSON_ARRAY(run_id,MAX(seq),COUNT(*),COUNT(DISTINCT seq)) FROM reading GROUP BY run_id ORDER BY run_id'
 if(!$index){if($loaded.Count){throw 'missing archive'};return}
 $runs=(ConvertFrom-Json -InputObject ('{"rows":['+$index+']}')).rows
 $seen=@{}
 foreach($entry in $runs){
  $id=[string]$entry[0]
  if($seen.ContainsKey($id)){throw 'duplicate run'}
  $seen[$id]=$true
 }
 foreach($key in $loaded.Keys){
  if($key -match '^\d{14}$' -and !$seen.ContainsKey($key)){throw 'missing series'}
 }
 foreach($entry in $runs){
  $id=[string]$entry[0];$last=[long]$entry[1]
  if($id -notmatch '^\d{14}$' -or $last -lt 1){throw 'invalid run'}
  if($last -lt [long]$loaded[$id]){throw 'series regressed'}
  # Old archives have permanent gaps. Each existing seq has four unique
  # drives (lab PK). Invalidate cached pages on a late backfill.
  $n=[long]$entry[3]
  if($n -lt 1 -or $n -gt $last){throw 'invalid sequence count'}
  if([long]$entry[2] -ne 4*$n){throw 'incomplete run'}
  $sparse=$n -ne $last
  if($loaded.ContainsKey($id) -and $n -ne [long]$loaded["n$id"]+$last-[long]$loaded[$id]){
   $loaded.Clear();$chunks.Clear();throw 'archive changed, rebuilding'
  }
  while([long]$loaded[$id] -lt $last){
   if(Test-Path "$root\stop"){throw 'reader stopped'}
   $lo=1+[long]$loaded[$id];$hi=[math]::Min([long]($lo+511),$last)
   $page=ReadRows "SELECT /*+ MAX_EXECUTION_TIME(5000) */ JSON_ARRAY(observed_ms,run_id,seq,drive,hz,amps,pressure_bar,accepted_bar) FROM reading WHERE run_id=$id AND seq BETWEEN $lo AND $hi ORDER BY seq,drive"
   $count=([regex]::Matches([string]$page,'\[')).Count
   if($count%4 -or (!$sparse -and $count -ne 4*($hi-$lo+1))){throw 'incomplete page'}
   if($count){
    # SQL orders by sequence, drive. A quartet must also share its timestamp.
    $records=[regex]::Matches($page,'\[(\d+),\s*(\d+),\s*(\d+),\s*(\d+),')
    if($records.Count -ne $count){throw 'invalid quartet'}
    $prior=$lo-1
    for($j=0;$j -lt $count;$j+=4){
     $first=$records[$j].Groups
     $seq=[long]$first[3].Value
     if($seq -le $prior -or $seq -gt $hi){throw 'invalid sequence'}
     $prior=$seq
     for($d=0;$d -lt 4;$d++){
      $g=$records[$j+$d].Groups
      if($g[1].Value -ne $first[1].Value -or $g[2].Value -ne $id -or
         [long]$g[3].Value -ne $seq -or [int]$g[4].Value -ne ($d+1)){throw 'invalid quartet'}
     }
    }
    $chunks.Add($page)
   }
   $loaded["n$id"]=[long]$loaded["n$id"]+$count/4
   $loaded[$id]=$hi
  }
  if($loaded["n$id"] -ne $n){$loaded.Clear();$chunks.Clear();throw 'changed page count'}
 }
}
while(!(Test-Path "$root\stop")){
 try{
  Assert-Phone21Offline
  $at=[datetimeoffset]::Now.ToUnixTimeMilliseconds()
  SyncReadings
  $events=ReadRows 'SELECT /*+ MAX_EXECUTION_TIME(3000) */ JSON_ARRAY(episode_id,drive,kind,fault_code,started_ms,cleared_ms,acknowledged_ms) FROM feed ORDER BY started_ms DESC,episode_id DESC'
  $rows=$chunks -join ','
  $file="$out\PAST.JS"
  [IO.File]::WriteAllText("$file.tmp","snapshot({at:$at,events:[$events],rows:[$rows]});",$enc)
  if(Test-Path $file){[IO.File]::Replace("$file.tmp",$file,"$file.prev")}else{[IO.File]::Move("$file.tmp",$file)}
 }catch{Add-Content "$root\viewer.err" "$(Get-Date -Format o) $($_.Exception.GetType().Name) $($_.Exception.Message)"}
 Start-Sleep -Seconds 9
}