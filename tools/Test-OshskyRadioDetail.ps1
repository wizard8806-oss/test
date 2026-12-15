param([Parameter(Mandatory=$true)][string]$Candidate)
$ErrorActionPreference='Stop'
if ((Get-FileHash -LiteralPath $Candidate).Hash -ne '5e6b045cf5ff2e5deaa3863159e54369280cedce474f7760c354246d8730492e') {throw 'Unexpected collector version'}
$source=[IO.File]::ReadAllText((Resolve-Path $Candidate))
$m=[regex]::Match($source,"(?s)Add-Type @svcTypeOptions -TypeDefinition @'\r?\n(.*?)\r?\n'@")
if(!$m.Success){throw 'Embedded type missing'}
$typeOptions=@{}
if($PSVersionTable.PSVersion.Major -lt 6){
    $typeOptions.ReferencedAssemblies=@('System.dll','System.Core.dll','System.Xml.dll')
}
Add-Type @typeOptions -TypeDefinition $m.Groups[1].Value
# Load just the two pinned functions. Never run the task, read config or access a device.
$tokens=$null
$parseErrors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput($source,[ref]$tokens,[ref]$parseErrors)
if($parseErrors.Count){throw 'Candidate parse error'}
$functions=$ast.FindAll({param($n)
    $n -is [Management.Automation.Language.FunctionDefinitionAst] -and
    $n.Name -in 'Get-ServiceEpoch','Publish-ServiceRadio'
},$true)
if($functions.Count -ne 2){throw 'Missing publisher'}
foreach($f in $functions){. ([scriptblock]::Create($f.Extent.Text))}
function Send-SyntheticReply([byte[]]$inner) {
    $crc=[TeleofisRadioService01]::InnerCrc($inner,$inner.Length)
    $bytes=[Collections.Generic.List[byte]]::new()
    $bytes.Add(192)
    foreach($v in ($inner + @([byte]($crc -band 255),[byte]($crc -shr 8)))){
        switch($v){192{$bytes.Add(196);$bytes.Add(193)} 194{$bytes.Add(196);$bytes.Add(195)} 196{$bytes.Add(196);$bytes.Add(196)} default{$bytes.Add($v)}}
    }
    $bytes.Add(194)
    $frame=[TeleofisRadioService01]::CloudFrame(1,0,$bytes.ToArray())
    $peer.GetStream().Write($frame,0,$frame.Length)
}
function Test-Reply([int]$case,[int]$reason=0) {
    $listener=[Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,0)
    $listener.Start()
    $client=[TeleofisRadioService01]::new('000000000000000')
    $peer=$null
    try {
        $client.Connect('127.0.0.1',$listener.LocalEndpoint.Port)
        $peer=$listener.AcceptTcpClient()
        $client.GetType().GetProperty('DeviceId').GetSetMethod($true).Invoke($client,@([long]1))
        if($case -eq 78){
            Send-SyntheticReply @(1,5,255,255,0)
        }else{
            foreach($cmd in 123,131,148){
                if($case -eq $cmd){Send-SyntheticReply @(1,2,255,255,3,$cmd,0,$reason);break}
                switch($cmd){
                    123 {Send-SyntheticReply @(1,2,123,0,1,23)}
                    131 {Send-SyntheticReply @(1,2,131,0,4,224,46,0,0)}
                    148 {Send-SyntheticReply @(1,2,148,0,1,2)}
                }
            }
        }
        $err=$null
        try{
            if($case -eq 78){$client.Authenticate([byte[]]@())}else{$res=$client.ReadRadio()}
        }catch{$err=$_.Exception.GetBaseException()}
        if($client.FailedCommand -ne $case){throw "Wrong command for $case"}
        if($case -eq 0){
            if($err -or (($res -join ',') -ne '23,2,12000')){throw 'Unexpected control result'}
            $last=[IO.File]::ReadAllText($detail)
            Publish-ServiceRadio 0 100 23 2 12000 'OK'
            if([IO.File]::ReadAllText($detail) -ne $last){throw 'Success erased the last failure'}
            'PASS successful sample and retained failure'
            return
        }
        $expected=if($case -eq 78){'MODEM_AUTH_REJECTED'}elseif($reason){'MODEM_COMMAND_ERROR'}else{'MODEM_AUTH_REQUIRED'}
        $state=if($reason){3}else{1}
        if($err.Message -ne $expected -or $err.State -ne $state -or $err.Fatal -ne ($case -eq 78)){
            throw "Unexpected CMD$case state"
        }
        Publish-ServiceRadio $state 0 -1 -1 -1 $err.Message $client.FailedCommand
        $rows=[IO.File]::ReadAllLines($svcFile)
        $pattern="^UTC=\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{7}Z RUN=$svcRun SEQ=$($svcPub.Seq) CMD=$case STATUS=$expected$"
        if([IO.File]::ReadAllText($detail) -cnotmatch $pattern){throw 'Wrong or excess detail'}
        if($rows.Count -ne 10 -or ($rows -join ' ') -cnotmatch "^ARADIO1 SERVICE $svcRun $($svcPub.Seq) \d+ 0 $state -1 -1 -1$"){
            throw 'Publication format changed'
        }
        "PASS CMD$case $expected"
    } finally {
        if($peer){$peer.Dispose()}
        $client.Dispose()
        $listener.Stop()
    }
}

$svcRun=[Guid]::NewGuid().ToString('N')
$svcDir=Join-Path ([IO.Path]::GetTempPath()) ('oshsky-loopback-'+$svcRun)
$null=New-Item -ItemType Directory -Path $svcDir
try {
    $svcFile=Join-Path $svcDir 'radio.txt'
    $svcStatus=Join-Path $svcDir 'radio-service-status.txt'
    $svcTemp=$svcFile+'.tmp'
    $detail=Join-Path $svcDir 'radio-command-last.txt'
    $svcPub=@{Seq=[long]0}
    $svcEpoch=[DateTime]::new(1970,1,1,0,0,0,[DateTimeKind]::Utc)
    $StationId=$svcGroup=$svcImei='fixture'
    foreach($cmd in 78,123,131,148){Test-Reply $cmd}
    Test-Reply 131 1
    Test-Reply 0
    Publish-ServiceRadio 2 0 -1 -1 -1 'MODEM_TIMEOUT_CMD131' 131
    $last=[IO.File]::ReadAllText($detail)
    if($last -notmatch ' SEQ=7 CMD=131 STATUS=MODEM_TIMEOUT_CMD131$'){throw 'Missing timeout'}
    Publish-ServiceRadio 5 0 -1 -1 -1 'STOPPED'
    Publish-ServiceRadio 1 0 -1 -1 -1 'MODEM_AUTH_REQUIRED' 0
    Publish-ServiceRadio 2 0 -1 -1 -1 'MODEM_TIMEOUT_CMD78' 123
    Publish-ServiceRadio 4 0 -1 -1 -1 'UNEXPECTED' 123
    if([IO.File]::ReadAllText($detail) -ne $last){throw 'Recorded unverified detail'}
    'PASS timeout and filtered events'
} finally {
    [IO.Directory]::Delete($svcDir,$true)
}
