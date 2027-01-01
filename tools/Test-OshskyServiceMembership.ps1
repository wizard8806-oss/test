# Offline PowerShell 7 test. Pass the output of prepare_oshsky_radio_detail.py.
# Load only the pinned embedded type. Do not run the collector or open a socket.
param([Parameter(Mandatory)][string]$Candidate)
$ErrorActionPreference = 'Stop'
$bytes = [IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $Candidate).Path)
$digest = Get-FileHash -InputStream ([IO.MemoryStream]::new($bytes)) -Algorithm SHA256
if ($digest.Hash -ne '5e6b045cf5ff2e5deaa3863159e54369280cedce474f7760c354246d8730492e') {
    throw 'Unexpected Radio03 test input'
}
$match = [regex]::Match([Text.Encoding]::ASCII.GetString($bytes),
    "(?s)Add-Type @svcTypeOptions -TypeDefinition @'\r?\n(.*?)\r?\n'@")
if (!$match.Success) { throw 'Missing embedded class' }
Add-Type -TypeDefinition $match.Groups[1].Value
$imei = '0' * 15
$radio = [TeleofisRadioService01]::new($imei)
$selectTarget = $radio.GetType().GetMethod('SelectTarget', [Reflection.BindingFlags]'Instance,NonPublic')

function Test-Selection([string]$Name, [string]$Entries, [string]$Expected) {
    # SelectTarget is called after outer framing and CRC checks. Only XML is read here.
    $xml = [Text.Encoding]::UTF8.GetBytes("<deviceList>$Entries</deviceList>")
    $packet = [byte[]]::new(12 + $xml.Length)
    $packet[8] = 2
    $xml.CopyTo($packet, 10)
    try {
        $result = [string]$selectTarget.Invoke($radio, (, $packet))
    } catch {
        $result = $_.Exception.GetBaseException().Message
    }
    if ($result -cne $Expected) { throw "$Name expected $Expected, got $result" }
    "OK $Name $result"
}

$target = "<devices><imei>$imei</imei><id>7</id></devices>"
$other = "<devices><imei>1$($imei.Substring(1))</imei><id>9</id></devices>"
try {
    Test-Selection 'no-enabled-field' $target '7'
    Test-Selection 'explicitly-enabled' ($target.Replace('</id>', '</id><enabled>true</enabled>')) '7'
    Test-Selection 'mixed-list' ($other + $target) '7'
    # Invented fields demonstrate parser behaviour, not the actual server schema.
    Test-Selection 'extra-main-offline' ($target.Replace('</id>', '</id><channel>MAIN</channel><online>false</online>')) '7'
    Test-Selection 'extra-service-online' ($target.Replace('</id>', '</id><channel>SERVICE</channel><online>true</online>')) '7'
    # Symbolic rows from separate lists. Selection by IMEI does not verify
    # which group issued a list, the interface, or the expected external port.
    $main1 = $target.Replace('</id>', '</id><type>MAIN1</type><externalPort>101</externalPort>')
    $main2 = $target.Replace('>7<', '>8<').Replace('</id>', '</id><type>MAIN2</type><externalPort>102</externalPort>')
    Test-Selection 'single-main-1' $main1 '7'
    Test-Selection 'single-main-2' $main2 '8'
    Test-Selection 'other-port-same-id' ($main1.Replace('>101<', '>102<')) '7'
    Test-Selection 'both-interfaces' ($main1 + $main2) 'TARGET_IMEI_AMBIGUOUS'
    Test-Selection 'both-interfaces-reversed' ($main2 + $main1) 'TARGET_IMEI_AMBIGUOUS'
    Test-Selection 'disabled' ($target.Replace('</id>', '</id><enabled>false</enabled>')) 'TARGET_DISABLED'
    Test-Selection 'empty' '' 'CLOUD_LIST_EMPTY_CHECK_GROUP_ACCESS'
    Test-Selection 'different-first-digit' $other 'TARGET_NOT_IN_GROUP'
    Test-Selection 'two-matches' ($target + $target.Replace('>7<','>8<')) 'TARGET_IMEI_AMBIGUOUS'
    Test-Selection 'invalid-id' ($target.Replace('>7<','>0<')) 'CLOUD_BAD_DEVICE_LIST'
    Test-Selection 'duplicate-id-field' ($target.Replace('</id>', '</id><id>8</id>')) 'CLOUD_LIST_DUPLICATE_FIELD'
} finally {
    $radio.Dispose()
}
