"""Execute real Pascal remote handlers against memory-only tag/write sinks.

With --project, also check current native button/event IDs and run its saved
remote module. No Server, OPC connection or physical port is opened.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import unittest

from _runtime import ROOT, fpc, fpc_units
from patch_oshsky_remote_confirmation import CONFIRM_CAPTURE, build, instrument, patch_scripts
from patch_oshsky_scada_radio_reader import pack, parse_scripts

SOURCE = ROOT / 'assets/scada/oshsky-ux-r4/OshskyRemoteControl.pas'

CASES = """
var i,j,Action,Mode,Changes:Integer;
begin
  Data:=TStringList.Create;PrepareSink:=NewSink('RemotePrepare');
  ConfirmSink:=NewSink('RemoteConfirm');RemoteConfirmButton:=TConfirmButton.Create;
  { New reply visible in the click before any observer tick: Start8 then Stop9. }
  Boot;OshRemotePrepare(11,'A','Operator A',3);State(1,2,11,8);
  Check(RemoteLocalTicket=0,'counterexample requires observer not yet run');
  OshRemoteConfirm('A','Operator A',3);
  @@RACE_EXPECTATION@@

  { Both timer-first and click-first order for all ten commands. }
  for j:=0 to 1 do for i:=0 to 9 do begin
    Boot;
    if i<2 then begin Action:=i+1;Mode:=11;end
    else if i<6 then begin Action:=i+9;Mode:=21;end
    else begin Action:=i+15;Mode:=21;end;
    P('StationMode',Mode);OshRemotePrepare(Action,'A','Operator A',0);
    Check((PrepareSink.Writes=1) and (PrepareSink.Last=Action),'exact prepare action');
    Check(not RemoteConfirmButton.Enabled,'confirm waits for its new reply');
    State(1,2,Action,8);
    if j=1 then OshRemoteObserve;
    Check(ConfirmSink.Writes=0,'timer never sends confirmation');
    OshRemoteConfirm('A','Operator A',0);OshRemoteConfirm('A','Operator A',0);
    Check((ConfirmSink.Writes=1) and (ConfirmSink.Last=8),'one explicit confirm both orders');
    Check(not RemoteConfirmButton.Enabled,'consumed intent disables confirmation');
  end;

  Boot;OshRemotePrepare(11,'A','Operator A',3);OshRemoteObserve;
  Check((RemoteLocalTicket=0) and not RemoteConfirmButton.Enabled,'old reply not ready');
  Check(Pos('Ожидается номер новой заявки',RemoteStatus.Text)>0,'old success not shown as current wait');
  State(1,2,11,8);OshRemoteObserve;
  Check(RemoteConfirmButton.Enabled and (ConfirmSink.Writes=0),'ready without auto-confirm');
  Changes:=RemoteConfirmButton.Changes;OshRemoteObserve;OshRemoteObserve;
  Check(RemoteConfirmButton.Changes=Changes,'unchanged ready state does not rewrite Enabled');

  Boot;OshRemotePrepare(11,'A','Operator A',3);State(1,2,11,8);OshRemoteConfirm('A','Operator A',3);
  State(5,2,11,8);OshRemotePrepare(21,'A','Operator A',3);OshRemoteObserve;
  Check(Pos('Ожидается номер новой заявки',RemoteStatus.Text)>0,'current Stop waits for reply');
  Check((Pos('№8',LastLog)>0) and (Pos('Ожидается номер новой заявки',LastLog)=0),
    'previous Start result stays factual in journal');

  { Refusals retain authorization, current tuple, age, freshness and mode checks. }
  for i:=1 to 18 do begin
    Boot;OshRemotePrepare(11,'A','Operator A',3);State(1,2,11,8);
    case i of
      1:begin OshRemoteConfirm('B','Operator B',3);Check(RemoteLocalTicket=0,'foreign client cannot bind');end;
      2:begin OshRemoteConfirm('A','Other user',4);Check(RemoteLocalTicket=0,'foreign user cannot bind');end;
      3:OshRemoteConfirm('','Operator A',3);
      4:OshRemoteConfirm('A','Unauthenticated',-1);
      5:State(1,2,12,8);
      6:State(1,1,11,8);
      7:State(5,2,11,8);
      8:State(1,2,11,0);
      9:State(1,2,11,7);
      10:P('StationMode',0);
      11:SpControlSeconds:=32;
      12:SpControlSeconds:=0;
      13:Route:=0;
      14:BadItem:='StationMode';
      15:BadItem:='RemoteTicket';
      16:P('PlcSchemaVersion',0);
      17:SpControlSeconds:=16;
      18:DivergeTicket:=True;
    end;
    if i>=5 then OshRemoteConfirm('A','Operator A',3);
    Check(ConfirmSink.Writes=0,'unsafe confirmation case '+IntToStr(i));
    if i>=5 then begin
      OshRemoteObserve;
      Check(not RemoteConfirmButton.Enabled,'unsafe reply never ready '+IntToStr(i));
    end;
  end;

  Boot;OshRemotePrepare(11,'A','Operator A',3);State(1,2,11,8);OshRemoteObserve;
  State(1,2,11,9);OshRemoteConfirm('A','Operator A',3);
  Check((RemoteLocalTicket=8) and (ConfirmSink.Writes=0),'bound ticket never silently replaced');
  Boot;OshRemotePrepare(11,'A','Operator A',3);State(1,2,11,8);OshRemoteObserve;
  Route:=0;OshRemoteObserve;Route:=1;OshRemoteObserve;OshRemoteConfirm('A','Operator A',3);
  Check(ConfirmSink.Writes=0,'no reconnect replay');
  Boot;OshRemotePrepare(11,'A','Operator A',3);State(1,2,11,8);
  OshRemoteClientConnected;OshRemoteConfirm('A','Operator A',3);
  Check(ConfirmSink.Writes=0,'new client connection clears old intent');
  Boot;OshRemotePrepare(11,'A','Operator A',3);State(1,2,11,8);
  ConfirmSink.IsGoodQuality:=False;OshRemoteConfirm('A','Operator A',3);
  ConfirmSink.IsGoodQuality:=True;OshRemoteConfirm('A','Operator A',3);
  Check(ConfirmSink.Writes=0,'failed writer never queues a retry');

  { Priority Stop replaces pending Start, but cannot confirm its old ticket. }
  Boot;OshRemotePrepare(11,'A','Operator A',3);State(1,2,11,8);OshRemoteObserve;
  OshRemotePrepare(21,'A','Operator A',3);Check(PrepareSink.Last=21,'priority Stop');
  OshRemoteConfirm('A','Operator A',3);Check(ConfirmSink.Writes=0,'old Start ticket not Stop');
  State(1,2,21,9);OshRemoteConfirm('A','Operator A',3);
  Check((ConfirmSink.Writes=1) and (ConfirmSink.Last=9),'new Stop ticket before timer');
  Writeln('PASS remote confirmation ordering, ten actions, 18 refusals, readiness, single write and priority Stop');
