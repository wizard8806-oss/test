# Offline-only entry point. A connected interface is never authorised by this build.
function Assert-Phone21Offline {
    if ($env:COMPUTERNAME -ne 'SCADA-LAB') {throw 'Unexpected computer'}
    $volume=Get-Volume -DriveLetter $PSScriptRoot[0] -ErrorAction Stop
    if ($volume.FileSystemLabel -ne 'PHONE21') {throw 'Wrong lab media'}
    $id=(Get-CimInstance Win32_ComputerSystemProduct -ErrorAction Stop).UUID
    if (!$id -or ($id -ne (Get-Content "$PSScriptRoot\VM.ID" -Raw -ErrorAction Stop).Trim())) {
        throw 'Unexpected lab VM'
    }
    $adapters=@(Get-NetAdapter -ErrorAction Stop)
    $decision=Test-LabPreviewState -State @{
        Name=$env:COMPUTERNAME;VmId=$id;Complete=$true;Adapters=$adapters
    } -Approved @{VmId=$id}
    if ($decision -ne 'LoopbackOnly') {throw 'Network preview is not approved'}
}
function Test-Phone21Archive {
    Assert-Phone21Offline
    $rows=@(querylab view 'SELECT run_id,COUNT(DISTINCT seq),COUNT(*),COUNT(DISTINCT drive,seq) FROM reading WHERE run_id IN (20261220214935,20261221022307) GROUP BY run_id ORDER BY run_id')
    $rows
    if ($LASTEXITCODE -or $rows.Count -ne 2 -or
        $rows[0] -ne "20261220214935`t2602`t10408`t10408" -or
        $rows[1] -ne "20261221022307`t2522`t10088`t10088") {throw 'Archive mismatch'}
    querylab view 'select episode_id,drive,fault_code,started_ms,cleared_ms,acknowledged_ms from feed where drive=4 and fault_code=9 order by started_ms limit 4'
    if ($LASTEXITCODE) {throw 'Event read failed'}
}
