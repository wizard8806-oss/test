# Local inventory only. No connect attempts and no policy or service changes.
# Supply the actual Server ports before startup and its process IDs afterwards.
[CmdletBinding()]
param(
    [ValidateRange(1,65535)][int[]]$AdditionalPort = @(),
    [ValidateRange(1,2147483647)][int[]]$OwnerId = @()
)
$ErrorActionPreference = 'Stop'
$ports = @((50005..50008) + $AdditionalPort | Sort-Object -Unique)

function Get-OshskyAddressType([string]$Address) {
    $value = [Net.IPAddress]::None
    if (-not [Net.IPAddress]::TryParse($Address, [ref]$value)) { return 'unknown' }
    if ($value.IsIPv4MappedToIPv6) { $value = $value.MapToIPv4() }
    if ($value.Equals([Net.IPAddress]::Any) -or $value.Equals([Net.IPAddress]::IPv6Any)) {
        return 'wildcard'
    }
    if ([Net.IPAddress]::IsLoopback($value)) { return 'loopback' }
    return 'non_loopback'
}

$networks = @(Get-NetConnectionProfile)
$profiles = @(Get-NetFirewallProfile -PolicyStore ActiveStore)
$tcp = @(Get-NetTCPConnection)
$udp = @(Get-NetUDPEndpoint)
$endpoints = @(
    foreach ($socket in $tcp) {
        $state = [string]$socket.State
        if ($state -notin @('Listen','Established','SynReceived')) { continue }
        if ($socket.LocalPort -notin $ports -and
            ($state -ne 'Listen' -or $socket.OwningProcess -notin $OwnerId)) { continue }
        [pscustomobject]@{
            protocol = 'TCP'
            port = $socket.LocalPort
            owner = $socket.OwningProcess
            state = $state
            local = Get-OshskyAddressType $socket.LocalAddress
            peer = if ($state -ne 'Listen') { Get-OshskyAddressType $socket.RemoteAddress }
        }
    }
    foreach ($socket in $udp) {
        if ($socket.LocalPort -notin $ports -and $socket.OwningProcess -notin $OwnerId) { continue }
        [pscustomobject]@{
            protocol = 'UDP'
            port = $socket.LocalPort
            owner = $socket.OwningProcess
            state = 'Bound'
            local = Get-OshskyAddressType $socket.LocalAddress
            peer = $null
        }
    }
)
[pscustomobject]@{
    scope = 'Local snapshot only. Does not verify filtering, reachability or permission to start.'
    utc = [datetime]::UtcNow.ToString('o')
    ports = $ports
    categories = @($networks | ForEach-Object { [string]$_.NetworkCategory } | Sort-Object -Unique)
    firewall = @(
        foreach ($profile in $profiles) {
            [pscustomobject]@{
                name = [string]$profile.Name
                enabled = [string]$profile.Enabled
                inbound = [string]$profile.DefaultInboundAction
                outbound = [string]$profile.DefaultOutboundAction
                mergeLocal = [string]$profile.AllowLocalFirewallRules
                excludedInterfaces = @($profile.DisabledInterfaceAliases | Where-Object { $_ }).Count
            }
        }
    )
    endpoints = $endpoints
} | ConvertTo-Json -Depth 5
