"""Run the generated Reset observer with memory-only controls and write sinks."""
from pathlib import Path
import hashlib
import os
import struct
import subprocess
import tempfile
import unittest

from _runtime import ROOT, fpc, fpc_units
from build_oshsky_one_click_scada import update_module
from build_oshsky_reset_feedback import update as with_feedback
from stabilize_oshsky_reset_visibility import build, patch_scripts, stabilize_module
from patch_oshsky_scada_radio_reader import pack, parse_scripts


def legacy_module():
    # Public predecessor, followed by the same one-click/feedback transforms
    # used for native r8f. The unrelated client-connected routine is an anchor.
    source = (ROOT / 'assets/scada/oshsky-ux-r4/OshskySelectiveReset.pas').read_text(encoding='utf-8')
    source += '\nprocedure OshRemoteClientConnected;\nbegin\n  RemoteForget;\nend;\n'
    return with_feedback(update_module(source))


def reviewed_module():
    return stabilize_module(legacy_module())


def host_program(module):
    fixture = (ROOT / 'tools/fixtures/oshsky-selective-scada-host.pas.in').read_text(encoding='utf-8')
    fixture = fixture[:fixture.index('var i:Integer; base: string;')]
    control = '''type TResetButton=class
  private FVisible:Boolean;
  public Assignments:Integer; Captured:Boolean;
    procedure SetVisible(Value:Boolean);
    property Visible:Boolean read FVisible write SetVisible;
  end;
  TM_Variable=class'''
    fixture = fixture.replace('type TM_Variable=class', control)
    setter = '''procedure TResetButton.SetVisible(Value:Boolean);
begin
  Inc(Assignments); if not Value then Captured:=False; FVisible:=Value;
end;
'''
    fixture = fixture.replace('procedure TM_Variable.Store(Value: Integer);', setter + 'procedure TM_Variable.Store(Value: Integer);')
    start = module.index('function ResetLive(')
    end = module.index('\nprocedure OshRemoteClientConnected;')
    buttons = ','.join(f'{prefix}{i}' for prefix in ('StationReset', 'R3Reset') for i in range(1, 5))
    fixture = fixture.replace('@@DECL@@', module[:start] + '\n  ' + buttons + ':TResetButton;')
    fixture = fixture.replace('@@RESET@@', module[start:end]).replace('@@CLICKS@@', '')
    allocate = '\n'.join(f'  {prefix}{i}:=TResetButton.Create;' for prefix in ('StationReset', 'R3Reset') for i in range(1, 5))
    # The capture flag models a press being cancelled by hiding a control.
    # Assignment counts also assert the observable source property directly;
    # this does not assert undocumented native Simple-Scada event behaviour.
    return fixture + '''
var i,BeforeMain,BeforeDiagnostic:Integer; base:string;
begin
  Data:=TStringList.Create;
  PrepareSink:=NewSink('ResetScadaPrepare');ConfirmSink:=NewSink('ResetScadaConfirm');
  CurrentClient:='A';CurrentName:='Operator';CurrentID:=3;Route:=1;
''' + allocate + '''
  P('MapVersion',32);P('PlcSchemaVersion',27110);P('PlcAliveCounter',111);
  P('ResetVersion',27429);P('FaultExportVersion',27428);
  for i:=1 to 4 do begin
    base:='Vfd'+IntToStr(i)+'Fault';P(base+'Sequence',11);P(base+'OwnFresh',1);P(base+'Confirmed',9);
    P('ResetInhibit'+IntToStr(i),0);
  end;
  State(5,1,1,30,9,0);OshResetObserve;
  Check(StationReset1.Visible and R3Reset1.Visible,'fresh fault shows controls');
  BeforeMain:=StationReset1.Assignments;BeforeDiagnostic:=R3Reset1.Assignments;
  StationReset1.Captured:=True;R3Reset1.Captured:=True;
  for i:=1 to 12 do OshResetObserve;
  Check((StationReset1.Assignments=BeforeMain) and (R3Reset1.Assignments=BeforeDiagnostic),
        'unchanged refresh must not reassign Visible');
  Check(StationReset1.Captured and R3Reset1.Captured,'refresh keeps model press');
  Check(StationReset2.Visible and StationReset3.Visible and StationReset4.Visible,'four targets');
  Check((PrepareSink.Writes=0) and (ConfirmSink.Writes=0),'refresh cannot command');

  Route:=0;OshResetObserve;
  Check(not StationReset1.Visible and not R3Reset1.Visible,'lost route hides');
  Check(not StationReset1.Captured and not R3Reset1.Captured,'invalid route cancels model press');
  Check(not StationReset2.Visible and not StationReset3.Visible and not StationReset4.Visible,'lost route all targets');
  BeforeMain:=StationReset1.Assignments;OshResetObserve;
  Check(StationReset1.Assignments=BeforeMain,'repeated invalid route does not reassign');
  Route:=1;OshResetObserve;
  P('Vfd2FaultOwnFresh',0);OshResetObserve;
  Check(not StationReset2.Visible and not R3Reset2.Visible,'stale own data hides');
  Check(StationReset1.Visible and StationReset3.Visible,'other own data retained');
  P('Vfd2FaultOwnFresh',1);OshResetObserve;

  P('Vfd1FaultConfirmed',0);P('ResetInhibit1',1);OshResetObserve;
  Check(R3Reset1.Visible and not StationReset1.Visible,'zero held: diagnostic only');
  P('ResetInhibit1',0);OshResetObserve;
  Check(not R3Reset1.Visible and not StationReset1.Visible,'zero released hides both');
  P('Vfd1FaultConfirmed',9);State(2,2,1,30,9,0);OshResetObserve;
  Check(not R3Reset1.Visible and not StationReset1.Visible,'busy hides');
  State(5,1,1,30,9,0);OshResetObserve;
  OshResetPrepare(1,CurrentClient,CurrentName,CurrentID);OshResetObserve;
  Check((PrepareSink.Writes=1) and (ConfirmSink.Writes=0),'single intentional prepare');
  Check(not StationReset1.Visible,'pending draft hides');
  CurrentClient:='';CurrentID:=-1;
  State(1,2,1,31,9,0);OshResetObserve;OshResetObserve;
  Check((ConfirmSink.Writes=1) and (ConfirmSink.Last=31),'captured actor confirms once');

  CurrentClient:='A';CurrentID:=3;State(6,2,1,31,9,9);OshResetObserve;
  OshResetPrepare(1,CurrentClient,CurrentName,CurrentID);
  Route:=0;OshResetObserve;Route:=1;State(1,2,1,32,9,0);OshResetObserve;
  Check((PrepareSink.Writes=2) and (ConfirmSink.Writes=1),'no reconnect replay');
  Writeln('PASS stable refresh; four targets; route/freshness/busy guards; zero reconcile; one-shot intent; no replay');
end.
'''


