#!/usr/bin/env python3
"""Parse/compile the read-only context probe; never call Win32 on Linux."""
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from _runtime import ROOT, PWSH


def main():
    path=ROOT/'tools/Get-ScadaUiContext.ps1'
    text=path.read_text(encoding='utf8')
    blocks=re.findall(r"\$interopSource=@'\n(.*?)\n'@",text,re.S)
    assert len(blocks)==1
    imports=set(re.findall(r'extern\s+[\w?]+\s+(\w+)\(',blocks[0]))
    expected={'EnumWindows','GetWindowThreadProcessId','IsWindowVisible','GetWindowText',
              'GetClassName','GetClientRect','GetDpiForWindow','GetForegroundWindow',
              'IsWindowEnabled','IsIconic','IsHungAppWindow','GetWindow','GetLastActivePopup',
              'GetWindowRect','GetSystemMetrics','ClientToScreen','MonitorFromWindow','GetMonitorInfoW',
              'GetWindowDpiAwarenessContext','GetThreadDpiAwarenessContext','GetAwarenessFromDpiAwarenessContext',
              'GetProcessWindowStation','GetThreadDesktop','GetCurrentThreadId',
              'WTSGetActiveConsoleSessionId','GetUserObjectInformation','OpenProcess',
              'OpenProcessToken','GetTokenInformation','CloseHandle'}
    assert imports==expected,imports
    assert not re.search(r'\b(?:SetForegroundWindow|SendInput|SendMessage|ShowWindow|EnableWindow|MoveWindow|SetWindowPos|CreateProcess|WriteProcessMemory|ActivateInstance|CreateInstance)\b',text)
    with tempfile.TemporaryDirectory(prefix='scada-ui-context-') as temporary:
        folder=Path(temporary)
        (folder/'interop.cs').write_text(blocks[0],encoding='utf8')
        (folder/'check.ps1').write_text('''$ErrorActionPreference='Stop'
$tokens=$null;$errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile($args[0],[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'PowerShell syntax failed'}
$getter=$ast.Find({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Get-UiProjectName'},$true)
if($null -eq $getter){throw 'Project-name getter missing'}
. ([scriptblock]::Create($getter.Extent.Text))
$cases=@(
 @('Simple-Editor 2',''),
 @('oshsky_alarm7_3de532a_clean','oshsky_alarm7_3de532a_clean'),
 @('*oshsky_fdb0abb_alarm7 - Editor','oshsky_fdb0abb_alarm7'),
 @('codex_diag_09 - Editor','codex_diag_09'),
 @('private_project_and_other_text',''),
 @('xoshsky_alarm7_clean',''),
 @('oshsky_',''),
 @(('oshsky_'+('a'*101)),'')
)
foreach($case in $cases){
 if((Get-UiProjectName $case[0]) -cne $case[1]){throw 'Project-name getter case failed'}
}
Write-Host 'PASS 8 project-name cases; unknown/generic captions do not prove project state'
Add-Type -TypeDefinition ([IO.File]::ReadAllText((Join-Path $PSScriptRoot 'interop.cs')))
if(-not ('CodexScadaUiContextV3' -as [type])){throw 'Interop did not compile'}
Write-Host 'PASS PowerShell syntax and CSharp interop compile only'
$view=[CodexScadaUiContextV3+Viewport]::new()
$rect=[CodexScadaUiContextV3+Rect]::new()
$rect.Left=-1366
$rect.Bottom=768
$view.monitorOnScreen=$rect
$rect.Left=-1316
$rect.Top=16
$rect.Right=-36
$rect.Bottom=736
$view.clientOnScreen=$rect
$view.primary=$false
$view.windowAwareness=0
$view.probeAwareness=2
$row=@{windows=@(@{viewport=$view})} | ConvertTo-Json -Depth 7 | ConvertFrom-Json
$v=$row.windows[0].viewport
if($v.monitorOnScreen.Left -ne -1366 -or $v.clientOnScreen.Left -ne -1316 -or
   $v.clientOnScreen.Top -ne 16 -or ($v.clientOnScreen.Right-$v.clientOnScreen.Left) -ne 1280 -or
   $v.windowAwareness -ne 0 -or $v.probeAwareness -ne 2 -or $v.primary -ne $false -or
   $null -ne $v.workOnScreen){throw 'Viewport serialization differs'}
Write-Host 'PASS synthetic secondary monitor, offset, DPI modes and missing work area'
''',encoding='utf8')
        env=dict(os.environ,XDG_CACHE_HOME=str(folder/'cache'),XDG_CONFIG_HOME=str(folder/'config'),XDG_DATA_HOME=str(folder/'data'))
        compiled=subprocess.run([PWSH,'-NoLogo','-NoProfile','-NonInteractive','-File',str(folder/'check.ps1'),str(path)],
                                env=env,text=True,capture_output=True,timeout=60)
        assert compiled.returncode==0,compiled.stdout+compiled.stderr
        print(compiled.stdout.strip())
        if os.name!='nt':
            out=folder/'context.json'
            args=[PWSH,'-NoLogo','-NoProfile','-NonInteractive','-File',str(path),'-OutPath',str(out)]
            ran=subprocess.run(args,env=env,text=True,capture_output=True,timeout=30)
            assert ran.returncode==0,ran.stderr
            result=json.loads(out.read_text())
            assert result['status']=='unsupported-platform' and result['platformSupported'] is False
            assert result['windows']==[] and result['opcObjectsCreated']==result['windowActionsInvoked']==result['equipmentCommands']==0
            assert result['fullWindowTitlesExported'] is False
            assert result['projectNameEvidence']=='window-title-text-only' and result['activeProjectEstablished'] is False
            assert result['virtualScreen'] is None
            before=hashlib.sha256(out.read_bytes()).hexdigest()
            retry=subprocess.run(args,env=env,text=True,capture_output=True,timeout=30)
            assert retry.returncode!=0 and hashlib.sha256(out.read_bytes()).hexdigest()==before
            print('PASS unsupported-platform result and existing-report preservation')
    print('PASS getter/enumeration Win32 allowlist='+str(len(imports))+'; Windows session/window/token/registry calls NOT executed')


if __name__=='__main__':main()
