"""End-to-end tests use real Git repositories and CMS, never the office or GitHub."""
import json
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import relay as r


SOURCE = "a" * 40
SPEC = {"mode": "analysis", "task": "PRIVATE_TASK", "checks": {"sample": "Объяснить вывод"}}
FACTS = dict(profiles=3, enabled=1, tcp=0, udp=0, outside_loopback=0)


def answer(home, job, facts):
    return {"summary": "PRIVATE_RESPONSE", "answers": {
        k: {"evidence": "test evidence", "verdict": "pass"} for k in job["checks"]}}


class ExchangeFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = tempfile.TemporaryDirectory()
        cls.keys = Path(cls.store.name)
        for role in ("cloud", "office"):
            path = cls.keys / role
            path.mkdir()
            r.Identity(path, path / "cloud.crt", role == "office").provision()

    @classmethod
    def tearDownClass(cls):
        cls.store.cleanup()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "Проверка связи"
        self.root.mkdir()
        self.ticket = self.root / "pairing.bin"
        self.ticket.write_bytes(secrets.token_bytes(32))
        self.url = str(self.root / "remote.git")
        subprocess.run(["git", "init", "--quiet", "--bare", self.url], check=True)
        self.cert = self.root / "cloud/cloud.crt"
        for role in ("cloud", "office"):
            shutil.copytree(self.keys / role, self.root / role)
        self.cloud = self.client(False)
        self.office = self.client(True)
        self.task = json.loads((r.ROOT / "pilot.json").read_bytes())
        self.cloud.submit(r.PILOT, SOURCE, self.task)
        self.ai = patch.object(r, "ask_codex", side_effect=answer).start()
        self.ps = patch.object(r, "snapshot", return_value=FACTS).start()
        self.addCleanup(patch.stopall)

    def client(self, worker):
        return r.Relay(self.root / ("office" if worker else "cloud"), worker, self.ticket,
                       self.url, self.cert)

    def pair(self):
        self.office.poll()
        self.cloud.poll()


