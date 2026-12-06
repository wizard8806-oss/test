"""Check diagnostic capture against the original Pascal mode predicate."""
import hashlib
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

from _runtime import ROOT, fpc, fpc_units
from patch_oshsky_scada_radio_reader import pack, parse_scripts
from trace_oshsky_remote_mode import ORIGINAL_MODE, TRACED_MODE, build, instrument, patch_scripts


def module():
    remote = (ROOT / 'assets/scada/oshsky-ux-r4/OshskyRemoteControl.pas').read_text()
    return 'interface\nimplementation\n' + remote + '\nend.'


def archive():
    def text(value):
        raw = value.encode('utf-16-le')
        return struct.pack('<I', len(raw) // 2) + raw
    rows = [(1, 'StationDiagnostics', module()),
            (2, 'StationDiagnosticsTimer', 'begin\n  OshRemoteObserve;\nend.'),
            (3, 'Unrelated', 'begin\nend.')]
    return struct.pack('<qIII', 4, 0, 0, len(rows)) + b''.join(
        struct.pack('<q', uid) + text(name) + bytes(17) + pack(code.split('\n'))
        for uid, name, code in rows)


class ModeTraceTests(unittest.TestCase):
    def test_pascal_truth_table_and_exact_single_read(self):
        source = '''program ModeTraceCheck;
{$mode delphi}{$H+}
uses SysUtils;
var RemoteModeTraceCounter:Int64; RemoteModeTraceText:string;
    RemoteStatus:record Text:string; end;
    ProcessMode:Int64; ProcessReadOK:Boolean; Reads:Integer;
function ProcessWord(const Name:string;var Value:Int64):Boolean;
begin Inc(Reads); Value:=ProcessMode; Result:=ProcessReadOK; end;
function RemoteCodeValid(Code:Int64):Boolean;
begin Result:=(Code=1) or (Code=2) or ((Code>=11) and (Code<=14))
  or ((Code>=21) and (Code<=24)); end;
''' + ORIGINAL_MODE.replace('RemoteModeMatches', 'OriginalModeMatches') + '\n' + TRACED_MODE + '''
var Mode,Action,Good:Integer;Expected,Actual:Boolean;Trace:string;
begin
  RemoteModeTraceCounter:=7;
  for Good:=0 to 1 do for Mode:=0 to 91 do for Action:=0 to 25 do begin
    ProcessMode:=Mode;ProcessReadOK:=Good=1;Reads:=0;
    Expected:=OriginalModeMatches(Action);
    if Reads<>1 then raise Exception.Create('original did not read once');
    Reads:=0;Actual:=RemoteModeMatches(Action);
    if (Reads<>1) or (Actual<>Expected) then raise Exception.Create('mode guard changed');
  end;
  ProcessReadOK:=True;ProcessMode:=21;
  if not RemoteModeMatches(11) then raise Exception.Create('MANUAL 21 must accept pump1 action11');
  if RemoteModeMatches(1) then raise Exception.Create('MANUAL 21 must reject AUTO action1');
  if Pos('action=1 word=1 mode=21 match=0',RemoteModeTraceText)=0 then
    raise Exception.Create('trace must identify wrong action');
  ProcessReadOK:=False;
  if RemoteModeMatches(11) then raise Exception.Create('failed read accepted');
  if Pos('word=0',RemoteModeTraceText)=0 then raise Exception.Create('failed read hidden');
  ProcessReadOK:=True;Reads:=0;RemoteModeMatches(11);Trace:=RemoteModeTraceText;
  ProcessMode:=0;
  RemoteStatus.Text:='contract result';OshRemoteModeTraceShow;
  if (Reads<>1) or (RemoteModeTraceText<>Trace) or (Pos(Trace,RemoteStatus.Text)<>1) then
    raise Exception.Create('display reread or lost the captured value');
  RemoteStatus.Text:='new timer result';OshRemoteModeTraceShow;
  if Pos('new timer result',RemoteStatus.Text)=0 then raise Exception.Create('status overwritten');
  Writeln('PASS 4784 mode/read/action combinations and exact captured read');
end.
'''
        compiler = fpc()
        with tempfile.TemporaryDirectory(prefix='oshsky-remote-mode-') as directory:
            file = Path(directory) / 'ModeTraceCheck.pas'
            file.write_text(source)
            completed = subprocess.run([str(compiler), '-Mdelphi', '-Cr', '-Co',
                *(f'-Fu{p}' for p in fpc_units(compiler)), str(file)],
                cwd=directory, capture_output=True, text=True, timeout=30)
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            completed = subprocess.run([str(file.with_suffix(''))], capture_output=True, text=True, timeout=10)
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            self.assertIn('PASS', completed.stdout)

    def test_archive_changes_only_two_modules_and_keeps_entry_guards(self):
        before = parse_scripts(archive())
        after = parse_scripts(patch_scripts(archive()))
        self.assertEqual([row[:3] for row in before], [row[:3] for row in after])
        self.assertEqual(before[2], after[2])
        code = '\n'.join(after[0][3])
        self.assertLess(code.index('  Inc(RemoteModeTraceCounter);'),
                        code.index('  if not RemoteCodeValid(Action) then Exit;'))
        original_prepare = module().split('procedure OshRemotePrepare(', 1)[1].split('procedure OshRemoteConfirm', 1)[0]
        changed_prepare = code.split('procedure OshRemotePrepare(', 1)[1].split('procedure OshRemoteConfirm', 1)[0]
        entry = ("  Inc(RemoteModeTraceCounter);\n"
                 "  RemoteModeTraceText:='RC_TRACE #'+IntToStr(RemoteModeTraceCounter)+"
                 "' action='+IntToStr(Action)+' mode=not-read';\n")
        self.assertEqual(changed_prepare.replace(entry, ''), original_prepare)
        self.assertIn('OshRemoteObserve;\n  OshRemoteModeTraceShow;', '\n'.join(after[1][3]))

    def test_unknown_predicate_and_repeat_are_refused(self):
        with self.assertRaisesRegex(ValueError, 'Unsupported'):
            instrument(module().replace('(Mode=21)', '(Mode=23)'), '  OshRemoteObserve;')
        with self.assertRaisesRegex(ValueError, 'already present'):
            patch_scripts(patch_scripts(archive()))

    def test_copy_is_separate_hash_pinned_and_preserves_bindings(self):
        with tempfile.TemporaryDirectory(prefix='oshsky-mode-copy-') as directory:
            root = Path(directory); source = root / 'source'
            (source / 'Scripts').mkdir(parents=True)
            raw = archive(); (source / 'Scripts/Scripts.ssc').write_bytes(raw)
            for name in ('Pages.spg', 'Variables.svr', 'Servers.ssr'):
                (source / name).write_bytes(name.encode())
            digest = hashlib.sha256(raw).hexdigest()
            with self.assertRaisesRegex(ValueError, 'SHA256 changed'):
                build(source, root / 'wrong', '0' * 64)
            self.assertFalse((root / 'wrong').exists())
            with self.assertRaisesRegex(ValueError, 'outside'):
                build(source, source / 'inside', digest)
            result = build(source, root / 'trace', digest)
            self.assertTrue(result['requiresReadOnlyRuntimeForFirstClick'])
            self.assertFalse(result['writeBehaviorChanged'])
            self.assertEqual((source / 'Scripts/Scripts.ssc').read_bytes(), raw)
            for name in ('Pages.spg', 'Variables.svr', 'Servers.ssr'):
                self.assertEqual((source / name).read_bytes(), (root / 'trace' / name).read_bytes())
            with self.assertRaisesRegex(ValueError, 'Existing destination'):
                build(source, root / 'trace', digest)


if __name__ == '__main__':
    unittest.main()
