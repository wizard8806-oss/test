"""Exercise real loopback streams; no connection to a Gateway/controller."""
import copy
import hashlib
import json
from pathlib import Path
import socket
import queue
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import oshsky_modbus_readonly as m


def native_tags():
    addresses = dict(m.WRITERS)
    addresses.update(m.COUNTERS)
    addresses.update(dict(zip(("RemotePrepare", "RemoteConfirm", "RemoteVersion", "RemotePhase",
                               "RemoteAction", "RemoteTicket", "RemoteReason", "RemoteSource",
                               "RemoteAliveCounter", "RemoteResetSnapshot"), range(3640, 3650))))
    addresses["PlcHeartbeat"] = 2840
    for i in range(117 - len(addresses)):
        addresses["Synthetic" + str(i)] = 5000 + i
    return [dict(NameInTree=name, Category="Teg", Address=str(address), Region="HOLDING_REGISTERS",
                 TypeInDevice="uint32" if name in m.COUNTERS else "uint16", Type="uint32",
                 Access="ReadWrite" if name in m.WRITERS else "ReadOnly",
                 Enabled="True", TegCalculation="False", KoffA="1.0", KoffB="0.0")
            for name, address in addresses.items()]


def seed(path, tags):
    tree = dict(NameInTree="Synthetic", node=dict(NameInTree="codex", tag=tags))
    with ZipFile(path, "w") as z:
        z.writestr("test.mbc", json.dumps(tree))
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Peer:
    def __init__(self, handler):
        self.handler = handler
        self.error = None

    def __enter__(self):
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(1)
        self.listener.settimeout(2)
        self.port = self.listener.getsockname()[1]
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        return self

    def run(self):
        try:
            client, _ = self.listener.accept()
            with client:
                self.handler(client)
        except BaseException as exc:
            self.error = exc

    def __exit__(self, *args):
        self.thread.join(2)
        self.listener.close()
        if self.thread.is_alive():
            raise AssertionError("Synthetic peer did not finish")
        if self.error is not None and not args[0]:
            raise self.error


def receive(client, framing):
    return m.recv_exact(client, 8 if framing == "rtu-over-tcp" else 12, time.monotonic() + 1)


def expected(address, count):
    return [((address + i) * 17 + 7) & 65535 for i in range(count)]


