"""Display-only experiment for the 80-word lab format. No station I/O."""
import itertools
import unittest

from oshsky_gateway_lab import stand_crc as lab
from oshsky_gateway_lab.stand_delay import PROFILE, Session
from oshsky_gateway_lab.zero_stream import Rejected
from test_oshsky_stand_joint import BIN, CLOCK, words

ALL = (0, 1, 2, 3)
PRESSURE = (278, 280, 276, 278)
HZ = (0, 348, 343, 0)
EMPTY = (None,)*4


class Source:
    """Previous memory is retained when the simulated drive stops replying."""
    def __init__(self):
        self.ai = [1]*4
        self.main = [1]*4
        self.ai_count = [1]*4
        self.main_count = [1]*4

    def image(self, t, pressure=ALL, hz=ALL):
        w = words(t)
        for i in ALL:
            if i in pressure:
                self.ai[i] = t
                self.ai_count[i] += 1
            if i in hz:
                self.main[i] = t
                self.main_count[i] += 1
            a, m = self.ai[i], self.main[i]
            # Synthetic one sample per second when present.
            w[11+3*i:14+3*i] = self.ai_count[i], 200+PRESSURE[i]//2, a
            w[67+i], w[71+i] = m-1, self.main_count[i]
            w[34+i], w[44+i] = HZ[i], 2 if HZ[i] else 1
        return w


class Panel:
    """Last confirmed values have individual expiry times in this simulation."""
    def __init__(self, start=0):
        self.session = Session(start, CLOCK, BIN)
        self.until = 0
        self.fields = {}

    def lost(self):
        self.session.close()
        self.fields.clear()
        self.until = 0

    def show(self, now):
        if now >= self.until:
            if self.until:
                self.lost()
            return EMPTY, EMPTY

        def current(k):
            value, expires, _ = self.fields.get(k, (None, 0, None))
            return value if now < expires else None
        return tuple(current(i) for i in ALL), tuple(current(4+i) for i in ALL)

    def keep(self, key, signature, value, expires):
        # A valid block can contain unchanged rows from an earlier scan.
        # Keep only identical rows within their original time budget.
        if value is not None:
            self.fields[key] = value, expires, signature
        elif key in self.fields and self.fields[key][2] != signature:
            self.fields.pop(key)

    def receive(self, w, sent=None):
        sent = w[0]*1000 if sent is None else sent
        now = sent+338
        self.show(now)
        frame = lab.reply(lab.publish(w, PROFILE))
        try:
            self.session.request(sent)
            event = self.session.feed(now, frame)
        except Rejected:
            self.lost()
            raise
        if event.values is not None:
            values = event.values
            floor = now-values.age_ms[1]
            self.until = floor+CLOCK.limit_ms
            for i, receipt in enumerate(values.pressure):
                signature = tuple(w[11+3*i:14+3*i])
                self.keep(i, signature, receipt.hundredths_bar if receipt else None,
                          now+5000-receipt.upper_ms if receipt else 0)
                signature = (w[71+i], w[67+i], w[63+i], w[34+i], w[44+i], w[43], w[57],
                             w[42] == ((w[58]-1) & 65535))
                lag = (w[58]-w[67+i]) & 65535
                self.keep(4+i, signature, values.hz_tenths[i], floor+5000-1000*lag-999)
        return event.status, self.show(now)


def trace(order=ALL):
    """Event time, input, pressures and frequencies actually visible in the model."""
    device, screen = Source(), Panel()
    screen.receive(device.image(11))
    yield 12338, "Норма", screen.receive(device.image(12))[1]
    screen.lost()
    yield 14250, "Обрыв", screen.show(14250)
    screen = Panel(14250)
    for t in (13, 14):
        sent = 14250+(t-13)*1000
        status, view = screen.receive(device.image(t), sent)
        if status != "before reference":
            raise AssertionError(status)
        yield sent+338, "Старая проба", view
    yield 16338, "Новая опора", screen.receive(device.image(16, (), ()))[1]
    for n in range(1, 5):
        t = 16+n
        _, view = screen.receive(device.image(t, order[:n], order[::-1][:n]))
        yield t*1000+338, f"Давление {n} из 4", view
    for t in (21, 22, 23):
        screen.receive(device.image(t, (0, 1, 3)))
    yield 23750, "Перед истечением срока", screen.show(23750)
    yield 23751, "Датчик 3 устарел", screen.show(23751)
    yield 24338, "Восстановление", screen.receive(device.image(24))[1]
    yield 26750, "Нет новых блоков", screen.show(26750)


class Display(unittest.TestCase):
    def test_all_recovery_orders(self):
        for order in itertools.permutations(ALL):
            with self.subTest(order=order):
                rows = [view for _, _, view in trace(order)]
                self.assertEqual(rows[0], (PRESSURE, HZ))
                self.assertEqual(rows[1:5], [(EMPTY, EMPTY)]*4)
                for n, (ai, hz) in enumerate(rows[5:9], 1):
                    self.assertEqual(ai, tuple(PRESSURE[i] if i in order[:n] else None for i in ALL))
                    self.assertEqual(hz, tuple(HZ[i] if i in order[-n:] else None for i in ALL))
                self.assertEqual(rows[9:], [(PRESSURE, HZ), ((278, 280, None, 278), HZ),
                                           (PRESSURE, HZ), (EMPTY, EMPTY)])

    def test_every_independent_combination(self):
        subsets = [tuple(i for i in ALL if mask & 1 << i) for mask in range(16)]
        for ai, hz in itertools.product(subsets, repeat=2):
            panel, src = Panel(), Source()
            panel.receive(src.image(10))
            view = panel.receive(src.image(11, ai, hz))[1]
            self.assertEqual(view, (tuple(PRESSURE[i] if i in ai else None for i in ALL),
                                    tuple(HZ[i] if i in hz else None for i in ALL)))

    def test_zero_invalid_and_repeat(self):
        panel, src = Panel(), Source()
        panel.receive(src.image(10))
        panel.receive(src.image(11))
        row = src.image(12)
        row[12], row[15], row[44] = 200, 199, 0
        _, (ai, hz) = panel.receive(row)
        self.assertEqual(ai, (0, None, 276, 278))
        self.assertEqual(hz, (None, 348, 343, 0))
        self.assertEqual(panel.receive(row, 13000)[0], "repeat")
        self.assertEqual(panel.show(14749), (ai, hz))
        self.assertEqual(panel.show(14750), (EMPTY, EMPTY))

    def test_rollback_clears_every_field(self):
        panel, src = Panel(), Source()
        old = src.image(10)
        panel.receive(old)
        panel.receive(src.image(11))
        with self.assertRaises(Rejected):
            panel.receive(old, 12000)
        self.assertEqual(panel.show(12338), (EMPTY, EMPTY))