class ResetVisibilityTests(unittest.TestCase):
    def execute(self, module):
        compiler = fpc()
        with tempfile.TemporaryDirectory(prefix='oshsky-visibility-TEST_ONLY-') as area:
            source = Path(area) / 'VisibilityCheck.pas'
            source.write_text(host_program(module), encoding='utf-8')
            compiled = subprocess.run([str(compiler), '-Mdelphi', '-Cr', '-Co',
                                       *(f'-Fu{u}' for u in fpc_units(compiler)), source.name],
                                      cwd=area, text=True, capture_output=True, timeout=60)
            self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
            exe = source.with_suffix('.exe' if os.name == 'nt' else '')
            return subprocess.run([str(exe)], cwd=area, text=True, capture_output=True, timeout=10)

    def test_previous_observer_reproduces_intermediate_visibility_assignments(self):
        result = self.execute(legacy_module())
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('unchanged refresh must not reassign Visible', result.stdout + result.stderr)

    def test_stabilized_observer_refresh_and_command_guards(self):
        result = self.execute(reviewed_module())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('PASS stable refresh', result.stdout)


def script_archive():
    def string(text):
        value = text.encode('utf-16-le')
        return struct.pack('<I', len(value) // 2) + value
    rows = [(1, 'StationDiagnostics', legacy_module().split('\n')),
            (2, 'Unrelated', ['begin', 'end.'])]
    return struct.pack('<qIII', 3, 0, 0, len(rows)) + b''.join(
        struct.pack('<q', uid) + string(name) + bytes(17) + pack(lines)
        for uid, name, lines in rows)


class SavedCopyTests(unittest.TestCase):
    def test_only_selected_module_changes_and_repeat_is_refused(self):
        before = parse_scripts(script_archive())
        after_raw = patch_scripts(script_archive())
        after = parse_scripts(after_raw)
        self.assertEqual([r[:3] for r in before], [r[:3] for r in after])
        self.assertEqual(before[1], after[1])
        self.assertEqual('\n'.join(after[0][3]), reviewed_module())
        with self.assertRaisesRegex(ValueError, 'already stabilized'):
            patch_scripts(after_raw)
        unsupported = legacy_module().replace('and (OwnCode<>0);', 'and (OwnCode>=0);')
        with self.assertRaisesRegex(ValueError, 'insertion site'):
            stabilize_module(unsupported)

    def test_copy_preserves_source_and_other_files_and_requires_hash(self):
        with tempfile.TemporaryDirectory(prefix='oshsky-visibility-copy-') as directory:
            root = Path(directory)
            source = root / 'source'
            (source / 'Scripts').mkdir(parents=True)
            original = script_archive()
            (source / 'Scripts/Scripts.ssc').write_bytes(original)
            (source / 'Pages.spg').write_bytes(b'synthetic pages with original click IDs')
            (source / 'Variables.svr').write_bytes(b'synthetic variable metadata')
            digest = hashlib.sha256(original).hexdigest()
            with self.assertRaisesRegex(ValueError, 'SHA256 changed'):
                build(source, root / 'wrong', '0' * 64)
            self.assertFalse((root / 'wrong').exists())
            with self.assertRaisesRegex(ValueError, 'outside'):
                build(source, source / 'nested', digest)
            self.assertFalse((source / 'nested').exists())
            result = build(source, root / 'candidate', digest)
            self.assertEqual(result['changedScripts'], ['StationDiagnostics'])
            self.assertEqual((source / 'Scripts/Scripts.ssc').read_bytes(), original)
            for name in ('Pages.spg', 'Variables.svr'):
                self.assertEqual((source / name).read_bytes(), (root / 'candidate' / name).read_bytes())
            self.assertFalse(result['nativeClickObserved'])
            with self.assertRaisesRegex(ValueError, 'Existing destination'):
                build(source, root / 'candidate', digest)


if __name__ == '__main__':
    unittest.main()
