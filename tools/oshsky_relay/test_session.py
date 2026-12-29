"""Signed Git jobs and a controlled CLI. No access to real chats or the station."""
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import relay as r
import session as s
from test_relay import ExchangeFixture, SOURCE, SPEC

CHAT = "01a11111-2222-7333-8444-555555555555"
OTHER = CHAT.replace("01a", "02b")


def turn(message, text, status="completed"):
    return {"status": status, "items": [
        {"type": "userMessage", "content": [{"type": "text", "text": message}]},
        {"type": "agentMessage", "text": "PRIVATE_PROGRESS", "phase": "commentary"},
        {"type": "agentMessage", "text": text, "phase": "final_answer"}]}


class Binding(unittest.TestCase):
    def test_memory_uses_windows_layout_and_handles_missing_smbios(self):
        import ctypes

        def read(status):
            row = status._obj
            self.assertEqual(row.length, 64)
            row.total = 16310 << 20
            row.available = 8560 << 20
            return 1

        def physical(size):
            ctypes.cast(size, ctypes.POINTER(ctypes.c_uint64))[0] = 16384 << 10
            return 1

        kernel = Mock()
        kernel.GlobalMemoryStatusEx.side_effect = read
        kernel.GetPhysicallyInstalledSystemMemory.side_effect = physical
        self.assertEqual(s.memory_summary(kernel),
                         "ОЗУ · установлено 16384 МиБ · видно Windows 16310 МиБ · доступно 8560 МиБ")
        kernel.GetPhysicallyInstalledSystemMemory.side_effect = lambda _: 0
        self.assertNotIn("установлено", s.memory_summary(kernel))
        kernel.GlobalMemoryStatusEx.side_effect = lambda _: 0
        self.assertIn("не вернула", s.memory_summary(kernel))

    def test_diagnostic_hides_raw_data_and_does_not_pick_another_thread(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "binding.json").write_text(json.dumps(dict(id=CHAT, project=str(root))))
            row = {"id": CHAT, "source": "cli", "cwd": str(root)}
            with patch.object(s, "rpc", return_value=[{"id": OTHER}, row]):
                self.assertEqual(s.pick(root, root), CHAT)
            with patch.object(s, "rpc", side_effect=PermissionError(13, CHAT, tmp)):
                try:
                    s.pick(root, root)
                except PermissionError as exc:
                    note = s.startup_error(exc)
                else:
                    self.fail("permission failure swallowed")
            self.assertIn("список чатов", note)
            self.assertIn("код 13", note)
            self.assertNotIn(CHAT, note)
            self.assertNotIn(tmp, note)

    def test_signed_task_hint_keeps_original_text_and_limits(self):
        original = dict(SPEC, mode="manual")
        hinted = r.desk_report_hint("desk-0042", original)
        self.assertTrue(hinted["task"].startswith(SPEC["task"] + "\n"))
        self.assertIn(r.DESK_ACCESS_NOTE, hinted["task"])
        self.assertIn("ревизия", hinted["task"])
        previous = dict(hinted, task=hinted["task"].replace(r.DESK_ACCESS_NOTE, ""))
        self.assertEqual(r.desk_report_hint("desk-0042", previous), hinted)
        self.assertEqual(hinted["checks"], original["checks"])
        self.assertIs(r.desk_report_hint("desk-0042", hinted), hinted)
        self.assertEqual(original["task"], SPEC["task"])
        for jid, spec in [*s.PROBES.items(), ("office-099", original), ("desk-0042", SPEC),
                          ("desk-0042", dict(original, task="я" * 16000)),
                          ("desk-0042", dict(original, task=" "))]:
            self.assertIs(r.desk_report_hint(jid, spec), spec)

    def test_long_manual_task_keeps_access_guidance_without_truncating_input(self):
        task = "a" * (32000 - len(r.DESK_ACCESS_NOTE.encode()))
        hinted = r.desk_report_hint("desk-0042", dict(SPEC, mode="manual", task=task))
        self.assertEqual(hinted["task"], task + r.DESK_ACCESS_NOTE)
        self.assertIs(r.desk_report_hint("desk-0042", hinted), hinted)

    def test_version_text_is_allowed_but_address_filter_is_unchanged(self):
        marker = "[desk-0042/abcdef123456]"
        def answer(note):
            return s.extract([turn("job", marker + "\n" + note + "\n[/desk]")], "job", marker)
        summary = "Основная 5, дополнительная 0, сборка 0, ревизия 49"
        self.assertEqual(answer(summary), (summary, None))
        for note in ("Версия 5.0.0.49", summary + " 192.0.2.4", summary + " https://example.org"):
            self.assertEqual(answer(note), (None, "report_withheld"))

    def test_filter_and_sticky_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cli = {"cwd": str(root), "source": "cli", "id": CHAT, "name": "first"}
            tui = dict(cli, source="vscode", originator="codex-tui", id=OTHER, name="second")
            with patch.object(s, "rpc", return_value=[cli, tui]) as rpc:
                with patch("builtins.input", return_value="2"):
                    self.assertEqual(s.pick(root, root), OTHER)
                rpc.return_value = [tui, cli]
                self.assertEqual(s.pick(root, root), OTHER)
                for invalid in (dict(tui, cwd=str(root.parent)), dict(tui, source="exec"),
                                dict(tui, parentThreadId=CHAT), dict(tui, archived=True),
                                dict(tui, originator="editor"), dict(tui, id="--last"),
                                dict(tui, ephemeral=True)):
                    rpc.return_value = [cli, invalid]
                    with self.assertRaises(r.Error):
                        s.pick(root, root)
                with self.assertRaises(r.Error):
                    s.pick(root, root.parent)

    def test_bad_index_never_binds(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(s, "threads", return_value={CHAT: "title"}):
                for answer in ("", "0", "2", "--last"):
                    with patch("builtins.input", return_value=answer), self.assertRaises(r.Error):
                        s.pick(root, root)
            self.assertFalse((root / "binding.json").exists())

    def test_stdio_waits_for_result_and_ignores_notifications(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "cli.py"
            script.write_text("""
import json,sys
assert [json.loads(sys.stdin.readline())["method"] for i in range(3)] == [
    "initialize", "initialized", "thread/list"]
print('{"id":1,"result":{}}')
print('{"method":"unrelated"}')
print('{"id":2,"result":{"data":[{"name":"ok"}]}}', flush=True)
assert not sys.stdin.readline()
""")
            with patch.object(r, "cli", return_value=[sys.executable, str(script)]):
                self.assertEqual(s.rpc(Path(tmp), "thread/list", {}), [{"name": "ok"}])
                for method in ("turn/start", "thread/queue/add", "thread/queue/start"):
                    with self.assertRaises(r.Error):
                        s.rpc(Path(tmp), method, {})

    def test_queue_only_text_over_stdin(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "cli.py"
            script.write_text("""
import json,sys
assert sys.argv[1:]==["app-server","--stdio"]
init,ready,msg = [json.loads(sys.stdin.readline()) for _ in range(3)]
assert init["params"]["capabilities"] == {"experimentalApi":True}
assert ready=={"method":"initialized"}
assert msg["method"]=="thread/queue/add"
params=msg["params"]
assert set(params)=={"threadId","input","clientUserMessageId"}
assert params["threadId"]==%r
assert params["input"]==[{"type":"text","text":%r,"text_elements":[]}]
print(json.dumps({"id":2,"result":{"queuedSubmission":dict(params,id="ok")}}),flush=True)
assert not sys.stdin.readline()
""" % (CHAT, "PRIVATE_COMMAND & $(other.exe)\nпривет"), encoding="utf-8")
            with patch.object(r, "cli", return_value=[sys.executable, str(script)]):
                s.queue_message(Path(tmp), CHAT, "PRIVATE_COMMAND & $(other.exe)\nпривет")

    def test_queue_rejects_wrong_echo_and_non_queue_actions(self):
        def wrong(project, method, params):
            return {"queuedSubmission": dict(params, id="ok", input=[])}
        with patch.object(s, "_request", side_effect=wrong) as request:
            with self.assertRaises(r.Error):
                s.queue_message(Path("."), "--last", "unbound")
            request.assert_not_called()
            with self.assertRaises(r.Error):
                s.queue_message(Path("."), CHAT, "message")
        with self.assertRaises(r.Error):
            s._request(Path("."), "turn/start", {})

    def test_only_the_delimited_final_answer(self):
        marker = "[desk-0001/abcdef123456]"
        message = "fixed " + marker
        text = marker + "\nГотово\n[/desk]"
        record = turn(message, text)
        mixed = turn(message, text)
        mixed["items"].append(record["items"][0])
        for other in (mixed, turn("private", text), turn(message, text, "inProgress")):
            self.assertIsNone(s.extract([other], message, marker))
        self.assertEqual(s.extract([record], message, marker), ("Готово", None))
        for invalid in ("private", text+"\nother", text.replace("Готово", "password=abc"),
                        text.replace("Готово", "http://example.com"), text.replace("Готово", "0"*16)):
            note, err = s.extract([turn(message, invalid)], message, marker)
            self.assertTrue(err)
            self.assertIsNone(note)
        for status in ("failed", "interrupted"):
            stopped = dict(turn(message, text, status), completedAt=12345)
            self.assertEqual(s.extract([stopped], message, marker), (None, "turn_interrupted"))
        self.assertIsNone(s.extract([turn(message, text, "interrupted")], message, marker))

    def test_terminal_marker_after_last_sentence(self):
        marker = "[desk-0042/abcdef123456]"
        message = "job " + marker
        for newline in ("\n", "\r\n"):
            for lines in (["Проверка завершена."], ["Готово.", "", "Порт закрыт."]):
                text = newline.join([marker, "", *lines])
                expected = ("\n".join(lines), None)
                for suffix in (newline + "[/desk]", " [/desk]"):
                    answer = turn(message, text + suffix + newline)
                    self.assertEqual(s.extract([answer], message, marker), expected)

    def test_joined_suffix_never_uses_partial_or_unmatched_text(self):
        marker = "[desk-0042/abcdef123456]"
        message = "job " + marker
        valid = marker + "\nГотово. [/desk]"
        for text in (valid + " снаружи", valid + "\nснаружи", "снаружи\n" + valid,
                     valid.replace("0042", "0041"), valid.replace("\n", " "),
                     valid.replace(" [/desk]", "[/desk]"), valid + " [/desk]",
                     marker + "\n [/desk]", marker + "\n" + valid,
                     valid.replace("Готово.", "https://example.com"),
                     valid.replace("Готово.", "password=sample")):
            value, error = s.extract([turn(message, text)], message, marker)
            self.assertIsNone(value)
            self.assertIsNotNone(error)
        self.assertIsNone(s.extract([turn("other", valid)], message, marker))
        self.assertIsNone(s.extract([turn(message, valid, "inProgress")], message, marker))


class OneWindow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name).resolve() / "Рабочая папка"
        self.project.mkdir()
        self.home = self.project.parent / "office"
        self.desk = self.home / "desk"
        self.desk.mkdir(parents=True)
        self.binding = self.desk / "binding.json"
        self.binding.write_bytes(r.raw({"project": str(self.project), "id": CHAT}))
        self.addCleanup(patch.stopall)
        patch.object(r, "cli", return_value=["test-codex"]).start()
        self.threads = patch.object(s, "threads", return_value={CHAT: "selected", OTHER: "other"}).start()
        self.listener = patch.object(r, "Relay").start().return_value
        self.listener.home = self.desk
        self.popen = patch.object(s.subprocess, "Popen").start()
        self.chat = self.popen.return_value.__enter__.return_value
        self.chat.poll.return_value = None
        self.chat.wait.side_effect = [subprocess.TimeoutExpired("test-codex", 3), 0]
        self.deliver = patch.object(s, "deliver").start()

    def launch(self):
        s.launch("work", self.home, self.project)

    def test_existing_chat_in_same_terminal_and_silent_relay(self):
        self.deliver.side_effect = lambda *args: print("receiver notice")
        with patch("sys.stdout", new_callable=io.StringIO) as console:
            self.launch()
        self.popen.assert_called_once_with(
            ["test-codex", "resume", "-C", str(self.project), CHAT], cwd=self.project)
        self.assertNotIn("receiver notice", console.getvalue())
        self.assertIn("receiver notice", (self.desk / "status.txt").read_text(encoding="utf-8-sig"))
        self.listener.poll.assert_called_once()
        self.assertEqual(self.deliver.call_args.args[:3], (self.listener, self.project, CHAT))
        with r.single_instance(self.desk):
            pass

    def test_no_second_listener_and_no_implicit_rebinding(self):
        with r.single_instance(self.desk), self.assertRaises(r.Error):
            self.launch()
        self.threads.return_value = {OTHER: "other"}
        with self.assertRaises(r.Error):
            self.launch()
        self.binding.unlink()
        with patch("builtins.input", side_effect=AssertionError), self.assertRaises(r.Error):
            self.launch()
        self.popen.assert_not_called()
        self.listener.poll.assert_not_called()

    def test_automatic_review_resumes_only_selected_chat(self):
        s.launch("auto-review", self.home, self.project)
        self.popen.assert_called_once_with(
            ["test-codex", "resume", "-C", str(self.project),
             "--approve-for-me", CHAT], cwd=self.project)
        self.assertEqual(self.deliver.call_args.args[:3], (self.listener, self.project, CHAT))
        self.assertIn("Approve for me", (self.desk / "status.txt").read_text(encoding="utf-8-sig"))

    def test_automatic_review_fails_closed_without_binding_or_with_unsupported_flags(self):
        with r.single_instance(self.desk), self.assertRaises(r.Error):
            s.launch("auto-review", self.home, self.project)
        self.chat.wait.side_effect = [2]
        with self.assertRaises(r.Error):
            s.launch("auto-review", self.home, self.project)
        self.binding.unlink()
        with patch("builtins.input", side_effect=AssertionError), self.assertRaises(r.Error):
            s.launch("auto-review", self.home, self.project)
        self.popen.assert_called_once()
        self.listener.poll.assert_not_called()
        self.deliver.assert_not_called()

    def test_chat_exit_during_fetch_does_not_dispatch(self):
        def end_chat():
            self.chat.poll.return_value = 0
        self.listener.poll.side_effect = end_chat
        self.launch()
        self.deliver.assert_not_called()

    def test_resume_error_does_not_call_github(self):
        self.chat.wait.side_effect = [1]
        with self.assertRaises(r.Error):
            self.launch()
        self.listener.poll.assert_not_called()
        self.deliver.assert_not_called()

    def test_connection_failure_does_not_restart_chat(self):
        self.chat.wait.side_effect = [subprocess.TimeoutExpired("test-codex", 3)] * 2 + [0]
        self.listener.poll.side_effect = [r.Error("offline"), None]
        self.launch()
        self.popen.assert_called_once()
        self.assertEqual(self.listener.poll.call_count, 2)
        self.deliver.assert_called_once()


class Delivery(ExchangeFixture):
    def setUp(self):
        super().setUp()
        self.pair()
        self.desk = self.listener()
        self.runs = []
        self.turns = []

        def queue(project, tid, message):
            self.assertEqual(project, self.root)
            self.assertEqual(tid, CHAT)
            self.runs.append(message)

        patch.object(r, "cli", return_value=["test-codex"]).start()
        patch.object(s, "queue_message", side_effect=queue).start()
        self.threads = patch.object(s, "threads", return_value={CHAT: "current"}).start()
        patch.object(s, "rpc", return_value=self.turns).start()

    def listener(self):
        return r.Relay(self.office.home/"desk", True, None, self.url, self.cert,
                       paired_home=self.office.home)

    def step(self):
        self.desk.poll()
        s.deliver(self.desk, self.root, CHAT)

    def reply(self, jid):
        msg, marker = s.instruction(self.desk.get(jid, "job"))
        self.assertEqual(self.runs[-1], msg)
        self.turns.insert(0, turn(msg, marker+"\nОтвет принят\n[/desk]"))

    def test_pair_already_received_then_serial_delivery_and_restart(self):
        for jid, spec in s.PROBES.items():
            self.cloud.submit(jid, SOURCE, spec)
        self.office.poll(only={"desk-0001"})
        self.step()
        self.desk = self.listener()
        self.step()
        self.assertEqual(len(self.runs), 1)
        self.assertIsNone(self.desk.probe_result())
        self.reply("desk-0001")
        self.step()
        self.assertEqual(len(self.runs), 2)
        self.reply("desk-0002")
        self.step()
        self.step()
        self.assertEqual(len(self.runs), 2)
        self.cloud.poll()
        reports = [self.cloud.inspect(jid)["report"] for jid in s.PROBES]
        self.assertTrue(self.cloud.probe_result())
        self.assertEqual(reports[0]["session_tag"], reports[1]["session_tag"])
        for rep in reports:
            self.assertEqual(rep["note"], "Ответ принят")
            self.assertNotIn(CHAT, str(rep))
            self.assertNotIn("PRIVATE_PROGRESS", str(rep))
        for name in self.cloud.box.files:
            self.assertNotIn("Ответ принят".encode(), self.cloud.box.read(name))
        self.assertFalse((self.desk.home / "identity.key").exists())

    def test_different_chats_do_not_confirm_pair(self):
        for index, (jid, spec) in enumerate(s.PROBES.items()):
            self.cloud.submit(jid, SOURCE, spec)
            self.desk.poll()
            self.desk.report(self.desk.get(jid, "job"), session_tag=str(index)*20, note="ok")
        self.cloud.poll()
        self.assertFalse(self.cloud.probe_result())

    def test_live_cli_turn_looks_interrupted_until_it_finishes(self):
        jid = "desk-0003"
        self.cloud.submit(jid, SOURCE, dict(SPEC, mode="manual"))
        self.step()
        self.reply(jid)
        row = self.turns[0]
        final = row["items"].pop()
        row.update(status="interrupted", startedAt=100, completedAt=None, durationMs=None)
        for _ in range(2):
            self.desk = self.listener()
            self.step()
            self.assertNotIn(jid + ".report", self.desk.box.files)
            self.assertTrue((self.desk.home / "inflight.json").exists())
        row["items"].append(final)
        row.update(status="completed", completedAt=185, durationMs=85000)
        self.step()
        self.step()
        self.cloud.poll()
        self.assertEqual(self.cloud.inspect(jid)["report"]["note"], "Ответ принят")
        self.assertEqual(len(self.runs), 1)
        self.assertFalse((self.desk.home / "inflight.json").exists())

    def test_chat_closed_during_identity_check(self):
        self.cloud.submit("desk-0003", SOURCE, dict(SPEC, mode="manual"))
        self.desk.poll()
        chat = Mock()
        chat.poll.return_value = 0
        s.deliver(self.desk, self.root, CHAT, chat)
        self.assertFalse(self.runs)
        self.assertFalse((self.desk.home / "inflight.json").exists())
        self.step()
        self.assertEqual(len(self.runs), 1)

    def test_one_window_wait_never_prompts_for_a_second_launcher(self):
        self.cloud.submit("desk-0003", SOURCE, dict(SPEC, mode="manual"))
        self.step()
        with patch("sys.stdout", new_callable=io.StringIO) as log:
            s.deliver(self.desk, self.root, CHAT, Mock())
        self.assertNotIn(".cmd", log.getvalue())
        with patch("sys.stdout", new_callable=io.StringIO) as log:
            s.deliver(self.desk, self.root, CHAT)
        self.assertIn("Resume.cmd", log.getvalue())
        self.assertEqual(len(self.runs), 1)

    def test_wait_distinguishes_queue_from_history_without_disclosing_task(self):
        jid = "desk-0332"
        self.cloud.submit(jid, SOURCE, dict(SPEC, mode="manual", task="PRIVATE_TASK"))
        self.step()

        def waiting():
            with patch("sys.stdout", new_callable=io.StringIO) as log:
                s.deliver(self.desk, self.root, CHAT, Mock())
            output = log.getvalue()
            self.assertIn(jid, output)
            for sensitive in ("PRIVATE_TASK", "PRIVATE_PROGRESS", CHAT, "PRIVATE_REPLY"):
                self.assertNotIn(sensitive, output)
            self.assertEqual(len(self.runs), 1)
            self.assertNotIn(jid + ".report", self.desk.box.files)
            return output

        self.assertIn("добавление в очередь", waiting())
        row = turn(self.runs[0], "PRIVATE_REPLY", status="interrupted")
        self.turns.append(row)
        self.assertIn("видно в истории", waiting())
        row["items"].append(row["items"][0])
        self.assertIn("нет отдельного хода", waiting())

    def test_only_signed_desk_manual_inline_with_no_private_file_instruction(self):
        spec = dict(SPEC, mode="manual", task='PRIVATE_COMMAND & $(other.exe)')
        self.cloud.submit("office-999", SOURCE, spec)
        self.cloud.submit("desk-0003", SOURCE, spec)
        with self.assertRaises(r.Error):
            self.cloud.submit("desk-0004", SOURCE, SPEC)
        self.step()
        self.assertNotIn("office-999.ack", self.desk.box.files)
        message = self.runs[0]
        signed = self.cloud.get("desk-0003", "job")
        self.assertTrue(signed["task"].startswith(spec["task"] + r.DESK_ACCESS_NOTE))
        self.assertEqual(self.cloud.get("office-999", "job")["task"], spec["task"])
        self.assertEqual(json.loads(message.splitlines()[1]),
                         {"task": signed["task"], "checks": spec["checks"]})
        self.assertNotIn("LOCALAPPDATA", message)
        self.assertNotIn("desk-0003.json", message)
        self.assertNotIn("Сверь SHA256", message)
        self.assertIn("не отправляй команды оборудованию", message)
        data = (self.desk.home / "desk-0003.json").read_bytes()
        self.assertEqual(json.loads(data), signed)
        self.assertIn("[desk-0003/" + r.digest(data)[:12] + "]", message)
        self.assertEqual(len(self.runs), 1)

    def test_one_window_records_delivery_without_another_diagnostic(self):
        self.cloud.submit("desk-0003", SOURCE, dict(SPEC, mode="manual"))
        self.desk.poll()
        chat = Mock()
        chat.poll.return_value = None
        s.deliver(self.desk, self.root, CHAT, chat)
        self.reply("desk-0003")
        self.step()
        self.cloud.poll()
        report = self.cloud.inspect("desk-0003")["report"]
        self.assertEqual(report["delivery"], "inline_work")
        self.assertNotIn(CHAT, str(report))
        self.assertNotIn("PRIVATE_TASK", str(report))

    def test_no_publication_without_room_for_access_note(self):
        with self.assertRaises(r.Error):
            self.cloud.submit("desk-0003", SOURCE, dict(SPEC, mode="manual", task="я" * 16000))
        self.cloud.box.sync()
        self.assertNotIn("desk-0003.job", self.cloud.box.files)

    def test_desk_clock_skew_warns_without_extending_deadlines(self):
        now = int(time.time())
        office = now + 3 * 3600 + 300
        spec = dict(SPEC, mode="manual")
        with patch.object(r.time, "time", return_value=now):
            self.cloud.submit("desk-0003", SOURCE, spec, hours=8)
        with patch.object(r.time, "time", return_value=office):
            self.step()
            self.reply("desk-0003")
            self.step()
        self.cloud.poll()
        with patch.object(r.time, "time", return_value=now):
            self.cloud.respond("desk-0003", "Проверено")
            with patch("sys.stdout", new_callable=io.StringIO) as log:
                self.cloud.submit("desk-0004", SOURCE, spec, hours=3)
            self.assertIn("Приёмник может пропустить", log.getvalue())
            job = self.cloud.get("desk-0004", "job")
            self.assertEqual(job["expires"] - job["issued"], 3 * 3600)
            with patch("sys.stdout", new_callable=io.StringIO) as log:
                self.cloud.submit("desk-0005", SOURCE, spec, hours=8)
            self.assertNotIn("Приёмник может пропустить", log.getvalue())
        with patch.object(r.time, "time", return_value=office):
            self.step()
        self.cloud.poll()
        self.assertNotIn("desk-0004.ack", self.cloud.box.files)
        self.assertIn("desk-0005.ack", self.cloud.box.files)
        self.assertEqual(len(self.runs), 2)
        with patch("sys.stdout", new_callable=io.StringIO) as log:
            self.cloud.status()
        self.assertIn("desk-0004 без подтверждения", log.getvalue())
        self.assertNotIn("desk-0005 без подтверждения", log.getvalue())

    def test_cloud_status_distinguishes_withheld_text_from_missing_delivery(self):
        self.cloud.submit("desk-0003", SOURCE, dict(SPEC, mode="manual"))
        self.step()
        self.assertEqual(self.runs[0].count(r.DESK_ACCESS_NOTE.strip()), 1)
        self.assertIn("ревизия", self.runs[0])
        self.reply("desk-0003")
        self.turns[0]["items"][-1]["text"] = self.turns[0]["items"][-1]["text"].replace(
            "Ответ принят", "Версия 5.0.0.49")
        self.step()
        self.cloud.poll()
        with patch("sys.stdout", new_callable=io.StringIO) as log:
            self.cloud.status()
        self.assertIn("inline_connect / текст оставлен на ПК", log.getvalue())
        report = self.cloud.inspect("desk-0003")["report"]
        self.assertEqual(report["error"], "report_withheld")
        self.assertIsNone(report["note"])
        self.assertEqual(len(self.runs), 1)

    def test_inflight_from_old_kit_is_matched_and_never_requeued(self):
        jid = "desk-0005"
        self.cloud.submit(jid, SOURCE, dict(SPEC, mode="manual"))
        self.desk.poll()
        job = self.desk.get(jid, "job")
        msg, marker = s.instruction(job, legacy=True)
        self.assertIn("LOCALAPPDATA", msg)
        self.assertNotIn("PRIVATE_TASK", msg)
        self.assertIn(r.digest(r.raw(job)), msg)
        path = self.desk.home / "inflight.json"
        path.write_bytes(r.raw(dict(id=jid, thread=CHAT, input=r.digest(msg.encode()), status="queued")))
        self.turns.append(turn(s.instruction(job)[0], marker+"\nWrong\n[/desk]"))
        self.step()
        self.assertTrue(path.exists())
        self.turns.append(turn(msg, marker+"\nOld answer\n[/desk]"))
        self.step()
        self.cloud.poll()
        report = self.cloud.inspect(jid)["report"]
        self.assertEqual(report["note"], "Old answer")
        self.assertNotIn("delivery", report)
        self.assertFalse(self.runs)
        self.assertFalse(path.exists())

    def test_unsupported_queue_api_defers_before_dispatch(self):
        self.cloud.submit("desk-0003", SOURCE, dict(SPEC, mode="manual"))
        with patch.object(s, "rpc", side_effect=r.Error("unsupported")), self.assertRaises(r.Error):
            self.step()
        self.assertFalse((self.desk.home / "inflight.json").exists())
        self.assertFalse(self.runs)
        self.step()
        self.assertEqual(len(self.runs), 1)

    def test_expiration_and_missing_chat(self):
        self.cloud.submit("desk-0001", SOURCE, s.PROBES["desk-0001"])
        self.threads.return_value = {OTHER:"wrong"}
        with self.assertRaises(r.Error):
            self.step()
        self.threads.return_value = {CHAT:"right"}
        with patch.object(r.time, "time", return_value=time.time()+8*86400):
            self.step()
        self.assertFalse(self.runs)

    def test_reject_changed_probe_and_missing_office_key(self):
        self.cloud.submit("desk-0001", SOURCE, dict(s.PROBES["desk-0001"], task="other"))
        with self.assertRaises(r.Error):
            self.step()
        self.office.ident.key.unlink()
        with self.assertRaises(r.Error):
            self.step()
        self.assertFalse(self.office.ident.key.exists())
        self.assertFalse(self.runs)

    def test_ambiguous_queue_error_does_not_retry(self):
        self.cloud.submit("desk-0001", SOURCE, s.PROBES["desk-0001"])
        self.desk.poll()
        def lost(project, tid, message):
            self.runs.append(message)
            raise r.Error("lost")

        with patch.object(s, "queue_message", side_effect=lost), self.assertRaises(r.Error):
            s.deliver(self.desk, self.root, CHAT)
        self.desk = self.listener()
        with patch("sys.stdout", new_callable=io.StringIO) as log:
            self.step()
        self.assertIn("desk-0001 Постановка в очередь не подтверждена", log.getvalue())
        self.assertEqual(len(self.runs), 1)
        with self.assertRaises(r.Error):
            s.deliver(self.desk, self.root, OTHER)

    def test_report_push_retry_never_requeues(self):
        self.cloud.submit("desk-0001", SOURCE, s.PROBES["desk-0001"])
        self.step()
        self.reply("desk-0001")
        with patch.object(self.desk.box, "append", side_effect=r.Error("offline")), self.assertRaises(r.Error):
            self.step()
        self.desk = self.listener()
        self.step()
        self.cloud.poll()
        self.assertEqual(len(self.runs), 1)
        self.assertEqual(self.cloud.inspect("desk-0001")["report"]["note"], "Ответ принят")