class PlanTests(unittest.TestCase):
    def test_native_export_preserves_source_and_original_access_but_has_no_test_writer(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "native.mbp"
            sha = seed(path, native_tags())
            before = path.read_bytes()
            plan = m.export_plan(path, sha)
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(117, len(plan["tags"]))
            self.assertEqual(4, sum(t["device_type"] == "uint32" for t in plan["tags"]))
            self.assertEqual(113, sum(t["device_type"] == "uint16" for t in plan["tags"]))
            for tag in plan["tags"]:
                self.assertTrue(any(b["address"] <= tag["address"] and
                                    tag["address"] + m.register_count(tag) <= b["address"] + b["count"]
                                    for b in plan["blocks"]))
            self.assertEqual(m.WRITERS, {t["name"]: t["address"] for t in plan["tags"] if t["source_access"] == "ReadWrite"})
            self.assertTrue(all(t["test_access"] == "ReadOnly" for t in plan["tags"]))
            self.assertNotIn(str(path), json.dumps(plan))
            small = m.select_32(plan)
            self.assertEqual(32, len(small))
            self.assertEqual(32, len({t["name"] for t in small}))
            for block in plan["blocks"]:
                self.assertTrue(any(block["address"] <= t["address"] < block["address"] + block["count"] for t in small))

    def test_two_word_counter_stays_in_one_block(self):
        tags = [{"address": 2173, "device_type": "uint16"},
                {"address": 2188, "device_type": "uint16"},
                {"address": 2200, "device_type": "uint32"}]
        self.assertEqual(m.read_blocks(tags),
                         [{"address": 2173, "count": 16}, {"address": 2200, "count": 2}])
        self.assertTrue(m.supported_source("Pump1RunMinutes", 2200, "uint32"))
        self.assertFalse(m.supported_source("Pump1RunMinutes", 2201, "uint32"))

    def test_counter_change_in_second_register(self):
        for name, address in m.COUNTERS.items():
            with self.subTest(name=name):
                tag = dict(name=name, address=address, device_type="uint32")
                plan = dict(tags=[tag], blocks=[dict(address=address, count=2)])
                records = [dict(ok=True, address=address, count=2, cycle=i, words=[7, i],
                                response_elapsed=i + 0.5, send_elapsed=i) for i in range(2)]
                result = m.summarize(plan, records, 2)
                self.assertEqual(1, result["tags"][name]["changes"])
                partial = dict(ok=True, address=address, count=1, cycle=0, words=[7],
                               response_elapsed=0.5, send_elapsed=0)
                rejected = m.summarize(plan, [partial], 2)
                self.assertEqual(0, rejected["tags"][name]["samples"])
                self.assertIsNone(rejected["tags"][name]["final_sample_age_seconds"])

    def test_known_counters_cannot_be_narrowed_or_shifted(self):
        for name, address in m.COUNTERS.items():
            for change in (dict(TypeInDevice="uint16"), dict(Address=str(address + 1))):
                with self.subTest(name=name, change=change), tempfile.TemporaryDirectory() as d:
                    tags = native_tags()
                    next(t for t in tags if t["NameInTree"] == name).update(change)
                    path = Path(d) / "counter.mbp"
                    sha = seed(path, tags)
                    with self.assertRaises(ValueError):
                        m.export_plan(path, sha)

    def test_reject_unreviewed_writer_alias_scaling_type_and_source_changes(self):
        changes = (
            lambda t: t[-1].update(Access="ReadWrite"),
            lambda t: t[0].update(Address="2101"),
            lambda t: t[-1].update(KoffA="0.1"),
            lambda t: t[-1].update(TypeInDevice="uint32"),
            lambda t: t[-1].update(Enabled="False"),
            lambda t: t[-1].update(NameInTree=t[0]["NameInTree"]),
            lambda t: t[-1].update(Type="=untrusted"),
        )
        for change in changes:
            with self.subTest(change=change), tempfile.TemporaryDirectory() as d:
                tags = native_tags()
                change(tags)
                path = Path(d) / "native.mbp"
                sha = seed(path, tags)
                with self.assertRaises(ValueError):
                    m.export_plan(path, sha)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "native.mbp"
            seed(path, native_tags())
            with self.assertRaises(ValueError):
                m.export_plan(path, "0" * 64)

    def test_grouping_keeps28_registers_and16_unused_words(self):
        blocks = m.read_blocks([dict(address=x) for x in (0, 17, 27, 28, 45, 63, 65535)])
        self.assertEqual([dict(address=0, count=28), dict(address=28, count=18),
                          dict(address=63, count=1), dict(address=65535, count=1)], blocks)

    def test_cli_refuses_to_overwrite_an_output_or_source(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            profile = root / "native.mbp"
            sha = seed(profile, native_tags())
            existing = root / "keep.json"
            existing.write_text("KEEP")
            args = ["tool", "export", "--profile", str(profile), "--source-sha256", sha,
                    "--plan", str(existing), "--map-csv", str(root / "all.csv"),
                    "--selection32-csv", str(root / "small.csv")]
            with patch.object(m.sys, "argv", args), self.assertRaises(ValueError):
                m.main()
            self.assertEqual("KEEP", existing.read_text())
            self.assertEqual(sha, hashlib.sha256(profile.read_bytes()).hexdigest())
            self.assertFalse((root / "all.csv").exists())


class ProtocolTests(unittest.TestCase):
    def test_modbus_crc_known_vector(self):
        self.assertEqual(bytes.fromhex("c5cd"), struct.pack("<H", m.crc16(bytes.fromhex("01030000000a"))))

    def test_both_framings_decode_fragmented_headers_and_payload_at28_word_limit(self):
        for framing in ("rtu-over-tcp", "tcp"):
            with self.subTest(framing=framing):
                def handler(client):
                    request = receive(client, framing)
                    self.assertEqual(3, request[1 if framing == "rtu-over-tcp" else 7])
                    response = m.simulator_reply(request, framing, 1)
                    for i in range(0, len(response), 2):
                        client.sendall(response[i:i + 2])
                        time.sleep(0.001)
                with Peer(handler) as peer, socket.create_connection(("127.0.0.1", peer.port)) as client:
                    self.assertEqual(expected(100, 28), m.fc03(client, framing, 1, 100, 28))

    def test_corrupt_crc_wrong_unit_count_and_transaction_are_never_values(self):
        cases = (("rtu-over-tcp", "crc"), ("rtu-over-tcp", "unit"),
                 ("rtu-over-tcp", "count"), ("tcp", "transaction"), ("tcp", "length"))
        for framing, corruption in cases:
            with self.subTest(corruption=corruption):
                def handler(client):
                    data = bytearray(m.simulator_reply(receive(client, framing), framing, 1))
                    where = {"crc": -1, "unit": 0, "count": 2, "transaction": 1, "length": 5}[corruption]
                    data[where] ^= 1
                    client.sendall(data)
                with Peer(handler) as peer, socket.create_connection(("127.0.0.1", peer.port)) as client:
                    with self.assertRaises(m.ProtocolError):
                        m.fc03(client, framing, 1, 100, 2)

    def test_exceptions_and_early_disconnect_do_not_publish_a_sample(self):
        for framing in ("rtu-over-tcp", "tcp"):
            def handler(client):
                request = receive(client, framing)
                body = bytes((1, 0x83, 2))
                response = (body + struct.pack("<H", m.crc16(body)) if framing == "rtu-over-tcp"
                            else request[:2] + struct.pack(">HH", 0, 3) + body)
                client.sendall(response)
            with self.subTest(framing=framing), Peer(handler) as peer, socket.create_connection(("127.0.0.1", peer.port)) as client:
                with self.assertRaisesRegex(m.ProtocolError, "exception 2"):
                    m.fc03(client, framing, 1, 100, 2)
        with Peer(lambda c: receive(c, "rtu-over-tcp")) as peer, socket.create_connection(("127.0.0.1", peer.port)) as client:
            with self.assertRaisesRegex(m.ProtocolError, "closed"):
                m.fc03(client, "rtu-over-tcp", 1, 100, 2)

    def test_trickle_does_not_restart_the_total_request_deadline(self):
        def handler(client):
            response = m.simulator_reply(receive(client, "rtu-over-tcp"), "rtu-over-tcp", 1)
            try:
                for byte in response:
                    time.sleep(0.025)
                    client.sendall(bytes((byte,)))
            except OSError:
                pass
        with Peer(handler) as peer, socket.create_connection(("127.0.0.1", peer.port)) as client:
            start = time.monotonic()
            with self.assertRaises(TimeoutError):
                m.fc03(client, "rtu-over-tcp", 1, 100, 2, timeout=0.08)
            self.assertLess(time.monotonic() - start, 0.3)

    def test_bad_stream_is_closed_not_salvaged_and_no_retry_within_cycle(self):
        observed = []
        def handler(client):
            request = receive(client, "rtu-over-tcp")
            observed.append(request)
            response = m.simulator_reply(request, "rtu-over-tcp", 1)
            bad = response[:-1] + bytes((response[-1] ^ 1,))
            client.sendall(bad + response)
            try:
                observed.append(client.recv(8))
            except ConnectionResetError:
                observed.append(b"")
        with Peer(handler) as peer:
            records, elapsed = m.capture(dict(blocks=[dict(address=100, count=2)]),
                                         "127.0.0.1", peer.port, "rtu-over-tcp", 1,
                                         seconds=0.1, interval=1, timeout=0.08)
        self.assertEqual(1, len(records))
        self.assertFalse(records[0]["ok"])
        self.assertNotIn("words", records[0])
        self.assertEqual(b"", observed[1])

    def test_out_of_range_requests_send_no_bytes(self):
        client = Mock()
        for address, count in ((0, 29), (65535, 2), (-1, 1), (0, 0)):
            with self.subTest(address=address, count=count), self.assertRaises(ValueError):
                m.fc03(client, "rtu-over-tcp", 1, address, count)
        client.sendall.assert_not_called()

    def test_reconnect_checks_owner_and_never_reuses_the_old_valid_tail(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(2)
        listener.settimeout(2)
        errors = []
        def run():
            try:
                for attempt in range(2):
                    client, _ = listener.accept()
                    with client:
                        request = receive(client, "rtu-over-tcp")
                        good = m.simulator_reply(request, "rtu-over-tcp", 1)
                        if attempt == 0:
                            stale = bytes((1, 3, 4)) + struct.pack(">HH", 9999, 9999)
                            stale += struct.pack("<H", m.crc16(stale))
                            client.sendall(good[:-1] + bytes((good[-1] ^ 1,)) + stale)
                        else:
                            client.sendall(good)
            except BaseException as exc:
                errors.append(exc)
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        guard = Mock()
        try:
            rows, elapsed = m.capture(dict(blocks=[dict(address=100, count=2)]),
                                      "127.0.0.1", listener.getsockname()[1], "rtu-over-tcp", 1,
                                      seconds=0.25, interval=0.15, timeout=0.1, connect_guard=guard)
            thread.join(2)
            self.assertFalse(thread.is_alive())
            self.assertEqual([], errors)
            self.assertEqual(2, len(rows))
            self.assertFalse(rows[0]["ok"])
            self.assertTrue(rows[1]["ok"])
            self.assertEqual(expected(100, 2), rows[1]["words"])
            self.assertEqual(2, guard.call_count)
        finally:
            listener.close()

    def test_simulator_refuses_write_and_register_pattern_stays_unchanged(self):
        body = struct.pack(">BBHH", 1, 6, 100, 0xAAAA)
        request = body + struct.pack("<H", m.crc16(body))
        response = m.simulator_reply(request, "rtu-over-tcp", 1)
        self.assertEqual(bytes((1, 0x86, 1)), response[:3])
        read = struct.pack(">BBHH", 1, 3, 100, 1)
        response = m.simulator_reply(read + struct.pack("<H", m.crc16(read)), "rtu-over-tcp", 1)
        self.assertEqual(expected(100, 1), [struct.unpack(">H", response[3:5])[0]])


class DelayReplayTests(unittest.TestCase):
    def test_replay_matches_three_recorded_periods_without_client_waits(self):
        from analyze_oshsky_gateway_gaps import events, periods
        path = (Path(__file__).resolve().parents[1] /
                "docs/reports/assets/oshsky-antenna-50684ff/intervals/control.csv")
        with path.open(encoding="utf-8-sig") as stream:
            blocks = list(periods(list(events(stream))))
        worst = max(range(len(blocks)), key=lambda i: blocks[i][-1].ms - blocks[i][0].ms)
        durations = [tuple(rx.ms - tx.ms for tx, rx in zip(b[1::2], b[2::2]))
                     for b in blocks[worst-1:worst+2]]
        self.assertEqual([sum(row) for row in durations], [6694, 19768, 5184])
        self.assertEqual(tuple(t for row in durations for t in row), m.REPLAY_1633_MS)

    def test_replay_rejects_wrong_target_or_protocol_before_listening(self):
        for host, port, framing, unit in [
                ("127.0.0.1", 50008, "rtu-over-tcp", 1),
                ("192.0.2.1", 15008, "rtu-over-tcp", 1),
                ("127.0.0.1", 15008, "tcp", 1),
                ("127.0.0.1", 15008, "rtu-over-tcp", 2)]:
            with self.subTest(host=host, port=port, framing=framing, unit=unit):
                with self.assertRaises(ValueError):
                    m.serve_simulator(host, port, framing, unit, 1, None, replay_1633=True)

    def test_replay_changes_only_synthetic_words_and_still_refuses_writes(self):
        def answer(function, sample):
            body = struct.pack(">BBHH", 1, function, 100, 1)
            frame = body + struct.pack("<H", m.crc16(body))
            result = m.simulator_reply(frame, "rtu-over-tcp", 1, sample_offset=sample)
            self.assertEqual(m.crc16(result[:-2]), struct.unpack("<H", result[-2:])[0])
            return result
        self.assertNotEqual(answer(3, 1), answer(3, 19))
        self.assertEqual(answer(6, 1)[:3], bytes((1, 0x86, 1)))


class OwnershipAndFreshnessTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "The actual mutex requires Windows")
    def test_actual_windows_mutex_excludes_a_second_probe_and_releases(self):
        with patch.object(m, "windows_owner_check") as query:
            with m.main_lease(False):
                with self.assertRaisesRegex(ValueError, "Another independent"):
                    with m.main_lease(False):
                        self.fail("Second probe obtained the lease")
            with m.main_lease(False):
                pass
            self.assertEqual(2, query.call_count)

    def test_simulation_cannot_target_main_and_remote_hosts_are_rejected(self):
        for host, port, simulator in (("127.0.0.1", 50008, True), ("192.0.2.10", 15008, True)):
            with self.subTest(host=host), self.assertRaises(ValueError):
                m.check_scan_target(host, port, simulator)
        with patch.object(m.sys, "platform", "linux"), self.assertRaises(ValueError):
            m.check_scan_target("127.0.0.1", 50008, False)

    def test_windows_owner_query_fails_closed(self):
        listener = "TCP 127.0.0.1:50008 0.0.0.0:0 LISTENING 123"
        for output in ("", "unavailable", "TCP malformed", listener + "\nTCP [::1]:10 [::1]:50008 SYN_SENT 42"):
            with patch.object(m.subprocess, "run", return_value=Mock(stdout=output)), self.assertRaises(ValueError):
                m.windows_owner_check()
        with patch.object(m.subprocess, "run", return_value=Mock(stdout=listener + "\nTCP 127.0.0.1:20 127.0.0.1:50008 TIME_WAIT 0"
                                                               + "\nTCP 192.0.2.1:21 192.0.2.2:50008 ESTABLISHED 48")):
            m.windows_owner_check()
        with patch.object(m.subprocess, "run", side_effect=subprocess.TimeoutExpired("query", 20)), self.assertRaises(subprocess.TimeoutExpired):
            m.windows_owner_check()

    def test_connect_guard_runs_before_every_new_connection(self):
        guard = Mock(side_effect=ValueError("Main already owned"))
        with patch.object(m.socket, "create_connection") as connect:
            rows, elapsed = m.capture(dict(blocks=[dict(address=100, count=1)]), "127.0.0.1", 15008,
                                       "rtu-over-tcp", 1, 0.05, 0.01, 0.01, connect_guard=guard)
        guard.assert_called_once()
        connect.assert_not_called()
        self.assertEqual(1, len(rows))
        self.assertTrue(rows[0]["fatal"])
        self.assertFalse(rows[0]["ok"])

    def test_failed_block_cannot_refresh_older_values_or_unseen_tags(self):
        plan = dict(tags=[dict(name="Heartbeat", address=100), dict(name="OwnFault", address=101)],
                    blocks=[dict(address=100, count=2)])
        rows = [dict(cycle=1, ok=True, address=100, count=2, words=[12, 9], response_elapsed=1),
                dict(cycle=2, ok=False, address=100, count=2, response_elapsed=4)]
        summary = m.summarize(plan, rows, 20)
        self.assertEqual(1, summary["complete_cycles"])
        self.assertEqual(19, summary["tags"]["Heartbeat"]["final_sample_age_seconds"])
        self.assertEqual(1, summary["tags"]["Heartbeat"]["samples"])
        empty = m.summarize(plan, rows[1:], 20)
        self.assertIsNone(empty["tags"]["OwnFault"]["final_sample_age_seconds"])
        self.assertEqual(0, empty["tags"]["OwnFault"]["samples"])
        self.assertEqual(15, summary["freshness_seconds"])

    def test_fresh_transport_does_not_hide_a_frozen_heartbeat(self):
        plan = dict(tags=[dict(name="Heartbeat", address=100)], blocks=[dict(address=100, count=1)])
        rows = [dict(cycle=i, ok=True, address=100, count=1, words=[12 if i <= 18 else 13],
                     send_elapsed=i - 0.1, response_elapsed=i) for i in range(1, 21)]
        result = m.summarize(plan, rows, 21)
        tag = result["tags"]["Heartbeat"]
        self.assertEqual(1, tag["max_observed_silence_seconds"])
        self.assertEqual(18, tag["max_observed_unchanged_span_seconds"])
        self.assertEqual(1, tag["changes"])
        self.assertAlmostEqual(0.1, result["max_successful_request_seconds"])


class CommandLineIntegrationTests(unittest.TestCase):
    def test_complete117_tag_export_simulator_scan_and_report_for_both_framings(self):
        script = Path(m.__file__).resolve()
        for framing in ("rtu-over-tcp", "tcp"):
            with self.subTest(framing=framing), tempfile.TemporaryDirectory() as d:
                root = Path(d)
                source = root / "synthetic.mbp"
                sha = seed(source, native_tags())
                plan = root / "plan.json"
                exported = subprocess.run([sys.executable, "-B", str(script), "export", "--profile", str(source),
                                           "--source-sha256", sha, "--plan", str(plan),
                                           "--map-csv", str(root / "all.csv"),
                                           "--selection32-csv", str(root / "small.csv")],
                                          capture_output=True, text=True, timeout=20, check=True)
                self.assertEqual(0, json.loads(exported.stdout)["test_writers"])
                server = subprocess.Popen([sys.executable, "-B", str(script), "simulate", "--host", "127.0.0.1",
                                           "--port", "0", "--framing", framing, "--seconds", "10",
                                           "--out", str(root / "server.jsonl")],
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                try:
                    # Windows select() cannot wait on pipe handles. A bounded
                    # reader thread works on Windows and Unix without a shell.
                    headers = queue.Queue(maxsize=1)
                    reader = threading.Thread(target=lambda: headers.put(server.stdout.readline()), daemon=True)
                    reader.start()
                    meta = json.loads(headers.get(timeout=5))
                    reader.join(1)
                    output = root / "capture.jsonl"
                    subprocess.run([sys.executable, "-B", str(script), "scan", "--host", "127.0.0.1",
                                    "--port", str(meta["port"]), "--framing", framing,
                                    "--seconds", "2.8", "--interval", "1", "--timeout", "0.5",
                                    "--out", str(output), "--plan", str(plan), "--simulator"],
                                   capture_output=True, text=True, timeout=20, check=True)
                    server.communicate(timeout=15)
                    self.assertEqual(0, server.returncode)
                    rows = [json.loads(line) for line in output.read_text().splitlines()]
                    self.assertTrue(rows[0]["simulator"])
                    summary = rows[-1]
                    self.assertGreaterEqual(summary["complete_cycles"], 2)
                    self.assertEqual(0, summary["failures"])
                    self.assertEqual(117, len(summary["tags"]))
                    self.assertTrue(all(t["samples"] >= 2 for t in summary["tags"].values()))
                    self.assertTrue(all(t["changes"] == 0 for t in summary["tags"].values()))
                    for row in rows[1:-1]:
                        self.assertEqual(expected(row["address"], row["count"]), row["words"])
                    log = [json.loads(line) for line in (root / "server.jsonl").read_text().splitlines()]
                    self.assertIn("SIMULATOR", log[0]["scope"])
                    self.assertTrue(all(row["function"] == 3 and not row["write_refused"]
                                        for row in log[1:] if "function" in row))
                finally:
                    if server.poll() is None:
                        server.terminate()
                    server.communicate(timeout=2)


if __name__ == "__main__":
    unittest.main()
