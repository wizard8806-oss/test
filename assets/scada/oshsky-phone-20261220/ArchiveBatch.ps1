# TEST_ONLY. One pass, one consumer. Run outside both SCADA timers.
# ReadSql: one raw line per returned row, no header. Both callbacks must throw on error.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Inbox,
    [Parameter(Mandatory)][string]$Receipts,
    [Parameter(Mandatory)][scriptblock]$ReadSql,
    [Parameter(Mandatory)][scriptblock]$WriteSql,
    [scriptblock]$OnFrame,
    [ValidateRange(1,500)][int]$BatchSize = 100
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$source = (Get-Item -LiteralPath $Inbox).FullName
$destination = (Get-Item -LiteralPath $Receipts).FullName
if ($source -eq $destination) { throw 'Use a separate receipt directory' }
$table = 'oshsky_phone_test_only.reading'
$pending = [ordered]@{}
$deferred = 0

function Convert-LabValue([string]$Text) {
    if ($Text -ceq '-') { return 'NULL' }
    if ($Text -cnotmatch '\A-?(0|[1-9][0-9]{0,9})\z') { throw 'Invalid measurement' }
    return ([decimal]$Text / 1000).ToString('0.000', [Globalization.CultureInfo]::InvariantCulture)
}

# A completed file has one terminated line with its key at both ends.
foreach ($file in Get-ChildItem -LiteralPath $source -Filter 'oshq_*.txt' -File | Sort-Object LastWriteTimeUtc, Name) {
    if ($pending.Count -ge $BatchSize) { break }
    try {
        if ($file.Name -cnotmatch '\Aoshq_([1-9][0-9]{0,18})_(0|[1-9][0-9]{0,18})\.txt\z' -or
            $file.Length -gt 512) { throw 'Invalid queue file' }
        $run = [long]$Matches[1]
        $seq = [long]$Matches[2]
        $id = "${run}_$seq"
        $raw = [IO.File]::ReadAllText($file.FullName)
        if ($raw -cnotmatch '\A[^\r\n]+\r?\n\z') { throw 'Unfinished line' }
        $fields = $raw.TrimEnd([char[]]"`r`n").Split('|')
        if ($fields.Count -ne 14 -or $fields[0] -cne 'Q1' -or $fields[1] -cne $id -or
            $fields[13] -cne "END$id" -or $fields[2] -cnotmatch '\A[1-9][0-9]{12}\z') {
            throw 'Invalid frame or footer'
        }
        $stamp = [long]$fields[2]
        if ($stamp -gt [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()) { throw 'Future sample' }
        $values = @(foreach ($value in $fields[3..12]) { Convert-LabValue $value })
        $rows = foreach ($drive in 1..4) {
            $i = 2 * $drive
            $run, $seq, $drive, $stamp, $values[$i], $values[$i+1], $values[0], $values[1] -join ','
        }
        $pending[$id] = @{ Path=$file.FullName; Name=$file.Name; Raw=$raw; Rows=$rows;
                           Key="($run,$seq)"; Run=$run; Seq=$seq; Stamp=$stamp }
    } catch {
        $deferred++
        Write-Warning ("Pending {0}: {1}" -f $file.Name, $_.Exception.Message)
    }
}

function Get-LabRows {
    $keys = ($pending.Values | ForEach-Object { $_.Key }) -join ','
    $sql = "SELECT CONCAT_WS(',',run_id,seq,drive,observed_ms," +
        "IFNULL(CAST(hz AS CHAR),'NULL'),IFNULL(CAST(amps AS CHAR),'NULL')," +
        "IFNULL(CAST(pressure_bar AS CHAR),'NULL'),IFNULL(CAST(accepted_bar AS CHAR),'NULL')) " +
        "FROM $table WHERE (run_id,seq) IN ($keys);"
    $stored = @{}
    foreach ($row in (& $ReadSql $sql)) {
        if ($row -cnotmatch '\A([0-9]+),([0-9]+),([1-4]),') { throw 'Unexpected MySQL output' }
        $key = $Matches[1] + '_' + $Matches[2]
        $driveBit = 1 -shl ([int]$Matches[3] - 1)
        if (-not $pending.Contains($key) -or $pending[$key].Rows -cnotcontains $row) {
            throw "Archive conflict at $key"
        }
        if ([int]$stored[$key] -band $driveBit) { throw "Repeated drive at $key" }
        $stored[$key] = [int]$stored[$key] -bor $driveBit
    }
    foreach ($key in $stored.Keys) {
        if ($stored[$key] -ne 15) { throw "Incomplete archive at $key" }
    }
    return $stored
}

$verified = 0
if ($pending.Count) {
    if ($OnFrame) {
        # Log receipt independently of SQL. Redeliveries are expected after a failure.
        foreach ($item in $pending.Values) {
            $null = & $OnFrame $item.Run $item.Seq $item.Stamp
        }
    }
    # Recover a commit even if a previous process never saw its response.
    $stored = Get-LabRows
    $tuples = foreach ($key in $pending.Keys) {
        if (-not $stored.ContainsKey($key)) {
            foreach ($row in $pending[$key].Rows) { "($row)" }
        }
    }
    if ($tuples) {
        $sql = "INSERT INTO $table (run_id,seq,drive,observed_ms,hz,amps,pressure_bar,accepted_bar) VALUES " +
            ($tuples -join ',') + ';'
        $null = & $WriteSql $sql
        $stored = Get-LabRows
    }
    foreach ($key in $pending.Keys) {
        if (-not $stored.ContainsKey($key)) { throw "No readback for $key" }
        $item = $pending[$key]
        if ([IO.File]::ReadAllText($item.Path) -cne $item.Raw) { throw "Changed frame $key" }
        $target = Join-Path $destination $item.Name
        if ([IO.File]::Exists($target)) {
            # Keep duplicate deliveries for audit. Never overwrite a receipt.
            $target += '.duplicate-' + [Guid]::NewGuid().ToString('N')
        }
        [IO.File]::Move($item.Path, $target)
        $verified++
    }
}
[pscustomobject]@{ Verified=$verified; Deferred=$deferred }
