"""Add a diagnostic snapshot of the exact RemoteModeMatches call offline.

The copied project retains its writers. Native compilation and a verified
read-only runtime are required before the first diagnostic click.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil

from patch_oshsky_scada_radio_reader import pack, parse_scripts


ORIGINAL_MODE = """function RemoteModeMatches(Code: Int64): Boolean;
var Mode: Int64;
begin
  Result:=False;
  if not ProcessWord('StationMode',Mode) then Exit;
  if (Code=1) or (Code=2) then
    Result:=(Mode=10) or (Mode=11) or (Mode=12)
  else if RemoteCodeValid(Code) then
    Result:=(Mode=20) or (Mode=21) or (Mode=22);
end;"""

TRACED_MODE = """function RemoteModeMatches(Code: Int64): Boolean;
var Mode: Int64; ReadOK: Boolean;
begin
  Mode:=0;
  ReadOK:=ProcessWord('StationMode',Mode);
  Result:=False;
  if ReadOK then begin
    if (Code=1) or (Code=2) then
      Result:=(Mode=10) or (Mode=11) or (Mode=12)
    else if RemoteCodeValid(Code) then
      Result:=(Mode=20) or (Mode=21) or (Mode=22);
  end;
  RemoteModeTraceText:='RC_TRACE #'+IntToStr(RemoteModeTraceCounter)+
    ' action='+IntToStr(Code)+' word='+IntToStr(Ord(ReadOK))+
    ' mode='+IntToStr(Mode)+' match='+IntToStr(Ord(Result));
end;

procedure OshRemoteModeTraceShow;
begin
  if RemoteModeTraceText<>'' then
    RemoteStatus.Text:=RemoteModeTraceText+#13#10+RemoteStatus.Text;
end;"""


def once(source, old, new):
    if source.count(old) != 1:
        raise ValueError('Unexpected diagnostic insertion site')
    return source.replace(old, new, 1)


def instrument(module, timer):
    if 'RemoteModeTraceText' in module or 'OshRemoteModeTraceShow' in timer:
        raise ValueError('Remote mode tracing is already present')
    module = once(module, '  RemoteHadLink: Boolean;',
                  '  RemoteHadLink: Boolean;\n  RemoteModeTraceCounter: Int64;\n  RemoteModeTraceText: string;')
    module = once(module, 'interface\n', 'interface\nprocedure OshRemoteModeTraceShow;\n')
    match = re.search(r'^function RemoteModeMatches\(Code: Int64\): Boolean;\n.*?^end;',
                      module, re.M | re.S)
    if match is None or ''.join(match.group().split()) != ''.join(ORIGINAL_MODE.split()):
        raise ValueError('Unsupported RemoteModeMatches body; preserve unknown guards')
    module = module[:match.start()] + TRACED_MODE + module[match.end():]
    entries = list(re.finditer(r'^procedure OshRemotePrepare\([^\n]+\);\nvar[^\n]+\nbegin\n', module, re.M))
    if len(entries) != 1:
        raise ValueError('Expected one implemented OshRemotePrepare entry')
    at = entries[0].end()
    module = module[:at] + ("  Inc(RemoteModeTraceCounter);\n"
        "  RemoteModeTraceText:='RC_TRACE #'+IntToStr(RemoteModeTraceCounter)+"
        "' action='+IntToStr(Action)+' mode=not-read';\n") + module[at:]
    timer = once(timer, '  OshRemoteObserve;', '  OshRemoteObserve;\n  OshRemoteModeTraceShow;')
    return module, timer


def patch_scripts(raw):
    rows = parse_scripts(raw)
    selected = {}
    for name in ('StationDiagnostics', 'StationDiagnosticsTimer'):
        matches = [row for row in rows if row[1] == name]
        if len(matches) != 1:
            raise ValueError('Expected one ' + name)
        selected[name] = matches[0]
    module, timer = instrument(*('\n'.join(selected[name][3]) for name in selected))
    result = raw
    for name, text in zip(selected, (module, timer)):
        result = once(result, pack(selected[name][3]), pack(text.split('\n')))
    after = parse_scripts(result)
    if len(after) != len(rows):
        raise ValueError('Script count changed')
    for old, new in zip(rows, after):
        if old[:3] != new[:3] or (old[1] not in selected and old != new):
            raise ValueError('Unrelated script or native metadata changed')
    return result


def build(source, destination, expected_sha256):
    source, destination = Path(source).resolve(), Path(destination).absolute()
    if not re.fullmatch(r'[a-fA-F0-9]{64}', expected_sha256):
        raise ValueError('Explicit SHA256 required')
    if destination.exists() or destination.is_symlink():
        raise ValueError('Existing destination preserved')
    if destination.resolve().is_relative_to(source):
        raise ValueError('Destination must be outside source')
    relative = Path('Scripts/Scripts.ssc')
    script = source / relative
    if script.is_symlink() or script.parent.is_symlink():
        raise ValueError('Script symlink is unsupported')
    raw = script.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != expected_sha256.lower():
        raise ValueError('Source SHA256 changed; no copy made')
    changed = patch_scripts(raw)
    shutil.copytree(source, destination, symlinks=True)
    if script.read_bytes() != raw or (destination / relative).read_bytes() != raw:
        raise ValueError('Source changed during copy; preserve copy for inspection')
    (destination / relative).write_bytes(changed)
    return dict(changedScripts=['StationDiagnostics', 'StationDiagnosticsTimer'],
                sourceScriptsSHA256=digest,
                candidateScriptsSHA256=hashlib.sha256(changed).hexdigest(),
                bindingsChanged=False, writeBehaviorChanged=False,
                requiresReadOnlyRuntimeForFirstClick=True,
                nativeCompileObserved=False, nativeClickObserved=False,
                hardwareCommandsSent=0)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--expected-scripts-sha256', required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.source, args.destination, args.expected_scripts_sha256), indent=2))