end.
"""


def execute(remote, legacy=False, compiler=None, units=None):
    decl_at = remote.index('function RemoteCodeValid(')
    declarations, routines = remote[:decl_at], remote[decl_at:]
    host = (ROOT / 'tools/fixtures/oshsky-remote-confirmation-host.pas.in').read_text(encoding='utf-8')
    if legacy:
        if routines.count(CONFIRM_CAPTURE) != 1:
            raise ValueError('Expected exact confirmation capture')
        routines = routines.replace(CONFIRM_CAPTURE, '', 1)
        expectation = """Check(ConfirmSink.Writes=0,'legacy click before observer must reproduce rejection');
  Check(Pos('У этого сеанса',LastNotice)>0,'legacy exact rejection');
  Writeln('PASS reproduced legacy confirmation rejection before observer');
end.
"""
        cases = CASES[:CASES.index('  { Both timer-first')]
        cases = cases.replace('@@RACE_EXPECTATION@@', expectation)
    else:
        expectation = """Check((ConfirmSink.Writes=1) and (ConfirmSink.Last=8),'Start8 before observer');
  State(5,2,11,8);OshRemotePrepare(21,'A','Operator A',3);State(1,2,21,9);
  OshRemoteConfirm('A','Operator A',3);
  Check((ConfirmSink.Writes=2) and (ConfirmSink.Last=9),'Stop9 before observer');"""
        cases = CASES.replace('@@RACE_EXPECTATION@@', expectation)
    program = host.replace('@@DECL@@', declarations).replace('@@REMOTE@@', routines).replace('@@CASES@@', cases)
    compiler = Path(compiler) if compiler else fpc()
    units = fpc_units(compiler) if units is None else units
    with tempfile.TemporaryDirectory(prefix='oshsky-confirmation-TEST_ONLY-') as directory:
        path = Path(directory) / 'RemoteConfirmationCheck.pas'
        path.write_text(program, encoding='utf-8')
        result = subprocess.run([str(compiler), '-Mdelphi', '-Cr', '-Co',
            *(f'-Fu{u}' for u in units), str(path)],
            cwd=directory, capture_output=True, text=True, timeout=30)
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)
        binary = path.with_suffix('.exe' if compiler.suffix.lower() == '.exe' else '')
        result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=15)
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)
        return result.stdout.strip()


def legacy_source():
    # Reverse the reviewed edits solely to exercise the native-copy migrator.
    from patch_oshsky_remote_confirmation import CONFIRM_HEADER, OLD_OBSERVE_CAPTURE, SET_ENABLED, TICKET_HELPERS
    code = SOURCE.read_text(encoding='utf-8')
    code = code.replace(SET_ENABLED, '').replace(TICKET_HELPERS, '')
    code = code.replace('  RemoteSetConfirmEnabled(False);\n', '')
    code = code.replace(CONFIRM_CAPTURE, '')
    code = code.replace('  RemoteCaptureTicket(Phase,Code,Ticket,Source);', OLD_OBSERVE_CAPTURE)
    code = code.replace('  RemoteSetConfirmEnabled(RemoteConfirmationReady(Phase,Code,Ticket,Source));\n', '')
    code = code.replace("  if (RemoteDraftCode<>0) and (RemoteLocalTicket=0) then\n"
                        "    RemoteStatus.Text:=RemoteActionText(RemoteDraftCode)+' / Ожидается номер новой заявки от ПЛК';\n", '')
    if 'RemoteCaptureTicket' in code or code.count(CONFIRM_HEADER) != 1:
        raise AssertionError('Unexpected patched source')
    return code


def archive():
    from test_oshsky_remote_mode_trace import archive as seed
    raw = seed()
    rows = parse_scripts(raw)
    row = next(row for row in rows if row[1] == 'StationDiagnostics')
    return raw.replace(pack(row[3]), pack(('interface\nimplementation\n' + legacy_source() + '\nend.').split('\n')), 1)


def saved_remote(project):
    from build_oshsky_one_click_scada import object_record
    from build_oshsky_remote_scada import BUTTONS
    project = Path(project)
    rows = parse_scripts((project / 'Scripts/Scripts.ssc').read_bytes())
    scripts = {name: '\n'.join(lines) for _, name, _, lines in rows}
    ids = {name: uid for uid, name, _, _ in rows}
    pages = (project / 'Pages.spg').read_bytes()
    for name, _, action in [*BUTTONS, ('RemoteConfirmButton', '', None)]:
        event = name + '_Event'
        _, body, _, _ = object_record(pages, name)
        if struct.unpack_from('<q', pages, body + 84)[0] != ids[event]:
            raise AssertionError('Wrong event binding: ' + name)
        expected = ('OshRemoteConfirm(GetClientName,GetUserName,GetUserID);' if action is None else
                    f'OshRemotePrepare({action},GetClientName,GetUserName,GetUserID);')
        if expected not in scripts[event]:
            raise AssertionError('Wrong event argument: ' + name)
    module = scripts['StationDiagnostics']
    start = module.index('var\n  RemoteDraftClient')
    observe = module.index('procedure OshRemoteObserve;\nvar', start)
    end = re.search(r'^end;', module[observe:], re.M)
    if end is None:
        raise ValueError('Observer terminator missing')
    routines = module.index('function RemoteCodeValid(', start)
    other_vars = module.find('\nvar\n', start + 4, routines)
    decl_end = other_vars if other_vars >= 0 else routines
    return module[start:decl_end] + '\n' + module[routines:observe + end.end()]


class ConfirmationTests(unittest.TestCase):
    def test_reproduces_original_click_before_timer_rejection(self):
        self.assertIn('reproduced legacy', execute(SOURCE.read_text(encoding='utf-8'), legacy=True))

    def test_actual_handlers_both_orders_and_fail_closed_guards(self):
        self.assertIn('18 refusals', execute(SOURCE.read_text(encoding='utf-8')))

    def test_migration_preserves_other_scripts_and_current_display_guard(self):
        code = legacy_source()
        self.assertEqual(instrument(code), SOURCE.read_text(encoding='utf-8'))
        # Current local candidate has this extra display guard; preserve it.
        code = code.replace('  if not RemoteLive(Phase,Code,Ticket,Reason,Source) then\n  begin',
                            '  RemoteStart1.Enabled:=True;\n  if not RemoteLive(Phase,Code,Ticket,Reason,Source) then\n  begin')
        self.assertIn('RemoteStart1.Enabled:=True;', instrument(code))
        notice = legacy_source().replace('  RemoteHadLink: Boolean;',
                                        '  RemoteHadLink: Boolean;\n  RemoteNotice: string;')
        notice = notice.replace('  RemoteStatus.Text:=Summary;',
            "  if RemoteNotice<>'' then RemoteStatus.Text:=RemoteNotice else RemoteStatus.Text:=Summary;")
        patched_notice = instrument(notice)
        self.assertIn("if RemoteNotice<>'' then RemoteStatus.Text:=RemoteNotice", patched_notice)
        self.assertIn('18 refusals', execute(patched_notice))
        before = parse_scripts(archive()); after = parse_scripts(patch_scripts(archive()))
        self.assertEqual([r[:3] for r in before], [r[:3] for r in after])
        self.assertEqual(before[1:], after[1:])
        with self.assertRaisesRegex(ValueError, 'already present'):
            patch_scripts(patch_scripts(archive()))
        with self.assertRaisesRegex(ValueError, 'guard'):
            instrument(legacy_source().replace('(RemoteDraftUser<>UserID)', '(RemoteDraftUser<0)'))

    def test_diagnostic_variant_same_handlers_and_copy_is_hash_pinned(self):
        traced = instrument(legacy_source(), trace=True)
        self.assertIn('18 refusals', execute(traced))
        with tempfile.TemporaryDirectory(prefix='oshsky-confirm-copy-') as directory:
            source = Path(directory) / 'working'; (source / 'Scripts').mkdir(parents=True)
            raw = archive(); (source / 'Scripts/Scripts.ssc').write_bytes(raw)
            (source / 'Pages.spg').write_bytes(b'original pages')
            digest = hashlib.sha256(raw).hexdigest()
            destination = Path(directory) / 'candidate'
            with self.assertRaisesRegex(ValueError, 'SHA256 changed'):
                build(source, destination, '0' * 64)
            self.assertFalse(destination.exists())
            with self.assertRaisesRegex(ValueError, 'outside'):
                build(source, source / 'nested', digest)
            result = build(source, destination, digest)
            self.assertFalse(result['bindingsChanged'])
            self.assertEqual((source / 'Scripts/Scripts.ssc').read_bytes(), raw)
            self.assertEqual((source / 'Pages.spg').read_bytes(), (destination / 'Pages.spg').read_bytes())
            with self.assertRaisesRegex(ValueError, 'Existing destination'):
                build(source, destination, digest)

    def test_saved_module_checker_validates_actual_object_event_arguments(self):
        from build_native_operator_console_01 import Builder, string
        from build_oshsky_remote_scada import BUTTONS
        from build_oshsky_selective_scada import with_reset_operator_access
        builder = Builder(json.loads((ROOT / 'ui/native-console/catalog.json').read_text(encoding='utf-8')))
        module = SOURCE.read_text(encoding='utf-8').replace('function RemoteCodeValid(',
            'var\n  UnrelatedNativeVariable: TVendorOnlyType;\nfunction RemoteCodeValid(', 1)
        rows = [(1, 'StationDiagnostics', 'interface\nimplementation\n' + module + '\nend.')]
        objects = []
        for uid, (name, _, action) in enumerate([*BUTTONS, ('RemoteConfirmButton', '', None)], 100):
            call = ('OshRemoteConfirm(GetClientName,GetUserName,GetUserID);' if action is None else
                    f'OshRemotePrepare({action},GetClientName,GetUserName,GetUserID);')
            rows.append((uid, name + '_Event', 'begin\n  ' + call + '\nend.'))
            obj = builder.text(name, name, (0, 0, 100, 40), event=uid)
            objects.append(with_reset_operator_access(obj, [name]))
        def encode(items):
            return struct.pack('<qIII', 200, 0, 0, len(items)) + b''.join(
                struct.pack('<q', uid) + string(name, True) + bytes(17) + pack(code.split('\n'))
                for uid, name, code in items)
        pages = struct.pack('<qI', 2, 1) + builder.page('PageRemoteControl', 'Пуск / Стоп', 1, objects)
        with tempfile.TemporaryDirectory(prefix='oshsky-saved-confirm-') as directory:
            project = Path(directory); (project / 'Scripts').mkdir()
            script = project / 'Scripts/Scripts.ssc'
            script.write_bytes(encode(rows)); (project / 'Pages.spg').write_bytes(pages)
            remote = saved_remote(project)
            self.assertNotIn('UnrelatedNativeVariable', remote)
            self.assertIn('18 refusals', execute(remote))
            bad = [(uid, name, code.replace('Prepare(21,', 'Prepare(1,')) if name == 'RemoteStop1_Event'
                   else (uid, name, code) for uid, name, code in rows]
            script.write_bytes(encode(bad))
            with self.assertRaisesRegex(AssertionError, 'Wrong event argument: RemoteStop1'):
                saved_remote(project)
            script.write_bytes(encode(rows))
            broken = bytearray(pages)
            from build_oshsky_one_click_scada import object_record
            _, body, _, _ = object_record(pages, 'RemoteConfirmButton')
            struct.pack_into('<q', broken, body + 84, 100)
            (project / 'Pages.spg').write_bytes(broken)
            with self.assertRaisesRegex(AssertionError, 'Wrong event binding: RemoteConfirmButton'):
                saved_remote(project)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path)
    parser.add_argument('--compiler', type=Path)
    parser.add_argument('--units', type=Path, nargs='*')
    args, remaining = parser.parse_known_args()
    if args.project:
        print(execute(saved_remote(args.project), compiler=args.compiler, units=args.units))
    else:
        unittest.main(argv=[__file__, *remaining])
