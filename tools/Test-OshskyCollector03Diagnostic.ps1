param([Parameter(Mandatory=$true)][string]$Candidate)
$ErrorActionPreference='Stop'
$source=[IO.File]::ReadAllText((Resolve-Path $Candidate))
$m=[regex]::Match($source,"(?s)Add-Type @svcTypeOptions -TypeDefinition @'\r?\n(.*?)\r?\n'@")
if(!$m.Success){throw 'Embedded type missing'}
$typeOptions=@{}
if($PSVersionTable.PSVersion.Major -lt 6){
 $typeOptions.ReferencedAssemblies=@('System.dll','System.Core.dll','System.Xml.dll')
}
Add-Type @typeOptions -TypeDefinition $m.Groups[1].Value
foreach($case in 'silence','other-device','target-other-command','success','conflict','connect-refused'){
 $listener=[Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,0)
 $listener.Start()
 $port=$listener.LocalEndpoint.Port
 $client=[TeleofisRadioService01]::new('000000000000000')
 $peer=$null
 try{
  if($case -eq 'connect-refused'){
   $listener.Stop()
   try{$client.Connect('127.0.0.1',$port);throw 'Unexpected connection'}catch{
    if($_.Exception.GetBaseException().Message -ne 'CLOUD_CONNECT_FAILED' -or $client.LastTransportDetail -notmatch 'socket=ConnectionRefused'){throw}
   }
  }else{
   $client.Connect('127.0.0.1',$port)
   $peer=$listener.AcceptTcpClient()
   $client.GetType().GetProperty('DeviceId').GetSetMethod($true).Invoke($client,@([long]1))
   $id=1;$outer=0;$cmd=78
   if($case -eq 'other-device'){$id=2}
   if($case -eq 'target-other-command'){$cmd=123}
   if($case -eq 'conflict'){$outer=5}
   if($case -ne 'silence'){
    [byte[]]$inner=1,5,$cmd,0,0
    $crc=[TeleofisRadioService01]::InnerCrc($inner,$inner.Length)
    $bytes=[Collections.Generic.List[byte]]::new()
    $bytes.Add(192)
    foreach($v in ($inner + @([byte]($crc -band 255),[byte]($crc -shr 8)))){
     switch($v){192{$bytes.Add(196);$bytes.Add(193)} 194{$bytes.Add(196);$bytes.Add(195)} 196{$bytes.Add(196);$bytes.Add(196)} default{$bytes.Add($v)}}
    }
    $bytes.Add(194)
    $frame=[TeleofisRadioService01]::CloudFrame($id,$outer,$bytes.ToArray())
    $peer.GetStream().Write($frame,0,$frame.Length)
   }
   $errorCode=''
   try{$client.Authenticate([byte[]]@())}catch{$errorCode=$_.Exception.GetBaseException().Message}
   if($client.PSObject.Properties['FailedCommand']){
    $expectedCommand=if($case -in 'success','conflict'){0}else{78}
    if($client.FailedCommand -ne $expectedCommand){throw "Wrong command attribution for $case"}
   }
   switch($case){
    'success' {if($errorCode){throw $errorCode}}
    'conflict' {if($errorCode -ne 'CLOUD_SESSION_DISCONNECTED'){throw "Conflict case failed"}}
    default {
     $frames=[int]($case -ne 'silence');$target=[int]($case -eq 'target-other-command')
     if($errorCode -ne 'MODEM_TIMEOUT_CMD78' -or $client.LastTransportDetail -notmatch "frames=$frames targetFrames=$target ms=(\d+)$" -or [int]$matches[1] -lt 6000){throw "Timeout counters failed for $case"}
    }
   }
  }
  "PASS $case"
 }finally{if($peer){$peer.Dispose()};$client.Dispose();$listener.Stop()}
}
