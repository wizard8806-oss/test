. "$PSScriptRoot\LabPreviewPolicy.ps1"
$approved = @{VmId='test';Interface='dedicated';Addresses=@('192.0.2.2/30');Routes=@('192.0.2.0/30')}
$valid = @{Name='SCADA-LAB';VmId='test';Complete=$true;Adapters=@('dedicated');Addresses=$approved.Addresses;Routes=$approved.Routes
 FirewallDenyInbound=$true;HttpsOnlyFromPhone=$true;NoBridge=$true;NoForwarding=$true;NoWan=$true;RoleVerified=$true;TlsVerified=$true;NoOtherListeners=$true}
foreach ($item in @(
 @('ok',1,'EligibleForLocalReview'),@('Adapters',@(),'LoopbackOnly'),@('Adapters',@('dedicated','extra'),'Adapter'),
 @('Complete',$false,'Unknown'),@('Routes',@('::/0'),'Routes'),@('Routes',@('0.0.0.0/0'),'Routes'),
 @('NoBridge',$false,'NoBridge'),@('Addresses',@('wrong'),'Addresses'),@('VmId','other','WrongGuest'),
 @('TlsVerified',$null,'TlsVerified'),@('RoleVerified','true','RoleVerified'),@('NoWan',$false,'NoWan'),@('error',1,'Unknown')
)){
 $s=$valid.Clone()
 $s[$item[0]]=$item[1]
 $script:closed=0
 $got=Invoke-LabPreviewCheck {if($s.error){throw 'read'}; $s} $approved {$script:closed++}
 if($got -ne $item[2] -or $script:closed -ne [int]($item[0] -ne 'ok')){throw "$($item[0]) $got"}
 "$($item[0]) $got PASS"
}
