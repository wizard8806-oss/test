"""Real signed mailboxes in temporary repos, a fake office clock, chat and USB evidence."""
import contextlib
import io
import json
import os
import subprocess
import sys
import time
import unittest
from unittest.mock import Mock, patch
import zipfile

import relay as r
import session as s
import stand as st
import wrx
from test_relay import ExchangeFixture, SOURCE, SPEC
from test_session import CHAT, OTHER, turn
from test_wrx import spec as fake_wrx_spec


class Bench(ExchangeFixture):
    def setUp(self):
        super().setUp()
        self.pair()
        self.desktop = self.root / "kit"
        self.desktop.mkdir()
        self.worker = r.Relay(self.office.home / "desk", True, None, self.url,
                              self.cert, paired_home=self.office.home)
        self.clock = int(time.time())
        self.office_time = self.clock + 11028
        self.tag = st.office_tag(CHAT)
        self.env = patch.dict(os.environ, CODEX_THREAD_ID=OTHER)
        self.env.start()
        self.pin = {"cloud": st.cloud_tag(), "office": self.tag}
        for path in (self.cloud.home, self.desktop):
            (path / st.PAIR).write_bytes(r.raw(self.pin))
        self.chat = Mock()
        self.chat.poll.return_value = None
        self.busy = False
        self.history = [{"status": "completed"}]
        self.queue = patch.object(s, "queue_message").start()
        self.threads = patch.object(s, "threads", return_value={CHAT: "selected"}).start()
        self.rpc = patch.object(s, "rpc", side_effect=self.read).start()

    def read(self, project, method, params):
        self.assertEqual(project, self.root)
        self.assertEqual(params["threadId"], CHAT)
        if method == "thread/queue/list":
            return ["already queued"] if self.busy else []
        self.assertEqual(method, "thread/turns/list")
        return self.history[:params["limit"]]

    def step(self, tid=CHAT):
        with patch.object(st, "ROOT", self.desktop), patch("time.time", return_value=self.office_time):
            self.worker.poll()
            s.deliver(self.worker, self.root, tid, self.chat)
        self.cloud.box.sync()

    def prepare(self, action="identify"):
        with patch("time.time", return_value=self.clock):
            return st.prepare(self.cloud, SOURCE, action)

    def challenge(self, num):
        with patch("time.time", return_value=self.clock):
            return st.challenge(self.cloud, num)[1]

    def approve(self, num, line):
        with patch("time.time", return_value=self.clock):
            st.approve(self.cloud, num, line)

    def permit(self, action="identify"):
        num = self.prepare(action)
        self.step()
        self.approve(num, self.challenge(num))
        return num

    def reply(self, num, text):
        job = self.worker.get("stand-" + num, "job")
        message, marker = st.instruction(job)
        self.assertEqual(self.queue.call_args.args, (self.root, CHAT, message))
        self.history.insert(0, turn(message, marker + "\n" + text + "\n[/desk]"))
        self.step()

    def test_kit_from_real_probes_keys_excluded_and_isolated_python(self):
        path = self.root / "stand.zip"
        with self.assertRaises(r.Error):
            st.kit(self.cloud, path)
        for jid, spec in r.PROBES.items():
            self.cloud.submit(jid, SOURCE, spec)
            self.worker.poll()
            self.worker.report(self.worker.get(jid, "job"), session_tag=self.tag,
                               delivery="inline_work", note="ok", error=None)
        self.cloud.poll()
        (self.cloud.home / st.PAIR).unlink()
        st.kit(self.cloud, path)
        with zipfile.ZipFile(path) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(set(archive.namelist()), set(st.KIT) | {st.PAIR})
            self.assertEqual(archive.read("cloud.crt"), self.cert.read_bytes())
            self.assertEqual(json.loads(archive.read(st.PAIR)), dict(self.pin, scope=st.WRX))
            self.assertTrue(archive.read("Session.txt").startswith(b"\xef\xbb\xbf"))
            for name in ("Oshsky.cmd", "Oshsky-Auto.cmd", "Session.txt"):
                self.assertNotIn(b"\n", archive.read(name).replace(b"\r\n", b""))
            for name in archive.namelist():
                for secret in (CHAT.encode(), OTHER.encode(), b"PRIVATE KEY", self.ticket.read_bytes()):
                    self.assertNotIn(secret, archive.read(name))
            archive.extractall(self.desktop)
        for name in ("session.py", "stand.py", "relay.py"):
            subprocess.run([sys.executable, "-IB", str(self.desktop / name), "--help"],
                           check=True, capture_output=True, cwd=self.root)
        with patch.dict(os.environ, CODEX_THREAD_ID=CHAT), self.assertRaises(r.Error):
            st.kit(self.cloud, self.root / "other.zip")

    def wrx_kit(self):
        (self.desktop / st.PAIR).write_bytes(r.raw(dict(self.pin, scope=st.WRX)))

    def test_wrx_distinct_consent_once_exact_local_evidence_no_diagnosis(self):
        self.wrx_kit()
        num = self.prepare(st.WRX)
        self.step()
        self.queue.assert_not_called()
        self.assertEqual(self.cloud.get("stand-prep-" + num, "report")["note"], st.WRX_READY)
        line = self.challenge(num)
        self.assertIn("WRX IMEI по USB до 30 с", line)
        with self.assertRaises(r.Error):
            self.approve(num, "Разрешаю Стенд чтение USB " + line.split()[-1])
        self.approve(num, line)
        self.step()
        self.step()
        self.queue.assert_called_once()
        msg = self.queue.call_args.args[-1]
        self.assertNotIn(st.COMMON, msg)
        for term in ("один раз", "автоповторы WRX", "до 30 секунд", "«Ошскому»", "IMEI", "USB", "UTC"):
            self.assertIn(term, msg)
        with patch.object(st, "ROOT", self.desktop), patch("time.time", return_value=self.office_time):
            job = wrx.context(self.worker, CHAT)
            with self.assertRaises(r.Error):
                wrx.context(self.worker, OTHER)
            wrx.claim(self.worker.home, job)
            wrx.save_result(self.worker.home, job, st.WRX_MATCH)
        self.reply(num, st.WRX_MATCH)
        report = self.cloud.get("stand-" + num, "report")
        self.assertEqual((report["note"], report["error"]), (st.WRX_MATCH, None))
        with self.assertRaises(r.Error):
            self.prepare("diagnose")

    def test_wrx_only_kit_cannot_deliver_legacy_or_diagnostic(self):
        self.wrx_kit()
        num = self.prepare("identify")
        with self.assertRaises(r.Error):
            self.step()
        self.assertNotIn("stand-prep-" + num + ".ack", self.worker.box.files)
        self.queue.assert_not_called()

    def test_legacy_kit_cannot_confirm_wrx(self):
        num = self.prepare(st.WRX)
        with self.assertRaises(r.Error):
            self.step()
        self.assertNotIn("stand-prep-" + num + ".ack", self.worker.box.files)

    def test_wrx_late_grant_lacks_full_time_for_session(self):
        self.wrx_kit()
        num = self.permit(st.WRX)
        self.office_time += st.TTL - st.WRX_SECONDS
        self.step()
        self.queue.assert_not_called()
        self.assertEqual(self.cloud.get("stand-" + num, "report")["error"], "not_delivered")

    def test_wrx_reject_changed_window_module_and_extra_commands(self):
        self.wrx_kit()
        num = self.prepare(st.WRX)
        self.step()
        event = st.grant(self.cloud, self.cloud.get("stand-prep-" + num, "job"))
        read = self.worker.get
        for k, v in (("session_seconds", "300"), ("runner", "0" * 64),
                     ("target", "wrong"), ("command", "extra")):
            bad = dict(event, checks=dict(event["checks"], **{k: v}))
            with patch.object(self.worker, "get", side_effect=lambda jid, kind:
                              bad if jid == event["id"] else read(jid, kind)), self.assertRaises(r.Error):
                st.verified_run(self.worker, self.pin, num)
        self.queue.assert_not_called()

    def test_wrx_never_accepts_chat_success_or_raw_values_on_their_own(self):
        self.wrx_kit()
        for text in (st.WRX_MATCH + " extra", "IMEI 1234 5678 9012 345", st.MATCH, "ВОЗВРАТ ПОДТВЕРЖДЁН"):
            self.assertIsNone(st.result({"checks": {"action": st.WRX}}, text, None)[0])
        num = self.permit(st.WRX)
        self.step()
        self.reply(num, st.WRX_MATCH)
        report = self.cloud.get("stand-" + num, "report")
        self.assertIsNone(report["note"])
        self.assertEqual(report["error"], "report_withheld")

    def test_wrx_interrupted_runner_no_automatic_replay(self):
        self.wrx_kit()
        num = self.permit(st.WRX)
        self.step()
        wrx.claim(self.worker.home, self.worker.get("stand-" + num, "job"))
        self.reply(num, "unknown")
        self.step()
        report = self.cloud.get("stand-" + num, "report")
        self.assertEqual(report["error"], "verify_wrx_closed")
        self.assertEqual(report["note"], st.WRX_UNCERTAIN)
        self.queue.assert_called_once()

    def test_wrx_offline_helper_then_delayed_report_survives_receiver_restart(self):
        self.wrx_kit()
        num = self.permit(st.WRX)
        self.step()
        jid = "stand-" + num
        home = self.worker.home

        # A separate helper has only the receiver's signed local cache, no network.
        helper = r.Relay(home, True, None, self.url, self.cert, paired_home=self.office.home)
        helper.box.files = json.loads((home / "seen.json").read_bytes())
        spec = fake_wrx_spec()
        app = Mock()
        app.same_usb.return_value = app.empty.return_value = True
        app.sample.side_effect = [(5, ""), None, (5, spec["export_imei"])]
        factory = Mock(return_value=contextlib.nullcontext(app))

        def run_once():
            return wrx.execute(helper, CHAT, io.BytesIO(r.raw(spec)), factory)

        with patch.object(st, "ROOT", self.desktop), patch("time.time", return_value=self.office_time), \
                patch.object(helper.box, "sync", side_effect=AssertionError("must work offline")), \
                patch.object(wrx, "prepare_copy", return_value="COM5"):
            self.assertEqual(run_once(), st.WRX_MATCH)
            with self.assertRaises(FileExistsError):
                run_once()
        app.start.assert_called_once()
        app.stop.assert_called_once()
        app.empty.assert_called_once()
        self.assertNotIn(spec["export_imei"].encode(), (home / (jid + ".wrx.result")).read_bytes())

        # First publication fails. Only the signed result may be resent, even after expiry.
        with patch.object(self.worker.box, "append", side_effect=r.Error("offline")), self.assertRaises(r.Error):
            self.reply(num, st.WRX_MATCH)
        pending = home / (jid + ".report.pending")
        signed = pending.read_bytes()
        self.assertNotIn(jid + ".report", self.cloud.box.files)
        self.office_time += st.TTL + 1
        self.worker = r.Relay(home, True, None, self.url, self.cert, paired_home=self.office.home)
        self.step()
        self.step()
        self.assertEqual(self.cloud.box.read(jid + ".report"), signed)
        report = self.cloud.get(jid, "report")
        self.assertEqual((report["note"], report["error"]), (st.WRX_MATCH, None))
        self.assertFalse(pending.exists())
        self.assertFalse((home / "inflight.json").exists())
        self.queue.assert_called_once()

    def test_both_authorizations_skew_deadline_and_late_report(self):
        with self.assertRaises(r.Error):
            self.prepare("diagnose")
        num = self.prepare()
        with self.assertRaises(r.Error):
            self.challenge(num)
        self.office.poll()
        self.assertNotIn("stand-prep-" + num + ".ack", self.office.box.files)
        self.step()
        self.step()
        self.queue.assert_not_called()
        line = self.challenge(num)
        self.assertRegex(line, r"^Разрешаю Стенд чтение USB 0001-\d{4}$")
        for wrong in ("да", "разрешаю", line + "\nда", line.replace("чтение", "диагностику")):
            with self.assertRaises(r.Error):
                self.approve(num, wrong)
        self.approve(num, line)
        with self.assertRaises(r.Error):
            self.approve(num, line)
        with self.assertRaises(r.Error):
            self.prepare("diagnose")
        self.step()
        self.step()
        self.queue.assert_called_once()
        first = self.queue.call_args.args[2]
        self.assertIn("Только чтение", first)
        self.assertNotIn("временно включить", first)
        self.assertNotIn(self.tag, first)
        self.reply(num, st.MATCH)
        self.clock += 60
        self.office_time += 60
        diag = self.prepare("diagnose")
        self.step()
        self.assertEqual(self.queue.call_count, 1)
        with self.assertRaises(r.Error):
            self.approve(diag, line)
        self.approve(diag, self.challenge(diag))
        self.step()
        self.assertEqual(self.queue.call_count, 2)
        second = self.queue.call_args.args[2]
        for word in ("не более 60 секунд", "Не меняй 125", "исходный уровень 79",
                     "сверь адресата", "RS-485", "MAIN", "«Ошскому»", "UTC"):
            self.assertIn(word, second)
        self.office_time += st.TTL + 1
        self.reply(diag, "ВОЗВРАТ ПОДТВЕРЖДЁН\nВидны оба направления")
        self.step()
        self.cloud.poll()
        chain = self.cloud.inspect("stand-" + diag)
        self.assertEqual(chain["report"]["note"], "ВОЗВРАТ ПОДТВЕРЖДЁН\nВидны оба направления")
        self.assertEqual(chain["report"]["session_tag"], self.tag)
        self.assertEqual(chain["verification"]["issues"], ["manual_review"])
        self.assertEqual(self.queue.call_count, 2)
        with self.assertRaises(r.Error):
            self.prepare("diagnose")

    def test_only_pinned_cloud_bound_office_and_one_window(self):
        with patch.dict(os.environ, CODEX_THREAD_ID=CHAT), self.assertRaises(r.Error):
            self.prepare()
        with patch.dict(os.environ, CODEX_THREAD_ID=""), self.assertRaises(r.Error):
            self.prepare()
        num = self.prepare()
        self.worker.poll()
        with patch.object(st, "ROOT", self.desktop):
            s.deliver(self.worker, self.root, CHAT)
        self.assertNotIn("stand-prep-" + num + ".ack", self.worker.box.files)
        with self.assertRaises(r.Error):
            self.step(OTHER)
        file = self.desktop / st.PAIR
        file.unlink()
        self.step()
        file.write_bytes(r.raw(dict(self.pin, cloud="1" * 64)))
        with self.assertRaises(r.Error):
            self.step()
        self.assertNotIn("stand-prep-" + num + ".ack", self.worker.box.files)
        file.write_bytes(r.raw(self.pin))
        self.step()
        line = self.challenge(num)
        with patch.dict(os.environ, CODEX_THREAD_ID=CHAT), self.assertRaises(r.Error):
            self.approve(num, line)
        self.queue.assert_not_called()

    def test_unknown_targets_text_and_modes_never_become_equipment_jobs(self):
        for jid in ("stand-0001", "stand-prep-0001", "stand-other"):
            with self.assertRaises(r.Error):
                self.cloud.submit(jid, SOURCE, dict(SPEC, mode="manual"))
        with self.assertRaises(r.Error):
            self.prepare("start")
        event = st.plan(self.cloud, self.pin, "0001", SOURCE, self.clock, "identify")
        with self.assertRaises(r.Error):
            r.validate_job(dict(event, mode="snapshot"))
        event["checks"].update(target="oshsky", text="PRIVATE_COMMAND")
        st.send_job(self.cloud, event)
        with self.assertRaises(r.Error):
            self.step()
        self.queue.assert_not_called()
        self.cloud.submit("desk-0010", SOURCE, dict(SPEC, mode="manual", task="Разрешаю Стенд",
                                                   checks=event["checks"]))
        self.step()
        self.assertIn("не отправляй команды оборудованию", self.queue.call_args.args[2])

    def test_changed_grant_signed_by_cloud_fails_closed(self):
        num = self.prepare()
        self.step()
        job = self.cloud.get("stand-prep-" + num, "job")
        event = st.grant(self.cloud, job)
        event["checks"].update(action="diagnose", ready="0" * 64)
        event["task"] = "PRIVATE_COMMAND"
        st.send_job(self.cloud, event)
        with self.assertRaises(r.Error):
            self.step()
        self.assertNotIn("stand-" + num + ".ack", self.worker.box.files)
        self.queue.assert_not_called()

    def test_expired_or_superseded_plan(self):
        num = self.prepare()
        self.step()
        line = self.challenge(num)
        self.clock += st.TTL
        with self.assertRaises(r.Error):
            self.approve(num, line)
        self.clock -= st.TTL
        self.prepare()
        with self.assertRaises(r.Error):
            self.approve(num, line)
        self.queue.assert_not_called()

    def test_busy_then_expired_grant_returns_refusal(self):
        num = self.permit()
        self.busy = True
        self.step()
        self.busy = False
        self.history = [{"status": "interrupted", "completedAt": None}]
        self.step()
        self.assertNotIn("stand-" + num + ".ack", self.worker.box.files)
        self.office_time += st.TTL
        self.step()
        self.queue.assert_not_called()
        self.assertEqual(self.cloud.get("stand-" + num, "report")["error"], "not_delivered")
        self.assertEqual(self.prepare(), "0002")

    def test_unconfirmed_usb_or_manual_reply_cannot_enable_diagnostics(self):
        num = self.permit()
        self.step()
        with self.assertRaises(r.Error):
            self.worker.respond("stand-" + num, st.MATCH)
        self.reply(num, st.MATCH + " PRIVATE_USB_SERIAL")
        report = self.cloud.get("stand-" + num, "report")
        self.assertEqual(report["error"], "report_withheld")
        self.assertNotIn("PRIVATE_USB_SERIAL", str(report))
        with self.assertRaises(r.Error):
            self.prepare("diagnose")

    def test_identity_expires_before_diagnostic_queue(self):
        num = self.permit()
        self.step()
        self.reply(num, st.MATCH)
        self.clock += st.IDENTITY_TTL
        with self.assertRaises(r.Error):
            self.prepare("diagnose")
        self.clock -= 10
        self.office_time += st.IDENTITY_TTL - 10
        diag = self.permit("diagnose")
        self.office_time += 10
        self.step()
        self.assertEqual(self.cloud.get("stand-" + diag, "report")["error"], "not_delivered")
        self.queue.assert_called_once()

    def test_confirmation_time_is_also_capped_by_identity(self):
        num = self.permit()
        self.step()
        self.reply(num, st.MATCH)
        self.clock += st.IDENTITY_TTL - 30
        self.office_time += st.IDENTITY_TTL - 30
        diag = self.prepare("diagnose")
        self.step()
        line = self.challenge(diag)
        self.clock += 30
        with self.assertRaises(r.Error):
            self.approve(diag, line)
        self.queue.assert_called_once()

    def test_ambiguous_dispatch_and_restart_cannot_repeat(self):
        num = self.permit()
        self.queue.side_effect = r.Error("unknown")
        with self.assertRaises(r.Error):
            self.step()
        marker = self.worker.home / "inflight.json"
        self.assertEqual(json.loads(marker.read_bytes())["status"], "uncertain")
        self.step()
        marker.unlink()  # Even losing the local marker cannot authorize a retry.
        self.step()
        self.queue.assert_called_once()
        self.assertIn("stand-" + num + ".ack", self.worker.box.files)
        self.assertNotIn("stand-" + num + ".report", self.worker.box.files)

    def test_queue_unavailable_after_ack_sends_refusal(self):
        num = self.permit()
        with patch.object(s, "idle", side_effect=[True, r.Error("timed out")]), self.assertRaises(r.Error):
            self.step()
        self.step()
        self.queue.assert_not_called()
        self.assertEqual(self.cloud.get("stand-" + num, "report")["error"], "not_delivered")

    def test_lost_network_during_diagnostic_report_does_not_repeat_usb_action(self):
        num = self.permit()
        self.step()
        self.reply(num, st.MATCH)
        diag = self.permit("diagnose")
        self.step()
        with patch.object(self.worker.box, "append", side_effect=r.Error("offline")), self.assertRaises(r.Error):
            self.reply(diag, "ВОЗВРАТ НЕ ПОДТВЕРЖДЁН\nНет ответа")
        self.assertTrue((self.worker.home / ("stand-" + diag + ".report.pending")).is_file())
        self.step()
        self.assertEqual(self.cloud.get("stand-" + diag, "report")["error"], "verify_restoration")
        self.assertEqual(self.queue.call_count, 2)
        self.assertFalse((self.worker.home / "inflight.json").exists())

    def test_interrupted_or_incomplete_diagnostics_never_imply_restoration(self):
        job = {"id": "stand-0002", "checks": {"action": "diagnose"}}
        for note, error in ((None, "turn_interrupted"), ("Готово", None), (None, "report_withheld"),
                            ("БЕЗ ИЗМЕНЕНИЙ\nВОЗВРАТ НЕ ПОДТВЕРЖДЁН", None)):
            self.assertEqual(st.result(job, note, error), ("ВОЗВРАТ НЕ ПОДТВЕРЖДЁН", "verify_restoration"))
        for status in st.DIAG_RESULTS[:2]:
            self.assertEqual(st.result(job, status, None), (status, None))

    def test_grant_requires_exact_profile_receipt_and_scope(self):
        num = self.prepare()
        self.step()
        prep = self.cloud.get("stand-prep-" + num, "job")
        grant = st.grant(self.cloud, prep)
        read = self.worker.get
        for key, val in (("cloud", "0" * 64), ("consent", "0" * 64), ("ready", "0" * 64),
                         ("target", "other"), ("action", "diagnose"), ("extra", "text")):
            altered = dict(grant, checks=dict(grant["checks"], **{key: val}))
            with patch.object(self.worker, "get", side_effect=lambda jid, kind:
                              altered if jid == grant["id"] else read(jid, kind)), self.assertRaises(r.Error):
                st.verified_run(self.worker, self.pin, num)
        self.queue.assert_not_called()


if __name__ == "__main__":
    unittest.main()
