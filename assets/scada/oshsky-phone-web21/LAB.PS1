function Prior21 {
 $n=@(querylab view 'select count(distinct seq),count(*),count(distinct seq,drive) from reading where run_id=20261221103246')
 $n
 if($LASTEXITCODE -or $n[0] -ne "3148`t12592`t12592"){throw 'previous run mismatch'}
 $ev=@(querylab view 'select episode_id,cleared_ms,acknowledged_ms from feed where episode_id in (1797839325662,1797839505709) and drive=4 and fault_code=9 and acknowledged_ms is null')
 $ev
 if($LASTEXITCODE -or $ev.Count -ne 2){throw 'previous events mismatch'}
}
function StartView {
 Assert-Phone21Offline
 $folder='C:\Lab\hist26\viewer'
 if(Test-Path $folder){throw 'Existing run'}
 Prior21
 New-Item -ItemType Directory $folder|Out-Null
 foreach($f in 'INDEX.HTM','VIEW.JS','GUARD.JS'){Copy-Item "$cd20\$f" "$folder\$f"}
 Start-Process powershell.exe -ArgumentList "-NoProfile -File $cd20\READER.PS1" -WindowStyle Hidden
 Start-Process powershell.exe -ArgumentList "-NoProfile -File $cd20\EPISODE.PS1" -WindowStyle Hidden
 Begin23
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
