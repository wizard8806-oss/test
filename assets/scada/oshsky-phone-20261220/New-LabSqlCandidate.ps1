param(
    [Parameter(Mandatory)][string]$Source,
    [Parameter(Mandatory)][string]$Destination
)
$ErrorActionPreference='Stop'
if(Test-Path -LiteralPath $Destination){throw 'Use a new file'}
$bytes=[IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $Source).Path)
$encoding=[Text.Encoding]::GetEncoding(28591)
$text=$encoding.GetString($bytes)
$needle='Start-Sleep -Seconds 20'
if(([regex]::Matches($text,'(?m)^Start-Sleep -Seconds 20\r?$')).Count -ne 1 -or
   $text.IndexOf($needle) -ne $text.LastIndexOf($needle) -or
   !$text.Contains('mysqld.exe') -or !$text.Contains('oshsky_phone_test_only')){throw 'Unexpected lab script'}
$wait=Get-Content -Raw -LiteralPath "$PSScriptRoot\Wait-LabSql.ps1"
$probe=@'
Wait-LabSql -Ready {
    $ErrorActionPreference='Continue'
    $answer=& "$bin\mysql.exe" "--defaults-file=$base\view.ini" --connect-timeout=3 -N -B oshsky_phone_test_only -e 'SELECT 1' 2>$null
    return ($LASTEXITCODE -eq 0 -and "$answer" -eq '1')
}
'@
$replacement=($wait.TrimEnd()+"`n"+$probe) -replace '\r?\n',"`r`n"
$result=$text.Replace($needle,$replacement)
$errors=$null
$tokens=$null
[void][System.Management.Automation.Language.Parser]::ParseInput($result,[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'Invalid script'}
$output=$encoding.GetBytes($result)
$stream=[IO.File]::Open($Destination,'CreateNew','Write','None')
try {$stream.Write($output,0,$output.Length)} finally {$stream.Dispose()}
Get-FileHash -LiteralPath $Destination
