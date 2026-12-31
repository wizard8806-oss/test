"""Offline regression tests. No equipment, local listener or Windows objects."""
import unittest
from unittest.mock import patch

from check_oshsky_pressure_pair import frame
from oshsky_reserve import PLAN, Reserve, Unsafe
from oshsky_reserve_lab import Exchange, Lab


class ReserveTests(unittest.TestCase):
    def setUp(self):
        self.lab = Lab(tagged=True)
        self.reader = Reserve(self.lab)

    def drive(self, steps=1):
        for _ in range(steps):
            delay = self.reader.step()
            if delay is None:
                break
            self.lab.time += delay

    def prime(self):
        self.drive(len(PLAN))
        self.assertIsNone(self.reader.current())
        self.drive(len(PLAN)-1)
        self.assertIsNone(self.reader.current())
        self.drive()
        self.assertEqual(self.reader.current().pressure_cbar, 272)

    def test_read_only_and_counter_wrap(self):
        self.assertEqual(len(PLAN), 18)
        with patch("socket.socket", side_effect=AssertionError("network access")):
            self.prime()
            self.drive(18*5)
        self.assertEqual(self.reader.stats["wraps"], 1)
        self.assertEqual(self.lab.requests, 126)
        self.assertEqual(self.lab.opens, 1)
        self.assertEqual(self.reader.current().hz2_tenths, 251)
        stream = self.lab.stream(self.reader.session, *PLAN[0], object())
        for bad in (b'\x01\x06\x00\x01\x00\x02', b'\x01\x10\x00\x01\x00\x02',
                    b'\x02\x03\x00\x01\x00\x02', b'\x01\x03\x00\x01\x00\x02'):
            with self.assertRaises(Unsafe):
                stream.sendall(frame(bad))
        self.assertEqual(self.lab.requests, 126)

    def test_each_transient_needs_two_new_complete_cycles(self):
        for fault in ("timeout", "bad_crc", "zero", "duplicate", "late", "drop"):
            with self.subTest(fault=fault):
                self.setUp()
                self.prime()
                self.drive(5)  # next transaction is the pressure group
                self.lab.fault = fault
                self.assertEqual(self.reader.step(), 10000)
                self.assertIsNone(self.reader.current())
                self.assertEqual(self.lab.closes, 1)
                self.lab.fault = None
                self.lab.overrides = {2302: 284}
                self.lab.time += 9999
                self.assertEqual(self.reader.step(), 1)
                self.assertEqual(self.lab.opens, 1)
                self.lab.time += 1
                self.drive(35)
                self.assertIsNone(self.reader.current())
                self.drive()
                self.assertEqual(self.reader.current().pressure_cbar, 284)
                self.assertEqual(self.lab.opens, 2)

    def test_no_blind_retry_ambiguous_source_or_missing_proof(self):
        self.prime()
        self.lab.fault = "timeout"
        self.drive()
        self.lab.fault = None
        self.lab.clear = False
        for wait in (20000, 40000, 60000, 60000):
            self.assertEqual(self.reader.step(), wait)
            self.lab.time += wait
            self.assertIsNone(self.reader.current())
        self.assertEqual(self.lab.opens, 1)
        self.lab.clear = True
        self.prime()
        self.assertEqual(self.lab.opens, 2)

    def test_repeated_loss_while_priming_and_stop_while_waiting(self):
        self.prime()
        self.lab.online = False
        self.drive()
        self.lab.online = True
        self.drive(20)
        self.lab.fault = "drop"
        self.assertEqual(self.reader.step(), 20000)
        self.lab.fault = None
        self.reader.stop()
        self.lab.time += 86400000
        self.assertIsNone(self.reader.step())
        self.assertIsNone(self.reader.current())
        self.assertEqual((self.lab.opens, self.lab.closes), (2, 2))
        self.assertEqual(self.reader.state, "stopped")

    def test_recovery_at_three_points_during_max_backoff(self):
        for offset in (1, 30000, 59999):
            with self.subTest(offset_ms=offset):
                self.setUp()
                self.prime()
                self.lab.online = False
                for wait in (10000, 20000, 40000, 60000):
                    self.assertEqual(self.reader.step(), wait)
                    self.lab.time += wait
                self.assertEqual(self.reader.step(), 60000)
                self.lab.time += offset
                self.lab.online = True
                restored = self.lab.time
                self.assertEqual(self.reader.step(), 60000 - offset)
                self.assertEqual(self.lab.requests, 36)
                self.lab.time += 60000 - offset
                self.drive(35)
                self.assertIsNone(self.reader.current())
                self.reader.step()
                self.assertEqual(self.lab.time - restored, 60000 - offset + 14310)
                self.assertEqual(self.reader.current().pressure_cbar, 272)

    def test_valid_old_pressure_with_correct_crc_needs_independent_proof(self):
        self.prime()
        self.drive(5)
        self.lab.overrides = {2302: 290}
        original = Exchange.sendall

        def old_pressure(stream, request):
            self.assertEqual(stream.block, (2300, 9))
            stream.words[2302] = 272
            original(stream, request)
            stream.origin = None

        with patch.object(Exchange, "sendall", old_pressure):
            self.assertEqual(self.reader.step(), 10000)
        self.assertEqual(self.reader.reason, "ambiguous")
        self.assertIsNone(self.reader.current())
        self.lab.clear = False
        self.lab.time += 10000
        self.assertEqual(self.reader.step(), 20000)
        self.assertEqual(self.lab.opens, 1)
        self.lab.clear = True
        self.lab.time += 20000
        self.drive(36)
        self.assertEqual(self.reader.current().pressure_cbar, 290)

    def test_no_origin_support_means_no_connection(self):
        bus = Lab()
        reader = Reserve(bus)
        self.assertIsNone(reader.step())
        self.assertEqual(reader.reason, "origin_unavailable")
        self.assertEqual((bus.opens, bus.requests), (0, 0))
        bus.tagged = True
        bus.time += 60000
        self.assertIsNone(reader.step())
        self.assertEqual((bus.opens, bus.requests), (0, 0))

    def test_missing_boolean_or_reused_reply_marker_is_invalid(self):
        for marker in (None, True, False, "ok", "previous"):
            with self.subTest(marker=marker):
                self.setUp()
                self.prime()
                prior = self.lab.exchange.origin
                returned = prior if marker == "previous" else marker
                with patch.object(self.lab, "reply_origin", return_value=returned):
                    self.assertEqual(self.reader.step(), 10000)
                self.assertIsNone(self.reader.current())
                self.assertEqual(self.reader.reason, "ambiguous")
                self.assertEqual(self.lab.closes, 1)
                self.lab.tagged = False
                self.lab.time += 60000
                self.assertIsNone(self.reader.step())
                self.assertEqual(self.lab.opens, 1)

    def test_loss_of_source_support_invalidates_display(self):
        self.prime()
        self.lab.tagged = None
        self.assertIsNone(self.reader.current())
        self.assertEqual(self.reader.reason, "origin_unavailable")
        self.assertIsNone(self.reader.step())
        self.assertEqual((self.lab.requests, self.lab.closes), (36, 1))

    def test_same_visible_history_after_a_minute_backoff(self):
        """Two different origins can yield the same complete RTU transcript."""
        pressure_index = PLAN.index((2300, 9))
        send = Exchange.sendall

        def replay(late, evidence):
            self.setUp()
            trace = []
            saved = None

            def record(stream, request):
                nonlocal saved
                send(stream, request)
                dropped = self.lab.fault == "drop"
                if stream.block == PLAN[pressure_index]:
                    if dropped:
                        saved = stream.pending, stream.origin
                    elif self.lab.session == 2 and self.reader.stats["cycles"] == 3:
                        if late:
                            self.assertNotEqual(saved[0], stream.pending)
                            stream.pending = saved[0]
                            if evidence == "independent":
                                stream.origin = saved[1]
                        if evidence == "unknown":
                            stream.origin = None
                        # Blind negative control deliberately gives old data a new label.
                trace.append((self.lab.time, request, None if dropped else stream.pending))

            with patch.object(Exchange, "sendall", record):
                self.prime()
                self.drive(pressure_index)
                self.lab.fault = "drop"
                self.drive()
                self.assertIsNone(self.reader.current())
                self.lab.fault = None
                self.lab.online = False
                for pause in (20000, 40000, 60000):
                    self.assertEqual(self.reader.step(), pause)
                    self.lab.time += pause
                self.lab.online = True
                self.drive(len(PLAN) + pressure_index)
                self.assertIsNone(self.reader.current())
                if late:
                    self.lab.overrides[2302] = 315
                self.drive()
                if self.reader.state == "priming":
                    self.drive(len(PLAN) - pressure_index - 1)
                value = self.reader.current()
                if value is None:
                    self.assertEqual(self.reader.reason, "ambiguous")
                self.reader.stop()
                self.assertEqual((self.lab.opens, self.lab.closes), (2, 2))
                return trace, value

        for mode in ("unknown", "independent", "blind"):
            with self.subTest(mode=mode):
                fresh, a = replay(False, mode)
                delayed, b = replay(True, mode)
                self.assertEqual(fresh[:len(delayed)], delayed)
                if mode == "independent":
                    self.assertEqual(a.pressure_cbar, 272)
                    self.assertIsNone(b)
                else:
                    self.assertEqual(fresh, delayed)
                    self.assertEqual(a, b)
                    if mode == "unknown":
                        self.assertIsNone(a)
                    else:
                        self.assertEqual(b.pressure_cbar, 272)  # Actual simulated value 315.

    def test_latched_stop_requires_new_authorization(self):
        for fault in ("change", "compete", "map", "bound", "authorized", "publisher", "release"):
            with self.subTest(fault=fault):
                self.setUp()
                self.prime()
                if fault == "map":
                    self.lab.overrides = {2329: 1}
                elif fault == "release":
                    self.lab.release_ok = self.lab.online = False
                elif fault in ("change", "compete"):
                    self.lab.fault = fault
                else:
                    setattr(self.lab, fault, False)
                self.drive(18)
                self.assertEqual(self.reader.state, "held")
                self.assertIsNone(self.reader.current())
                self.lab.time += 1000000
                self.lab.online = self.lab.exclusive = self.lab.authorized = self.lab.bound = True
                self.assertIsNone(self.reader.step())
                self.assertEqual(self.lab.opens, 1)

    def test_stand_binding_loss_around_reply_1191(self):
        # Replay the Stand's counts with synthetic replies and guard observations.
        # The two failures during a request have the same observable counts.
        for phase in ("after_send", "last_byte", "before_next_send"):
            with self.subTest(phase=phase):
                self.setUp()
                self.drive(1190)
                receive = Exchange.recv

                def receive_with_loss(stream, n):
                    if phase == "after_send":
                        self.lab.bound = False
                    data = receive(stream, n)
                    if phase == "last_byte" and not stream.pending:
                        self.lab.bound = False
                    return data

                with patch.object(Exchange, "recv", receive_with_loss):
                    self.drive()
                if phase == "before_next_send":
                    self.lab.bound = False
                    self.drive()
                expected = 1191 if phase == "before_next_send" else 1190
                self.assertEqual((self.lab.requests, self.reader.stats["responses"]), (1191, expected))
                self.assertEqual(self.reader.stats["cycles"], 66)
                self.assertEqual(self.reader.state, "held")
                self.assertEqual(self.reader.reason, "ownership")
                self.assertIsNone(self.reader.current())
                self.lab.bound = True
                self.lab.time += 60000
                self.assertIsNone(self.reader.step())
                self.assertEqual((self.lab.opens, self.lab.closes, self.lab.requests), (1, 1, 1191))

    def test_age_uses_receipt_not_publication(self):
        self.prime()
        sample = self.reader.current()
        self.lab.time = sample.pressure_ms + 14999
        self.assertEqual(self.reader.current().pressure_cbar, 272)
        self.lab.time += 1
        self.assertIsNone(self.reader.current().pressure_cbar)
        self.assertIsNotNone(self.reader.current().hz2_tenths)
        self.lab.time = sample.counter_ms + 15000
        self.assertIsNone(self.reader.current())

    def test_pressure_quality_and_frequency_quality_are_separate(self):
        self.prime()
        self.lab.overrides = {2303: 0}
        self.drive(6)
        self.assertIsNone(self.reader.current().pressure_cbar)
        self.drive(12)
        self.assertIsNone(self.reader.current().channel)
        self.assertEqual(self.reader.current().hz2_tenths, 251)
        self.lab.overrides = {2501: 0, 2511: 0}
        self.drive(18)
        self.assertIsNone(self.reader.current().hz2_tenths)
        self.assertEqual(self.reader.current().pressure_cbar, 272)
        self.lab.overrides = {2501: 0, 2511: 1}
        self.drive(18)
        self.assertEqual(self.reader.current().hz2_tenths, 0)

    def test_counter_stuck_reverse_or_jump(self):
        for delta in (0, -1, 17):
            with self.subTest(delta=delta):
                self.setUp()
                self.prime()
                self.lab.overrides = {2840: (self.reader.current().counter + delta) % 65536}
                self.drive(13)
                self.assertEqual(self.reader.reason, "counter")
                self.assertIsNone(self.reader.current())

    def test_service_age_only_after_confirmation(self):
        self.lab.service_age = 12147
        self.drive()
        self.assertEqual(self.lab.opens, 0)
        self.lab.service_age = 0
        self.prime()
        self.lab.service_age = 120000
        self.drive(20*18)
        self.assertEqual(self.lab.opens, 1)
        self.assertFalse(self.reader.service_fresh)
        self.assertIsNotNone(self.reader.current())
        self.lab.publisher = False
        self.assertIsNone(self.reader.current())
        self.assertEqual(self.reader.state, "held")

    def test_final_byte_at_deadline(self):
        self.lab.latency = 5000
        self.drive()
        self.assertEqual(self.reader.reason, "timeout")
        self.assertIsNone(self.reader.current())

    def test_stop_while_receiving_has_priority_over_retry(self):
        self.prime()
        def stop_then_drop(*_):
            self.reader.stop()
            raise ConnectionResetError
        with patch.object(Exchange, "recv", stop_then_drop):
            self.assertIsNone(self.reader.step())
        self.assertEqual(self.reader.state, "stopped")
        self.assertEqual(self.lab.closes, 1)
        self.assertIsNone(self.reader.current())
        self.assertIsNone(self.reader.step())

    def test_stop_while_checking_or_opening_never_sends(self):
        for phase, released in (("check", True), ("acquire", True), ("acquire", False)):
            with self.subTest(phase=phase, released=released):
                self.setUp()
                original = getattr(self.lab, phase)
                self.lab.release_ok = released

                def stop_during_guard(*args):
                    result = original(*args)
                    self.reader.stop()
                    return result

                with patch.object(self.lab, phase, stop_during_guard):
                    self.assertIsNone(self.reader.step())
                self.assertIsNone(self.reader.step())
                self.assertEqual(self.lab.requests, 0)
                self.assertEqual(self.lab.opens, int(phase == "acquire"))
                if released:
                    self.assertEqual(self.reader.state, "stopped")
                    self.assertEqual(self.lab.opens, self.lab.closes)
                else:
                    self.assertEqual(self.reader.reason, "release_unconfirmed")
                    self.assertEqual(self.reader.state, "held")

    def test_stop_during_release_has_priority_over_waiting(self):
        self.prime()
        original = self.lab.release

        def stop_during_release(session):
            self.reader.stop()
            return original(session)

        self.lab.online = False
        with patch.object(self.lab, "release", stop_during_release):
            self.assertIsNone(self.reader.step())
        self.assertEqual(self.reader.state, "stopped")
        self.assertEqual(self.lab.opens, self.lab.closes)
        self.assertIsNone(self.reader.step())

    def test_invalid_service_evidence_never_means_slow(self):
        for ages in ((-1, 0, 0), (1, 2, 0), (3, 1, 2), (None, 0, 0), (True, 0, 0)):
            with self.subTest(ages=ages):
                self.setUp()
                self.prime()
                self.lab.service_age, self.lab.published_age, self.lab.status_age = ages
                self.assertIsNone(self.reader.current())
                self.assertEqual(self.reader.reason, "service_times")
        self.setUp()
        self.prime()
        with patch.object(self.lab, "check", return_value=None):
            self.assertIsNone(self.reader.current())
        self.assertEqual(self.reader.reason, "service_unknown")

    def test_readout_guard_failure_clears_and_holds(self):
        self.prime()
        with patch.object(self.lab, "check", side_effect=ValueError):
            with self.assertRaises(ValueError):
                self.reader.current()
        self.assertIsNone(self.reader.current())
        self.assertEqual(self.lab.closes, 1)
        self.assertIsNone(self.reader.step())
        self.assertEqual(self.reader.reason, "internal")

    def test_no_calendar_cutoff_or_unbounded_events(self):
        self.prime()
        for _ in range(100):
            self.lab.online = False
            self.drive()
            self.lab.online = True
            self.prime()
        self.assertEqual(len(self.reader.events), 64)
        self.reader.stop()
        self.assertEqual(self.lab.closes, self.lab.opens)
        self.assertIsNone(self.reader.current())

    def test_full_day_boundaries_in_fast_fixture(self):
        # Shift monotonic origin across day boundaries without changing system time.
        self.lab.time = 86400_000 - 7200
        self.prime()
        self.assertGreater(self.lab.time, 86400_000)
        self.assertEqual(self.lab.opens, 1)
        self.assertEqual(self.reader.stats["confirmed_sessions"], 1)
