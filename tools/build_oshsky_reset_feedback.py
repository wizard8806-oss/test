from pathlib import Path
from build_oshsky_one_click_scada import once, parse_scripts, pack
import hashlib
import shutil


def update(module):
    module = once(module, '  ResetHadLink: Boolean;', '  ResetHadLink: Boolean;\n  ResetNotice: string;')
    module = once(module, "  if Client<>'' then ShowMessageClient(Client,'Адресный сброс ПЧ',MessageText);",
                  "  ResetNotice:=MessageText; R3ResetStatus.Text:=ResetNotice;\n  if Client<>'' then ShowMessageClient(Client,'Адресный сброс ПЧ',MessageText);")
    module = once(module, '  ResetDraftFault:=Code; ResetDraftLabel:=UserLabel;',
                  "  ResetDraftFault:=Code; ResetDraftLabel:=UserLabel;\n  ResetNotice:='ПЧ '+IntToStr(Pump)+' / SCADA / ожидание нового номера ПЛК';")
    module = once(module, "  ResetActorLabel:=UserLabel;\n  ResetActorTicket:=Ticket;",
                  "  ResetNotice:=''; ResetActorLabel:=UserLabel;\n  ResetActorTicket:=Ticket;")
    module = once(module, '  R3ResetStatus.Text:=Summary;',
                  "  if ResetNotice<>'' then R3ResetStatus.Text:=ResetNotice else R3ResetStatus.Text:=Summary;")
    module = once(module, 'SpControlSeconds-ResetDraftTime>30.0)) then ResetForget;',
                  "SpControlSeconds-ResetDraftTime>30.0)) then begin\n    ResetNotice:='ПЧ '+IntToStr(ResetDraftDrive)+' / SCADA / время ожидания нового номера ПЛК истекло'; ResetForget;\n  end;")
    module = once(module, '  begin ResetForget; ResetHadLink:=False;',
                  "  begin if ResetDraftDrive<>0 then ResetNotice:='Связь потеряна при ожидании ответа ПЛК'; ResetForget; ResetHadLink:=False;")
    return module


def build(source, dest):
    name = Path('Scripts/Scripts.ssc')
    data = (source/name).read_bytes()
    if hashlib.sha256(data).hexdigest() != '29f8d36d21a5b809a23104f44dc190a14816441afa445aa00313b18899285aa8':
        raise ValueError('Expected the saved r8d native script archive')
    lines, = [lines for _, n, _, lines in parse_scripts(data) if n == 'StationDiagnostics']
    result = once(data, pack(lines), pack(update('\n'.join(lines)).split('\n')))
    shutil.copytree(source, dest)
    (dest/name).write_bytes(result)
