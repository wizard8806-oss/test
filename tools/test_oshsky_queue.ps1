# Only called against the temporary container created by test_oshsky_phone_history.py.
param([string]$Batch, [string]$Container, [string]$Inbox, [string]$Receipts, [string]$Phase)
$ErrorActionPreference = 'Stop'
if ($Container -cnotmatch '^[a-f0-9]{64}$') { throw 'Missing test container' }
function Invoke-LabMySql([string]$UserName, [string]$Statement) {
    $env:MYSQL_PWD = if ($UserName -eq 'viewer') { $env:TEST_VIEW } else { $env:TEST_INSERT }
    $Statement | docker exec -i -e MYSQL_PWD $Container mysql --protocol=SOCKET -u $UserName -B -N -r
    if ($LASTEXITCODE -ne 0) { throw 'MySQL failed' }
}
$params = @{
    Inbox=$Inbox; Receipts=$Receipts; BatchSize=500
    OnFrame={
        param($RunId, $Number, $Observed)
        [IO.File]::AppendAllText((Join-Path (Split-Path $Inbox) 'received.csv'), "$RunId,$Number,$Observed`n")
    }
    ReadSql={ param($statement) Invoke-LabMySql 'viewer' $statement }
    WriteSql={
        param($statement)
        if ($Phase -eq 'outage') { throw 'test: outage' }
        Invoke-LabMySql 'writer' $statement
        if ($Phase -eq 'lost') { throw 'test: lost reply' }
    }
}
try {
    $count = 0
    do {
        $batchResult = & $Batch @params
        $count += $batchResult.Verified
    } while ($batchResult.Verified -gt 0)
    if ($Phase -ne 'replay') { throw "Unexpected success: $Phase" }
    Write-Output "verified=$count deferred=$($batchResult.Deferred)"
} catch {
    if (($Phase -eq 'outage' -and $_.Exception.Message -eq 'test: outage') -or
        ($Phase -eq 'lost' -and $_.Exception.Message -eq 'test: lost reply') -or
        ($Phase -eq 'conflict' -and $_.Exception.Message -like 'Archive conflict at *') -or
        ($Phase -eq 'partial' -and $_.Exception.Message -like 'Incomplete archive at *')) {
        Write-Output "expected=$Phase"
    } else { throw }
}
