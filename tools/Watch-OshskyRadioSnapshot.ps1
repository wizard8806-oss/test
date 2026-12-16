<# Read the existing ARADIO1 publication; never opens a modem or a cloud session. #>
[CmdletBinding()]
param(
    [string]$RadioDirectory = 'C:\ProgramData\Automatika\Station50008',
    [Parameter(Mandatory=$true)][string]$OutputPath,
    [ValidateRange(1,3600)][int]$DurationSeconds = 600,
    [ValidateRange(1,30)][int]$IntervalSeconds = 1,
    [ValidatePattern('^\d{0,8}$')][string]$ExpectedSuffix = '',
    [switch]$IncludeLastFailure,
    [switch]$MeasureReads,
    [switch]$Once
)
$ErrorActionPreference = 'Stop'
$radioPath = Join-Path $RadioDirectory 'radio.txt'
$statusPath = Join-Path $RadioDirectory 'radio-service-status.txt'
$destination = [IO.Path]::GetFullPath($OutputPath)
foreach($name in @('radio.txt','radio-service-status.txt','radio-command-last.txt',
                   'radio-transport-last.txt','collector.lock','radio.stop')) {
    if([StringComparer]::OrdinalIgnoreCase.Equals(
        $destination,[IO.Path]::GetFullPath((Join-Path $RadioDirectory $name)))) {
        throw 'Output must not replace collector files'
    }
}
$null = [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($destination))
$stream = [IO.File]::Open($destination,[IO.FileMode]::CreateNew,
                         [IO.FileAccess]::Write,[IO.FileShare]::Read)
