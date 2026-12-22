# Isolated guest only. RTU over TCP, one synthetic register. No outbound connections.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Log,
    [ValidateSet('Hold','Drop')][string]$Mode='Hold',
    [ValidateRange(1,3600)][int]$Seconds=600
)
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'

function Get-LabCrc([byte[]]$Data) {
    $crc = 65535
    foreach ($b in $Data) {
        $crc = $crc -bxor $b
        for ($i=0; $i -lt 8; $i++) {
            if ($crc -band 1) { $crc = ($crc -shr 1) -bxor 40961 }
            else { $crc = $crc -shr 1 }
        }
    }
    return $crc
}

function Write-LabEvent([string]$Kind, [byte[]]$Bytes=@()) {
    $line = [ordered]@{
        utc = [DateTime]::UtcNow.ToString('o')
        ms = $clock.ElapsedMilliseconds
        session = $session
        event = $Kind
        hex = [BitConverter]::ToString($Bytes).Replace('-','')
    } | ConvertTo-Json -Compress
    $encoded = [Text.Encoding]::UTF8.GetBytes($line + [Environment]::NewLine)
    $file.Write($encoded,0,$encoded.Length)
    $file.Flush($true)
    Write-Output $line
}

# Leave the dummy register at zero. Only FC03 has a response.
[byte[]]$reply = 221,3,2,0,0
$crc = Get-LabCrc $reply
$reply += ($crc -band 255), ($crc -shr 8)
$clock = [Diagnostics.Stopwatch]::StartNew()
$session = 0
$listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,42337)
$listener.ExclusiveAddressUse = $true
$path = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Log)
if ($path.StartsWith('\\')) { throw 'Guest-local log required' }
$file = [IO.File]::Open($path,'CreateNew','Write','Read')
try {
    $listener.Start(1)
    Write-LabEvent "ready-$Mode"
    while ($clock.Elapsed.TotalSeconds -lt $Seconds) {
        if (!$listener.Pending()) { Start-Sleep -Milliseconds 15; continue }
        $client = $listener.AcceptTcpClient()
        $session++
        [byte[]]$frame = @()
        try {
            Write-LabEvent 'open'
            $stream = $client.GetStream()
            $stream.WriteTimeout = 1000
            $stream.ReadTimeout = 1000
            while ($true) {
                if ($clock.Elapsed.TotalSeconds -ge $Seconds) {
                    Write-LabEvent 'window-ended-with-client'
                    break
                }
                if (!$client.Client.Poll(50000,[Net.Sockets.SelectMode]::SelectRead)) { continue }
                $n = $stream.ReadByte()
                if ($n -lt 0) { break }
                $frame += $n
                if ($frame.Length -lt 2) { continue }
                $fn = $frame[1]
                if ($frame[0] -ne 221 -or $fn -notin 3,6,16) { throw 'Unexpected protocol or unit' }
                $size = if ($fn -eq 16) { 11 } else { 8 }
                if ($frame.Length -lt $size) { continue }
                if ((Get-LabCrc $frame) -ne 0 -or $frame[2] -ne 0 -or $frame[3] -ne 123) {
                    throw 'Bad CRC or register'
                }
                if ($fn -ne 6 -and ($frame[4] -ne 0 -or $frame[5] -ne 1)) { throw 'Bad quantity' }
                if ($fn -eq 16 -and $frame[6] -ne 2) { throw 'Bad byte count' }
                if ($fn -eq 3) {
                    Write-LabEvent 'read' $frame
                    $frame = @()
                    $stream.Write($reply,0,$reply.Length)
                    Write-LabEvent 'reply' $reply
                } else {
                    Write-LabEvent 'write-no-reply' $frame
                    $frame = @()
                    if ($Mode -eq 'Drop') {
                        if ($client.Available) { throw 'Unread bytes at drop' }
                        Write-LabEvent 'drop'
                        break
                    }
                }
            }
            if ($frame.Length) { throw 'Incomplete frame' }
            Write-LabEvent 'close'
        } catch {
            $reason = $_.Exception.GetBaseException()
            if ($reason -is [Net.Sockets.SocketException] -and $frame.Length -eq 0) {
                # A stopped client may reset TCP between complete requests.
                Write-LabEvent 'socket-lost'
            } else {
                Write-LabEvent 'incomplete-or-error' $frame
                throw
            }
        } finally {
            $client.Dispose()
        }
    }
    if ($listener.Pending()) { throw 'Unobserved connection at end' }
    Write-LabEvent 'end'
} finally {
    $listener.Stop()
    $file.Dispose()
}
