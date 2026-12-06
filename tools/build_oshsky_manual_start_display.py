"""Apply the manual Start display guard to the verified Oshsky r8h in a new copy."""
import argparse
import hashlib
from pathlib import Path
import shutil

from patch_oshsky_scada_radio_reader import pack, parse_scripts

R8H = 'f4d1ac51605f32f134c3da1d0157ab47d7233d9c27433a128d7441f3f08b6534'


def build(source, destination):
    source = source.resolve()
    destination = destination.resolve()
    if destination.exists() or destination.is_relative_to(source):
        raise ValueError('A separate new destination is required')
    script = Path('Scripts/Scripts.ssc')
    raw = (source / script).read_bytes()
    if hashlib.sha256(raw).hexdigest() != R8H:
        raise ValueError('Unexpected source')
    rows = parse_scripts(raw)
    changed = raw
    for _, name, _, lines in rows:
        if name != 'StationDiagnostics':
            continue
        body = '\n'.join(lines)
        marker = 'procedure OshRemoteObserve;\nvar Phase, Code, Ticket, Reason, Source: Int64; Summary, Actor: string;\nbegin'
        guard = """procedure OshRemoteObserve;
var Phase, Code, Ticket, Reason, Source, StationMode: Int64;
    Summary, Actor: string; ManualStartAvailable: Boolean;
begin
  ManualStartAvailable:=ProcessWord('StationMode',StationMode);
  ManualStartAvailable:=ManualStartAvailable and
    ((StationMode=20) or (StationMode=21) or (StationMode=22));
  RemoteStart1.Enabled:=ManualStartAvailable;
  RemoteStart2.Enabled:=ManualStartAvailable;
  RemoteStart3.Enabled:=ManualStartAvailable;
  RemoteStart4.Enabled:=ManualStartAvailable;"""
        if body.count(marker) != 1:
            raise ValueError('Observer differs from r8h')
        changed = changed.replace(pack(lines), pack(body.replace(marker, guard).split('\n')), 1)
    after = parse_scripts(changed)
    if len(rows) != len(after) or [a[1] for a,b in zip(rows,after) if a != b] != ['StationDiagnostics']:
        raise ValueError('Unexpected script changes')
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns('Compiled'))
    (destination / script).write_bytes(changed)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    build(args.source, args.destination)
