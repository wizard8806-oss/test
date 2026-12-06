"""Patch confirmation/timer ordering in a separate saved Oshsky project.

This offline copy retains writers. It requires native Compile/Save/reopen;
it neither activates a Server nor sends a command.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil

from patch_oshsky_scada_radio_reader import pack, parse_scripts


SET_ENABLED = """procedure RemoteSetConfirmEnabled(Value: Boolean);
begin
  if RemoteConfirmButton.Enabled<>Value then RemoteConfirmButton.Enabled:=Value;
end;

"""

TICKET_HELPERS = """function RemotePendingReply(Phase, Code, Ticket, Source: Int64): Boolean;
begin
  Result:=(RemoteDraftClient<>'') and (RemoteDraftUser>=0)
    and RemoteCodeValid(RemoteDraftCode) and (RemoteDraftCode=Code)
    and (Phase=1) and (Source=2) and (Ticket<>0) and (Ticket<>RemoteBaseTicket)
    and (SpControlSeconds>=RemoteDraftAt) and (SpControlSeconds-RemoteDraftAt<=30.0);
end;

procedure RemoteCaptureTicket(Phase, Code, Ticket, Source: Int64);
begin
  if (RemoteLocalTicket=0) and RemotePendingReply(Phase,Code,Ticket,Source) then
    RemoteLocalTicket:=Ticket;
end;

function RemoteConfirmationReady(Phase, Code, Ticket, Source: Int64): Boolean;
begin
  Result:=False;
  if not RemotePendingReply(Phase,Code,Ticket,Source) then Exit;
  if (RemoteLocalTicket=0) or (RemoteLocalTicket<>Ticket) then Exit;
  Result:=RemoteModeMatches(Code);
end;

"""

CONFIRM_CAPTURE = """  if (RemoteDraftClient=Client) and (RemoteDraftUser=UserID) then
    RemoteCaptureTicket(Phase,Code,Ticket,Source);
"""

CONFIRM_TRACE = """  RemoteLog('RC_CONFIRM ticket='+IntToStr(Ticket)+' phase='+IntToStr(Phase)+
    ' action='+IntToStr(Code)+' source='+IntToStr(Source)+
    ' clientMatch='+IntToStr(Ord(RemoteDraftClient=Client))+
    ' userMatch='+IntToStr(Ord(RemoteDraftUser=UserID))+
    ' draft='+IntToStr(RemoteDraftCode)+' base='+IntToStr(RemoteBaseTicket)+
    ' local='+IntToStr(RemoteLocalTicket)+
    ' age='+FloatToStr(SpControlSeconds-RemoteDraftAt));
"""

OLD_OBSERVE_CAPTURE = """  if (RemoteDraftCode=Code) and (RemoteDraftCode<>0) and (Phase=1)
    and (Source=2) and (Ticket<>0) and (Ticket<>RemoteBaseTicket) then
    RemoteLocalTicket:=Ticket;"""

CONFIRM_HEADER = """procedure OshRemoteConfirm(const Client, UserLabel: string; UserID: Int64);
var Phase, Code, Ticket, Reason, Source: Int64; Why: string;
begin"""


def once(source, old, new):
    if source.count(old) != 1:
        raise ValueError('Unknown saved remote-control code; insertion refused')
    return source.replace(old, new, 1)


def instrument(module, trace=False):
    if 'RemoteCaptureTicket' in module or 'RC_CONFIRM ticket=' in module:
        raise ValueError('Confirmation patch already present')
    # Keep the exact existing session/phase/source/ticket guard in Confirm.
    guard = """  if (RemoteDraftClient<>Client) or (RemoteDraftUser<>UserID) or (RemoteDraftCode<>Code)
    or (RemoteLocalTicket=0) or (RemoteLocalTicket<>Ticket) or (Source<>2) or (Phase<>1) then"""
    if module.count(guard) != 1:
        raise ValueError('Unknown confirmation guard; preserve it for review')
    module = once(module, 'procedure RemoteForget;\nbegin',
                  SET_ENABLED + 'procedure RemoteForget;\nbegin\n  RemoteSetConfirmEnabled(False);')
    module = once(module, CONFIRM_HEADER, TICKET_HELPERS + CONFIRM_HEADER)
    start = module.index(CONFIRM_HEADER)
    before, confirm = module[:start], module[start:]
    marker = "    begin RemoteForget; RemoteTell(Client,'Нет свежего ответа ПЛК'); Exit; end;\n"
    confirm = once(confirm, marker, marker + (CONFIRM_TRACE if trace else '') + CONFIRM_CAPTURE)
    module = before + confirm
    module = once(module, '  RemoteBaseTicket:=Ticket; RemoteLocalTicket:=0; RemoteDraftAt:=SpControlSeconds;',
                  '  RemoteBaseTicket:=Ticket; RemoteLocalTicket:=0; RemoteDraftAt:=SpControlSeconds;\n'
                  '  RemoteSetConfirmEnabled(False);')
    module = once(module, OLD_OBSERVE_CAPTURE,
                  '  RemoteCaptureTicket(Phase,Code,Ticket,Source);')
    marker = '  if (RemoteLocalTicket<>0) and ((Ticket<>RemoteLocalTicket) or (Phase<>1)) then RemoteForget;'
    module = once(module, marker, marker + '\n'
                  '  RemoteSetConfirmEnabled(RemoteConfirmationReady(Phase,Code,Ticket,Source));')
    marker = "  RemoteStatus.Text:=Summary;"
    if marker not in module:
        marker = "  if RemoteNotice<>'' then RemoteStatus.Text:=RemoteNotice else RemoteStatus.Text:=Summary;"
    module = once(module, marker, marker + '\n'
                  "  if (RemoteDraftCode<>0) and (RemoteLocalTicket=0) then\n"
                  "    RemoteStatus.Text:=RemoteActionText(RemoteDraftCode)+' / Ожидается номер новой заявки от ПЛК';")
    return module


def patch_scripts(raw, trace=False):
    rows = parse_scripts(raw)
    selected = [row for row in rows if row[1] == 'StationDiagnostics']
    if len(selected) != 1:
        raise ValueError('Expected one StationDiagnostics module')
    row = selected[0]
    module = instrument('\n'.join(row[3]), trace=trace)
    result = once(raw, pack(row[3]), pack(module.split('\n')))
    after = parse_scripts(result)
    if len(after) != len(rows):
        raise ValueError('Script count changed')
    for old, new in zip(rows, after):
        if old[:3] != new[:3] or (old[1] != 'StationDiagnostics' and old != new):
            raise ValueError('Native metadata or another script changed')
    return result


def build(source, destination, expected_sha256, trace=False):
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
    changed = patch_scripts(raw, trace=trace)
    shutil.copytree(source, destination, symlinks=True)
    if script.read_bytes() != raw or (destination / relative).read_bytes() != raw:
        raise ValueError('Source changed during copy; preserve copy for inspection')
    (destination / relative).write_bytes(changed)
    return dict(changedScripts=['StationDiagnostics'], sourceScriptsSHA256=digest,
                candidateScriptsSHA256=hashlib.sha256(changed).hexdigest(),
                bindingsChanged=False, confirmationOnlyOnExplicitClick=True,
                diagnosticJournal=trace, nativeCompileObserved=False,
                hardwareCommandsSent=0)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--expected-scripts-sha256', required=True)
    parser.add_argument('--trace-confirm', action='store_true',
                        help='Log local confirmation snapshot; diagnostic copy only')
    args = parser.parse_args()
    print(json.dumps(build(args.source, args.destination, args.expected_scripts_sha256,
                          trace=args.trace_confirm), indent=2))