class Exchange(ExchangeFixture):
    def test_delivery_audit_review_and_second_job(self):
        self.pair()
        self.cloud.respond(r.PILOT, "PRIVATE_REVIEW")
        self.cloud.submit("another-002", SOURCE, SPEC)
        self.office.poll()
        self.cloud.poll()
        first = self.office.inspect(r.PILOT)
        second = self.cloud.inspect("another-002")
        self.assertEqual(first["review"]["note"], "PRIVATE_REVIEW")
        self.assertEqual(second["report"]["analysis"]["summary"], "PRIVATE_RESPONSE")
        self.assertEqual(second["audit"]["result"], "checked")
        self.assertEqual(first["verification"]["result"], "checked")
        self.assertEqual(self.ai.call_count, 2)
        self.assertEqual(self.ps.call_count, 1)
        for name in self.cloud.box.files:
            data = self.cloud.box.read(name)
            self.assertNotIn(b"PRIVATE_", data)
            self.assertNotIn(self.ticket.read_bytes(), data)
            self.assertNotIn(b"PRIVATE KEY", data)
        self.assertFalse((self.root / "office/.git").exists())
        self.assertTrue((self.root / "office/mail.git/HEAD").exists())

    def test_no_duplicate_after_restart_or_stale_claim(self):
        self.office.box.sync()
        self.office.ident.enroll(self.office.box, self.ticket)
        second = self.client(True)
        second.box.sync()
        job = second.get(r.PILOT, "job")
        second.home = self.root
        self.office.poll()
        with self.assertRaises(r.Error):
            second.handle(job)
        self.client(True).poll()
        self.assertEqual(self.ai.call_count, 1)
        with self.assertRaises(r.Error):
            self.cloud.submit(r.PILOT, SOURCE, self.task)

    def test_network_loss_preserves_report_and_does_not_rerun(self):
        append = self.office.box.append

        def offline(name, data):
            if name.endswith(".report"):
                raise r.Error("offline")
            append(name, data)

        with patch.object(self.office.box, "append", side_effect=offline), self.assertRaises(r.Error):
            self.office.poll()
        pending = self.office.home / (r.PILOT + ".report.pending")
        data = pending.read_bytes()
        self.client(True).poll()
        self.cloud.poll()
        self.assertEqual(self.ai.call_count, 1)
        self.assertFalse(pending.exists())
        self.assertEqual(self.cloud.box.read(r.PILOT + ".report"), data)

    def test_crash_after_ack_never_reexecutes(self):
        self.ai.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.office.poll()
        self.client(True).poll()
        self.cloud.poll()
        self.assertEqual(self.ai.call_count, 1)
        self.assertEqual(set(self.cloud.inspect(r.PILOT)), {"job", "ack"})

    def test_corrupt_signature_rejected_before_execution(self):
        self.office.box.sync()
        content = self.office.box.read(r.PILOT + ".job")
        bad = content[:-1] + bytes([content[-1] ^ 1])
        with self.assertRaises(r.Error):
            self.office.ident.unpack(bad, self.cert, True)
        with self.assertRaises(r.Error):
            self.office.ident.unpack(content, self.office.ident.office, True)
        self.ai.assert_not_called()
        self.ps.assert_not_called()

    def test_unknown_office_and_changed_key(self):
        self.office.poll()
        self.ticket.write_bytes(secrets.token_bytes(32))
        with self.assertRaisesRegex(r.Error, "код подключения"):
            self.cloud.poll()
        self.assertFalse(self.cloud.ident.office.exists())
        self.office.ident.office.write_bytes(self.cert.read_bytes())
        with self.assertRaisesRegex(r.Error, "сертификат"):
            self.office.poll()

    def test_replayed_request_under_different_name(self):
        self.pair()
        self.cloud.box.append("other-id.job", self.cloud.box.read(r.PILOT + ".job"))
        with self.assertRaises(r.Error):
            self.office.poll()
        self.assertEqual(self.ai.call_count, 1)

    def test_incorrect_job_hash_rejected(self):
        self.office.box.sync()
        self.office.ident.enroll(self.office.box, self.ticket)
        self.office.send(r.PILOT, "ack", job_hash="f" * 64, at=int(time.time()))
        self.cloud.box.sync()
        self.cloud.ident.enroll(self.cloud.box, self.ticket)
        with self.assertRaisesRegex(r.Error, "подменено"):
            self.cloud.inspect(r.PILOT)

    def test_manual_never_executes(self):
        self.pair()
        self.cloud.submit("manual-003", SOURCE, dict(SPEC, mode="manual"))
        self.office.poll()
        self.assertNotIn("report", self.office.inspect("manual-003"))
        self.assertEqual(self.ai.call_count, 1)
        self.office.respond("manual-003", "Сохранён отчёт о проверке по согласованию")
        self.cloud.poll()
        self.assertEqual(self.cloud.inspect("manual-003")["audit"]["issues"], ["manual_review"])
        with self.assertRaises(r.Error):
            self.office.respond("manual-003", "Нельзя заменить старый ответ")

    def test_expired(self):
        with patch.object(r.time, "time", return_value=time.time() + 8 * 86400):
            self.office.poll()
        self.assertNotIn(r.PILOT + ".ack", self.office.box.files)
        self.ai.assert_not_called()
        self.ps.assert_not_called()

    def test_incomplete_and_unknown_never_pass(self):
        self.ps.return_value = dict(FACTS, enabled=0, outside_loopback=1, tcp=1)
        self.ai.side_effect = r.Error("private error")
        self.pair()
        chain = self.cloud.inspect(r.PILOT)
        self.assertEqual(chain["audit"]["result"], "attention")
        self.assertEqual(set(chain["audit"]["issues"]),
                         {"no_enabled_profile", "non_loopback_binding", "execution", "incomplete"})
        self.assertNotIn("private error", json.dumps(chain))
        self.assertEqual(chain["report"]["snapshot"]["profiles"], 3)
        test = answer(None, self.task, None)
        test["answers"]["snapshot"]["verdict"] = "unknown"
        result = r.audit(chain["job"], chain["ack"], dict(chain["report"], analysis=test))
        self.assertIn("check_snapshot", result["issues"])

    def test_only_expected_windows_fields(self):
        self.ps.return_value = dict(FACTS, local_address="private")
        self.pair()
        report = self.cloud.inspect(r.PILOT)["report"]
        self.assertIsNone(report["snapshot"])
        self.assertIsNone(self.ai.call_args.args[2])
        self.assertEqual(report["error"], "snapshot_failed")

    def test_reject_command_and_path_in_job(self):
        for bad in ("../x", "-opt", "a\n", "ab", "MyScript.cmd"):
            with self.assertRaises(r.Error):
                self.cloud.submit(bad, SOURCE, SPEC)
        for mode in ("shell", "write", "admin"):
            with self.assertRaises(r.Error):
                r.validate_job(dict(SPEC, id="demo", source=SOURCE, mode=mode, issued=1, expires=2))

    def test_fixed_before_registration_and_encrypted_result(self):
        self.cloud.submit(r.TYPES, SOURCE, r.TYPE_SPEC)
        self.cloud.submit(r.STATION, SOURCE, r.STATION_SPEC)
        self.assertNotIn("office.json", self.cloud.box.files)
        for jid, spec in r.FIXED.items():
            envelope = self.cloud.box.read(jid + ".job")
            self.assertNotIn(spec["task"].encode(), envelope)
            self.assertEqual(self.cloud.get(jid, "job")["task"], spec["task"])
        rows = [dict(tag=f"Pump{i+1}RunMinutes", address=str(2200+2*i),
                     device_type="uint32", server_type="uint32", scada_type=7,
                     variable_id=i+71, external=1, bit=-1, offset=0, scaling=0,
                     holding=True, raw=True, inherit="True", tag_order="10325476",
                     device_order="10325476") for i in range(4)]
        rows[2]["scada_type"] = 6
        with patch.object(r, "read_types", return_value=rows) as probe, \
                patch.object(r, "station_session") as start:
            self.office.poll(only=r.FIXED)
            self.client(True).poll(only=r.FIXED)
            probe.assert_called_once()
            start.assert_not_called()
        self.ai.assert_not_called()
        self.ps.assert_not_called()
        self.cloud.poll()
        self.assertNotIn(b"Pump1RunMinutes", self.cloud.box.read(r.TYPES + ".report"))
        self.assertEqual(self.cloud.inspect(r.TYPES)["audit"]["issues"], ["type_3"])
        self.assertEqual(set(self.cloud.inspect(r.STATION)), {"job", "ack"})
        self.assertFalse(r.valid_types(rows + [rows[0]]))
        self.assertFalse(r.valid_types([dict(row, path="private") for row in rows]))
        self.assertEqual(r.type_issues(rows[:-1]), ["incomplete"])

    def test_failed_read_updates_status(self):
        self.cloud.submit(r.TYPES, SOURCE, r.TYPE_SPEC)
        with patch.object(r, "read_types", side_effect=r.Error("private details")):
            self.office.poll(only=r.FIXED)
        self.cloud.poll()
        record = self.cloud.inspect(r.TYPES)
        self.assertNotIn("private details",str(record))
        self.assertEqual(record["report"]["error"], "types_unavailable")
        self.assertEqual(record["audit"]["result"], "attention")

    def test_fixed_only_and_tampered_local_template(self):
        with self.assertRaises(r.Error):
            self.cloud.submit(r.STATION, SOURCE, dict(r.STATION_SPEC, task="unapproved"))
        with self.assertRaises(r.Error):
            self.cloud.submit("not-linked", SOURCE, SPEC)
        self.cloud.submit(r.STATION, SOURCE, r.STATION_SPEC)
        with patch.dict(r.FIXED, {r.STATION: dict(r.STATION_SPEC, task="changed")}):
            with self.assertRaises(r.Error):
                self.office.poll(only=r.FIXED)
        self.assertNotIn(r.STATION + ".ack", self.office.box.files)

    def test_owner_initiated_interactive_session_once(self):
        self.cloud.submit(r.TYPES, SOURCE, r.TYPE_SPEC)
        self.cloud.submit(r.STATION, SOURCE, r.STATION_SPEC)
        (self.root / "CodexProjects/pump-station/.git").mkdir(parents=True)
        with patch.object(r, "read_types", side_effect=r.Error("no files")):
            self.office.poll(only=r.FIXED)
        with patch.object(r.Path, "home", return_value=self.root), \
                patch.object(r, "cli", return_value=["local-codex"]), \
                patch.object(r.sp, "CREATE_NEW_CONSOLE", 16, create=True), \
                patch.object(r.Relay, "poll"):
            # Intercept only the app launch, leaving openssl/git calls intact.
            real_popen = r.sp.Popen
            started = []
            def popen(cmd, **kwargs):
                if cmd[0] != "local-codex":
                    return real_popen(cmd, **kwargs)
                started.append((cmd, kwargs))
            with patch.object(r.sp, "Popen", side_effect=popen):
                r.station_session(self.office)
                r.station_session(self.office)
            self.assertEqual(len(started), 1)
            cmd, kwargs = started[0]
            self.assertEqual(cmd[:3], ["local-codex", "-C", str(self.root / "CodexProjects/pump-station")])
            self.assertTrue(cmd[-1].startswith(r.STATION_SPEC["task"]))
            self.assertNotIn("--dangerously", str(cmd))
            self.assertEqual(kwargs["creationflags"], 16)

    def test_expired_station_cannot_launch(self):
        self.cloud.submit(r.STATION, SOURCE, r.STATION_SPEC)
        self.office.poll(only=r.FIXED)
        with patch.object(r.time, "time", return_value=time.time() + 8*86400), \
                patch.object(r, "cli") as cli, self.assertRaisesRegex(r.Error, "истекло"):
            r.station_session(self.office)
        cli.assert_not_called()


