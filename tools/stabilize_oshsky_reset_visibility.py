"""Remove intermediate hide/show transitions from the saved Reset observer.

Works offline on a separately copied native project. No OPC/hardware access.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil

from patch_oshsky_scada_radio_reader import pack, parse_scripts


def once(source, old, new):
    if source.count(old) != 1:
        raise ValueError('Unexpected Reset observer insertion site: ' + repr(old[:90]))
    return source.replace(old, new, 1)


def stabilize_module(module):
    marker = '  ResetVisibleDiagnostic, ResetVisibleMain: Boolean;'
    if marker in module:
        raise ValueError('Reset observer visibility is already stabilized')
    starts = list(re.finditer(r'^procedure OshResetObserve;\nvar\b', module, re.M))
    if len(starts) != 1:
        raise ValueError('Expected one implemented OshResetObserve')
    start = starts[0].start()
    following = re.search(r'^(?:procedure|function)\s', module[starts[0].end():], re.M)
    end = starts[0].end() + following.start() if following else len(module)
    old = module[start:end]
    body = old
    false_lines = '\n'.join(f'  {name}{i}.Visible:=False;'
                            for i in range(1, 5) for name in ('StationReset', 'R3Reset'))
    # Preserve the failure-branch prefix used by the existing feedback patch.
    body = once(body, 'begin\n' + false_lines + '\n', marker + '\nbegin\n')
    hide_lines = '\n'.join(f'    if {name}{i}.Visible then {name}{i}.Visible:=False;'
                           for i in range(1, 5) for name in ('StationReset', 'R3Reset'))
    body = once(body, 'ResetHadLink:=False;', 'ResetHadLink:=False;\n' + hide_lines + '\n  ')
    idle = '(ResetDraftDrive=0) and ((Phase=0) or (Phase=5) or (Phase=6) or (Phase=9))'
    assignments = []
    for i in range(1, 5):
        assignments.extend((f'    R3Reset{i}.Visible:=ResetOwnFault({i},OwnCode);',
                            f'    StationReset{i}.Visible:=R3Reset{i}.Visible and (OwnCode<>0);'))
    before = '  if ' + idle + ' then begin\n' + '\n'.join(assignments) + '\n  end;'
    after = []
    for i in range(1, 5):
        after.extend((
            '  ResetVisibleDiagnostic:=False; ResetVisibleMain:=False; OwnCode:=0;',
            '  if ' + idle + ' then begin',
            f'    ResetVisibleDiagnostic:=ResetOwnFault({i},OwnCode);',
            '    ResetVisibleMain:=ResetVisibleDiagnostic and (OwnCode<>0);',
            '  end;',
            f'  if R3Reset{i}.Visible<>ResetVisibleDiagnostic then R3Reset{i}.Visible:=ResetVisibleDiagnostic;',
            f'  if StationReset{i}.Visible<>ResetVisibleMain then StationReset{i}.Visible:=ResetVisibleMain;',
        ))
    body = once(body, before, '\n'.join(after))
    return module[:start] + body + module[end:]


def patch_scripts(raw):
    rows = parse_scripts(raw)
    selected = [r for r in rows if r[1] == 'StationDiagnostics']
    if len(selected) != 1:
        raise ValueError('Expected one StationDiagnostics module')
    lines = selected[0][3]
    old = pack(lines)
    new = pack(stabilize_module('\n'.join(lines)).split('\n'))
    result = once(raw, old, new)
    after = parse_scripts(result)
    if len(rows) != len(after):
        raise ValueError('Script count changed')
    for original, changed in zip(rows, after):
        if original[:3] != changed[:3]:
            raise ValueError('Script IDs, names or metadata changed')
        if original[1] != 'StationDiagnostics' and original != changed:
            raise ValueError('Unrelated script changed')
    return result


def build(source, destination, expected_sha256):
    source, destination = Path(source).resolve(), Path(destination).absolute()
    if not re.fullmatch(r'[0-9a-fA-F]{64}', expected_sha256):
        raise ValueError('Expected SHA256 must be supplied explicitly')
    if destination.exists() or destination.is_symlink():
        raise ValueError('Existing destination preserved')
    if destination.resolve().is_relative_to(source):
        raise ValueError('Destination must be outside the source project')
    name = Path('Scripts/Scripts.ssc')
    script = source / name
    if script.is_symlink() or script.parent.is_symlink():
        raise ValueError('Script symlink is not a supported native input')
    raw = script.read_bytes()
    original_hash = hashlib.sha256(raw).hexdigest()
    if original_hash != expected_sha256.lower():
        raise ValueError('Saved source SHA256 changed; no copy made')
    patched = patch_scripts(raw)
    shutil.copytree(source, destination, symlinks=True)
    if script.read_bytes() != raw or (destination / name).read_bytes() != raw:
        raise ValueError('Source changed during copy; copied destination preserved for inspection')
    (destination / name).write_bytes(patched)
    return dict(changedScripts=['StationDiagnostics'],
                sourceScriptsSHA256=original_hash,
                candidateScriptsSHA256=hashlib.sha256(patched).hexdigest(),
                pagesVariablesAndBindingsChanged=False, hardwareCommandsSent=0,
                nativeCompileObserved=False, nativeClickObserved=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--expected-scripts-sha256', required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.source, args.destination, args.expected_scripts_sha256), indent=2))
