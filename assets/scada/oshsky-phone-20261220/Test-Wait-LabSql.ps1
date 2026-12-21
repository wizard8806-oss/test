$ErrorActionPreference='Stop'
. "$PSScriptRoot\Wait-LabSql.ps1"
$script:calls=0
Wait-LabSql { $script:calls++; $script:calls -ge 3 } 180 1
if($script:calls -ne 3){throw 'Retry count'}
$blocked=$false
try { Wait-LabSql { $false } 0 1 } catch { $blocked=$_.Exception.Message.StartsWith('Archive SQL unavailable') }
if(!$blocked){throw 'Continued on failure'}
Wait-LabSql { $true } 1 1
'PASS delayed, timeout, ready'