$writer = [IO.StreamWriter]::new($stream,[Text.UTF8Encoding]::new($false))
$epoch = [DateTimeOffset]::new(1970,1,1,0,0,0,[TimeSpan]::Zero)
$timer = [Diagnostics.Stopwatch]::StartNew()
$count = 0
function Read-SharedSnapshotLines([string]$snapshotPath, [Collections.IDictionary]$measurement) {
    # The collector publishes with File.Replace. Allow its atomic rename while
    # reading the old snapshot so the observer cannot take over publication.
    $sharing = [IO.FileShare]::ReadWrite -bor [IO.FileShare]::Delete
    $stage = 'open'
    if($null -ne $measurement) {
        $measurement.started_utc = [DateTimeOffset]::UtcNow.ToString('o')
        $watch = [Diagnostics.Stopwatch]::StartNew()
    }
    try {
        $file = [IO.File]::Open($snapshotPath,[IO.FileMode]::Open,[IO.FileAccess]::Read,$sharing)
        $reader = $null
        try {
            $stage = 'read'
            $reader = [IO.StreamReader]::new($file,[Text.Encoding]::UTF8,$true)
            $result = [Collections.Generic.List[string]]::new()
            while($null -ne ($line = $reader.ReadLine())) { $result.Add($line) }
            $stage = 'close'
        } finally {
            if($null -ne $reader) { $reader.Dispose() } else { $file.Dispose() }
        }
        return $result.ToArray()
    } catch {
        if($null -ne $measurement) {
            # Only this observer's error. No exception message, file path or source data.
            $cause = $_.Exception.GetBaseException()
            $measurement.failed_stage = $stage
            $measurement.exception = $cause.GetType().Name
            $measurement.hresult = '0x{0:X8}' -f $cause.HResult
            if([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT -and
               $measurement.hresult.StartsWith('0x8007')) {
                $measurement.win32 = $cause.HResult -band 0xffff
            }
        }
        throw
    } finally {
        if($null -ne $measurement) {
            $measurement.elapsed_ms = $watch.Elapsed.TotalMilliseconds
            $measurement.finished_utc = [DateTimeOffset]::UtcNow.ToString('o')
        }
    }
}
function Read-LastRadioFailure {
    # Both files can outlive a successful poll. Only the command has RUN/SEQ.
    # Keep independent observations. Never export an unparsed line.
    $result = [ordered]@{ command = $null; transport = $null }
    $stamp = '([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{7}Z)'
    $commands = '(78|123|131|148)'
    try {
        $lines = @(Read-SharedSnapshotLines (Join-Path $RadioDirectory 'radio-command-last.txt'))
        $pattern = '^UTC='+$stamp+' RUN=([0-9a-f]{32}) SEQ=([1-9][0-9]*) CMD='+$commands+
                   ' STATUS=(MODEM_AUTH_REQUIRED|MODEM_AUTH_REJECTED|MODEM_COMMAND_ERROR|MODEM_TIMEOUT_CMD\4)$'
        if($lines.Count -ne 1 -or $lines[0] -cnotmatch $pattern) { throw 'Unexpected command format' }
        $result.command = [ordered]@{
            utc = $Matches[1]; run_id = $Matches[2]; sequence = [long]$Matches[3]
            cmd = [int]$Matches[4]; status = $Matches[5]
        }
    } catch { $result['command_error'] = $_.Exception.GetType().Name }
    try {
        $lines = @(Read-SharedSnapshotLines (Join-Path $RadioDirectory 'radio-transport-last.txt'))
        $pattern = '^'+$stamp+' cmd='+$commands+' sent=1 targetSelected=1 frames=([0-9]+) targetFrames=([0-9]+) ms=([0-9]+)$'
        if($lines.Count -ne 1 -or $lines[0] -cnotmatch $pattern) { throw 'No timeout record' }
        $result.transport = [ordered]@{
            utc = $Matches[1]; cmd = [int]$Matches[2]; frames = [int]$Matches[3]
            target_frames = [int]$Matches[4]; elapsed_ms = [long]$Matches[5]
        }
    } catch { $result['transport_error'] = $_.Exception.GetType().Name }
    return $result
}
try {
    do {
        $now = [DateTimeOffset]::UtcNow
        $radio = $null; $readError = $null; $statusError = $null
        $radioIO = $null; $statusIO = $null
        if($MeasureReads) { $radioIO = [ordered]@{}; $statusIO = [ordered]@{} }
        $status = @{}
        try {
            try { $lines = @(Read-SharedSnapshotLines $radioPath $radioIO) }
            finally {
                # An open may stall across a publication. Date a measured sample
                # at the end of the radio read, before opening the status file.
                if($MeasureReads) {
                    $now = [DateTimeOffset]::ParseExact($radioIO.finished_utc,'o',[Globalization.CultureInfo]::InvariantCulture)
                }
            }
            $nowEpoch = [long][Math]::Floor(($now-$epoch).TotalSeconds)
            if($lines.Length -ne 10 -or $lines[0] -cne 'ARADIO1' -or
               $lines[1] -cnotin @('SERVICE','USB')) { throw 'Invalid ARADIO1 publication' }
            $numbers = @()
            foreach($i in 3..9) {
                $number = [long]0
                if(-not [long]::TryParse($lines[$i],[ref]$number)) {
                    throw 'Invalid ARADIO1 number'
                }
                $numbers += $number
            }
            if($numbers[0] -lt 1 -or $numbers[1] -lt 0 -or $numbers[2] -lt 0 -or
               $numbers[3] -lt 0 -or $numbers[3] -gt 5) { throw 'Invalid ARADIO1 range' }
            $sampleAge = $null
            if($numbers[2] -gt 0) { $sampleAge = $nowEpoch-$numbers[2] }
            $radio = [ordered]@{
                source = $lines[1]; run_id = $lines[2]; sequence = $numbers[0]
                published_epoch = $numbers[1]; sample_epoch = $numbers[2]
                state = $numbers[3]; csq_raw = $numbers[4]; rat_raw = $numbers[5]
                millivolts = $numbers[6]
                publisher_age_seconds = $nowEpoch-$numbers[1]
                sample_age_seconds = $sampleAge
            }
        } catch { $readError = $_.Exception.GetType().Name }
        try {
            foreach($line in (Read-SharedSnapshotLines $statusPath $statusIO)) {
                $pair = $line.Split([char[]]'=',2)
                if($pair.Length -ne 2) { continue }
                if($pair[0] -cin @('UTC','SOURCE','STATION','GROUP','STATUS')) {
                    $status[$pair[0]] = $pair[1]
                } elseif($pair[0] -ceq 'IMEI') {
                    # Keep only a suffix, never copy arbitrary configuration
                    # lines or passwords into the capture.
                    if($pair[1] -cmatch '^\d{4,20}$') {
                        $status['configured_modem_suffix'] = $pair[1].Substring($pair[1].Length-4)
                        if($ExpectedSuffix -ne '') {
                            $status['matches_expected_suffix'] = $pair[1].EndsWith($ExpectedSuffix)
                        }
                    }
                }
            }
        } catch { $statusError = $_.Exception.GetType().Name }
        $row = [ordered]@{
            at = $now.ToString('o'); radio = $radio; radio_read_error = $readError
            collector_status = $status; status_read_error = $statusError
        }
        if($MeasureReads) { $row['read_io'] = [ordered]@{radio=$radioIO; status=$statusIO} }
        if($IncludeLastFailure) { $row['last_failure'] = Read-LastRadioFailure }
        $writer.WriteLine(($row | ConvertTo-Json -Depth 6 -Compress))
        $writer.Flush(); $count++
        if($Once) { break }
        $remaining = $DurationSeconds-$timer.Elapsed.TotalSeconds
        if($remaining -gt 0) {
            Start-Sleep -Milliseconds ([int][Math]::Min(1000*$IntervalSeconds,1000*$remaining))
        }
    } while($timer.Elapsed.TotalSeconds -lt $DurationSeconds)
} finally {
    $writer.Dispose()
}
Write-Output ('Radio publication observations saved: '+$count)
