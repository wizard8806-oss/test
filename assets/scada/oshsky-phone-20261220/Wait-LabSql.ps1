function Wait-LabSql {
    param([scriptblock]$Ready, [int]$Seconds=180, [int]$IntervalMs=2000)
    $timer=[Diagnostics.Stopwatch]::StartNew()
    do {
        if (& $Ready) { return }
        if ($timer.Elapsed.TotalSeconds -ge $Seconds) { break }
        Start-Sleep -Milliseconds $IntervalMs
    } while ($timer.Elapsed.TotalSeconds -lt $Seconds)
    throw 'Archive SQL unavailable. Inspect guest.log. Do not launch a second instance.'
}