class Launcher(unittest.TestCase):
    def test_listener_lock_released(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            with r.single_instance(home):
                with self.assertRaises(r.Error), r.single_instance(home):
                    self.fail("second listener")
            with r.single_instance(home):
                pass

    def test_codex_stdin_and_fixed_options(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            fake = home / "cli.py"
            fake.write_text("""
import json, sys
from pathlib import Path
args = sys.argv[1:]
assert args[0] == 'exec' and args[-1] == '-'
for key in ('--ignore-user-config', '--ignore-rules', '--ephemeral', '--skip-git-repo-check'):
    assert key in args
assert args[args.index('--sandbox')+1] == 'read-only'
for key in ('shell_tool', 'computer_use', 'unified_exec', 'hooks', 'plugins', 'multi_agent'):
    assert args[args.index(key)-1] == '--disable'
assert not any('PRIVATE_TASK' in x for x in args)
assert 'PRIVATE_TASK' in sys.stdin.buffer.read().decode('utf8')
shape = json.loads(Path('schema.json').read_bytes())
assert shape['properties']['answers']['required'] == ['sample']
Path('answer.json').write_text('{"summary":"ok","answers":{"sample":{"verdict":"pass","evidence":"ok"}}}')
""", encoding="utf-8")
            with patch.object(r, "cli", return_value=[sys.executable, str(fake)]):
                result = r.ask_codex(home, dict(SPEC, task='PRIVATE_TASK & "a" $(false)'), None)
            self.assertTrue(r.valid_analysis(SPEC, result))
            self.assertEqual(list(home.iterdir()), [fake])

    def test_explicit_size_limits_and_no_control_fields(self):
        for s in ("", " ", "я" * 18000):
            self.assertFalse(r.text_field(s, 32000))
        self.assertFalse(r.valid_snapshot(dict(FACTS, profiles=True)))
        self.assertFalse(r.valid_snapshot(dict(FACTS, outside_loopback=4)))
        self.assertFalse(r.valid_analysis(SPEC, dict(answer(None, SPEC, None), command="open")))

    def test_snapshot_is_fixed_and_passive(self):
        self.assertIn("50005..50008", r.SNAPSHOT)
        self.assertNotRegex(r.SNAPSHOT, r"(?i)(set-|new-|remove-|invoke-|start-|stop-|test-net|connect-)")


PWSH = shutil.which("pwsh") or shutil.which("powershell.exe") or (
    Path(__file__).resolve().parents[2] / ".local-tools/pwsh/pwsh"
)


@unittest.skipUnless(Path(PWSH).is_file(), "PowerShell not installed")
class SnapshotTests(unittest.TestCase):
    def simulate(self, override=""):
        # Define all Windows cmdlets in this process so no network state is queried.
        doubles = """
function Get-NetFirewallProfile($PolicyStore) {
    if ($PolicyStore -ne 'ActiveStore') { throw 'wrong store' }
    foreach ($v in @('True','False','False')) { [pscustomobject]@{ Enabled=$v } }
}
function Get-NetTCPConnection {
    foreach ($a in @('127.0.0.1','::1','0.0.0.0','::')) {
        [pscustomobject]@{ LocalPort=50008; State='Listen'; LocalAddress=$a }
    }
    [pscustomobject]@{ LocalPort=123; State='Listen'; LocalAddress='0.0.0.0' }
    [pscustomobject]@{ LocalPort=50007; State='Established'; LocalAddress='0.0.0.0' }
}
function Get-NetUDPEndpoint {
    [pscustomobject]@{ LocalPort=50005; LocalAddress='::' }
    [pscustomobject]@{ LocalPort=60000; LocalAddress='127.0.0.1' }
}
"""
        return subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-Command",
                               doubles + override + "\n" + r.SNAPSHOT], capture_output=True, timeout=20)

    def test_only_counts_of_relevant_bindings(self):
        result = self.simulate()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), dict(FACTS, tcp=4, udp=1, outside_loopback=3))

    def test_empty_snapshot(self):
        result = self.simulate("function Get-NetTCPConnection {}; function Get-NetUDPEndpoint {}")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), FACTS)

    def test_denied_is_not_an_empty_snapshot(self):
        result = self.simulate("function Get-NetFirewallProfile { throw 'denied' }")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(result.stdout)
