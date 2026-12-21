# TEST_ONLY policy for the archive and chart supervisors. No firewall changes.
function Test-LabPreviewState {
    param([hashtable]$State, [hashtable]$Approved)
    if ($State.Name -ne 'SCADA-LAB' -or !$Approved.VmId -or $State.VmId -ne $Approved.VmId) {return 'WrongGuest'}
    if ($State.Complete -isnot [bool] -or !$State.Complete -or !$State.ContainsKey('Adapters') -or $null -eq $State.Adapters) {return 'Unknown'}
    if (@($State.Adapters).Count -eq 0) {return 'LoopbackOnly'}
    if (@($State.Adapters).Count -ne 1 -or !$Approved.Interface -or $State.Adapters[0] -ne $Approved.Interface) {return 'Adapter'}
    foreach ($key in 'FirewallDenyInbound','HttpsOnlyFromPhone','NoBridge','NoForwarding','NoWan','RoleVerified','TlsVerified','NoOtherListeners') {
        if ($State[$key] -isnot [bool] -or !$State[$key]) {return $key}
    }
    foreach ($key in 'Addresses','Routes') {
        if (!$Approved[$key] -or !$State[$key]) {return $key}
        if (Compare-Object @($Approved[$key]) @($State[$key])) {return $key}
    }
    if (@($State.Routes) -match '(^|[ |])(::/0|0\.0\.0\.0/0)([ |]|$)') {return 'DefaultRoute'}
    return 'EligibleForLocalReview'
}
function Invoke-LabPreviewCheck {
    param([scriptblock]$ReadState,[hashtable]$Approved,[scriptblock]$ClosePreview)
    $result = 'Unknown'
    try {$result = Test-LabPreviewState (& $ReadState) $Approved} catch {$result = 'Unknown'}
    if ($result -ne 'EligibleForLocalReview') {& $ClosePreview | Out-Null}
    return $result
}
