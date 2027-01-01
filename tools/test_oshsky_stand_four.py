"""Purely synthetic pressure series. No archived project required."""
from dataclasses import replace
from itertools import combinations, product
import unittest

from oshsky_gateway_lab.stand_four import Input, Observer, split


NOMINAL = (330,)*4
HIGH = (347, 330, 330, 330)


def frame(n, words=HIGH):
    return [Input(v, (n+65534) % 65536, n*3+1+i//2, True)
            for i, v in enumerate(words)]


def feed(obs, n, words=HIGH, *, row=None, now=None):
    return obs.push(frame(n, words) if row is None else row, round_id=n,
                    now_ms=n*3000+2300 if now is None else now)


def start():
    obs = Observer(spread=10, gap=20)
    assert feed(obs, 0, NOMINAL).state == "baseline"
    return obs


class FourTests(unittest.TestCase):
    def test_all_single_signs_and_peer_noise_across_wrap(self):
        for ch, sign in product(range(4), (-1, 1)):
            for peers in product((328, 330, 332), repeat=3):
                with self.subTest(ch=ch, sign=sign, peers=peers):
                    obs = start()
                    for n in (1, 2, 3, 4):
                        words = list(peers[n%3:]+peers[:n%3])
                        words.insert(ch, 330+sign*17)
                        r = feed(obs, n, words)
                        self.assertEqual(r.streak, min(n, 3))
                        self.assertEqual(r.candidate, ch+1 if n >= 3 else None)
                        self.assertEqual(r.direction, sign if n >= 3 else 0)

    def test_no_choice_for_split(self):
        for high in combinations(range(4), 2):
            obs = start()
            for n in range(1, 7):
                words = [357 if i in high else 330 for i in range(4)]
                r = feed(obs, n, words)
                self.assertEqual((r.state, r.candidate), ("ambiguous", None))

    def test_nearest_distance_and_spread_boundaries(self):
        def state(*values):
            return split(values, spread=10, gap=20)[0]
        self.assertEqual(state(260, 264, 266, 270), "close")
        self.assertEqual(state(260, 262, 270, 290), "ambiguous")
        self.assertEqual(state(260, 262, 270, 292), "isolated")
        self.assertEqual(state(260, 262, 272, 300), "ambiguous")
        self.assertEqual(state(230, 250, 252, 256), "ambiguous")
        self.assertEqual(state(228, 250, 252, 256), "isolated")
        for spread, gap in ((11, 10), (-1, 1), (False, 10)):
            with self.assertRaises(ValueError):
                Observer(spread=spread, gap=gap)

    def test_reset_on_source_sign_or_transition(self):
        for change in (NOMINAL, (313, 330, 330, 330),
                       (330, 347, 330, 330), (357, 340, 340, 340)):
            obs = start()
            trace = [HIGH, HIGH, change, HIGH, HIGH, HIGH]
            self.assertEqual([feed(obs, n, x).candidate for n, x in enumerate(trace, 1)],
                             [None]*5+[1])

    def test_motion_over_three_rounds(self):
        obs = start()
        for n in range(1, 6):
            # The peer centre moves 0.06 per step, hence 0.12 in two.
            self.assertIsNone(feed(obs, n, [v+3*n for v in HIGH]).candidate)

    def test_loss_and_return(self):
        obs = start()
        for n in (1, 2):
            feed(obs, n)
        row = frame(3)
        row[2] = replace(frame(2)[2], good=False)
        self.assertEqual(feed(obs, 3, row=row).state, "unavailable")
        for n in (4, 5, 6):
            row = frame(n)
            row[2] = replace(row[2], sequence=frame(n-1)[2].sequence)
            self.assertEqual(feed(obs, n, row=row).candidate, 1 if n == 6 else None)

    def test_bad_quality_and_malformed_or_repeated_input(self):
        for data, reason in ((dict(raw=1001), "unavailable"), (dict(raw=199), "unavailable"),
                             (dict(raw=True), "invalid round"), (dict(good=1), "unavailable"),
                             (dict(sequence=65534), "not renewed"), (dict(tick=1), "not renewed"),
                             (dict(tick=3), "timing"), (dict(tick=6), "timing")):
            row = frame(1)
            row[0] = replace(row[0], **data)
            self.assertEqual(feed(start(), 1, row=row).state, reason)
        self.assertEqual(feed(start(), 1, row=frame(1)[:3]).state, "invalid round")

    def test_out_of_order_receipts(self):
        row = frame(1)
        row[0] = replace(row[0], tick=5)
        self.assertEqual(feed(start(), 1, row=row).state, "timing")

    def test_age_and_interruption(self):
        for now, expected in ((7999, "watch"), (8000, "timing"), (8200, "gap")):
            obs = Observer(spread=10, gap=20)
            feed(obs, 0, now=3200)
            row = [replace(x, tick=3) for x in frame(1)]
            self.assertEqual(feed(obs, 1, row=row, now=now).state, expected)
        obs = start()
        self.assertEqual(feed(obs, 2).state, "gap")
        self.assertEqual(feed(obs, 2).state, "late round")
        self.assertEqual(feed(obs, 3).streak, 1)

    def test_rollback_requires_new_session(self):
        for change in (dict(sequence=65533), dict(tick=0)):
            obs = start()
            row = frame(1)
            row[0] = replace(row[0], **change)
            self.assertEqual(feed(obs, 1, row=row).state, "new session required")
            for n in range(2, 7):
                self.assertIsNone(feed(obs, n).candidate)

    def test_one_and_repeated_hidden_late_values(self):
        for repeats in (1, 4):
            obs = start()
            trace = [(330, 357, 357, 357)]*repeats + [(357,)*4]
            result = [feed(obs, n, x).candidate for n, x in enumerate(trace, 1)]
            self.assertEqual(result, [None]*2 if repeats == 1 else [None, None, 1, 1, None])


if __name__ == "__main__":
    unittest.main()
