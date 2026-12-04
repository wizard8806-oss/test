"""Keep an operator's current start/stop result visible while the PLC still reports the previous ticket."""
from pathlib import Path
import hashlib
import shutil

from build_oshsky_one_click_scada import once, pack, parse_scripts


def build(source: Path, destination: Path):
    script = Path('Scripts/Scripts.ssc')
    raw = (source / script).read_bytes()
    if hashlib.sha256(raw).hexdigest() != '89bd7ae723281823eb3126ffa58c324542850bf2ecc9a8d9aa3b3fd14d95d143':
        raise ValueError('Expected saved r8e source')
    lines, = [lines for _, name, _, lines in parse_scripts(raw) if name == 'StationDiagnostics']
    module = '\n'.join(lines)
    changes = [
        ('  RemoteHadLink: Boolean;', '  RemoteHadLink: Boolean;\n  RemoteNotice: string;\n  RemoteNoticeTicket: Int64;'),
        ("  if Client<>'' then ShowMessageClient(Client,'Ошский. Пуск / Стоп',Text);",
         "  RemoteNotice:=Text; RemoteNoticeTicket:=RemoteLastTicket; RemoteStatus.Text:=Text;\n  if Client<>'' then ShowMessageClient(Client,'Ошский. Пуск / Стоп',Text);"),
        ('  RemoteBaseTicket:=Ticket; RemoteLocalTicket:=0; RemoteDraftAt:=SpControlSeconds;',
         "  RemoteBaseTicket:=Ticket; RemoteLocalTicket:=0; RemoteDraftAt:=SpControlSeconds;\n  RemoteNotice:=RemoteActionText(Action)+' / ожидание нового номера ПЛК'; RemoteNoticeTicket:=Ticket;"),
        ('or (SpControlSeconds-RemoteDraftAt>30.0)) then RemoteForget;',
         "or (SpControlSeconds-RemoteDraftAt>30.0)) then begin\n    RemoteNotice:=RemoteActionText(RemoteDraftCode)+' / время ожидания истекло'; RemoteNoticeTicket:=Ticket; RemoteForget;\n  end;"),
        ('    RemoteForget; RemoteHadLink:=False;',
         "    if RemoteDraftCode<>0 then begin RemoteNotice:='Связь с ПЛК потеряна во время запроса'; RemoteNoticeTicket:=RemoteLastTicket; end;\n    RemoteForget; RemoteHadLink:=False;"),
        ('  RemoteStatus.Text:=Summary;',
         "  if Ticket<>RemoteNoticeTicket then RemoteNotice:='';\n  if RemoteNotice<>'' then RemoteStatus.Text:=RemoteNotice else RemoteStatus.Text:=Summary;"),
        ('  RemoteActorLabel:=UserLabel; RemoteActorTicket:=Ticket;',
         "  RemoteNotice:=''; RemoteActorLabel:=UserLabel; RemoteActorTicket:=Ticket;"),
    ]
    for old, new in changes:
        module = once(module, old, new)
    result = once(raw, pack(lines), pack(module.split('\n')))
    shutil.copytree(source, destination)
    (destination / script).write_bytes(result)
