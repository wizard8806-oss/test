"""Offline startup diagnostics only. No permissions, transport or real station data.

Each input is one bounded observation including *all* intermediate events.
The simulator knows what caused an announcement. The observer does not.
"""
import unittest
from itertools import permutations, product


PAIRS = (("A", "one"), ("B", "two"), ("C", "three"), ("D", "four"))
MAIN = "main-up"
CANDIDATE = "possible startup"
OTHER = "unconfirmed"


def classify(events):
    """Require a complete group without relying on the order of the listeners."""
    if not events or events[0] != MAIN or len(events) != len(PAIRS) + 1:
        return OTHER
    return CANDIDATE if set(events[1:]) == set(PAIRS) else OTHER


def simulate(order, retained=(), client=None):
    """Compose single-port observations from RestartReplay and BindingReplay."""
    events = [MAIN]
    for pair in order:
        if pair not in retained or client == "accepted":
            events.append(pair)
        elif client == "refused":
            events.extend(("client refused", pair))
        # A retained listener with no client stays silent.
    return tuple(events)


class StartupTest(unittest.TestCase):
    def test_every_listener_order(self):
        for order in permutations(PAIRS):
            self.assertEqual(classify(simulate(order)), CANDIDATE)

    def test_missing_listener_and_explicit_refusal(self):
        for order in permutations(PAIRS):
            for pair in PAIRS:
                for client in (None, "refused"):
                    events = simulate(order, (pair,), client)
                    self.assertEqual(classify(events), OTHER)

    def test_incomplete_duplicate_and_wrong_assignment(self):
        for order in permutations(PAIRS):
            for size in range(len(order)):
                self.assertEqual(classify((MAIN,) + order[:size]), OTHER)
            a, b, c, d = order
            for wrong in ((a, a, c, d), (("X", a[1]), b, c, d),
                          ((a[0], b[1]), (b[0], a[1]), c, d)):
                self.assertEqual(classify((MAIN,) + wrong), OTHER)

    def test_do_not_drop_intermediate_events_or_join_separate_observations(self):
        events = (MAIN,) + PAIRS
        self.assertEqual(classify(()), OTHER)
        for position in range(len(events) + 1):
            for marker in (MAIN, PAIRS[0], "down", "client refused", "traffic",
                           "gap", "new day", "process changed", "truncated line"):
                trace = events[:position] + (marker,) + events[position:]
                self.assertEqual(classify(trace), OTHER)
            if 0 < position < len(events):
                self.assertEqual(classify(events[:position]), OTHER)
                self.assertEqual(classify(events[position:]), OTHER)

    def test_visible_group_cannot_prove_listener_creation(self):
        collisions = 0
        for order in permutations(PAIRS):
            clean = simulate(order)
            for flags in product((False, True), repeat=len(PAIRS)):
                retained = {p for p, old in zip(PAIRS, flags) if old}
                if not retained:
                    continue
                ambiguous = simulate(order, retained, "accepted")
                self.assertEqual(ambiguous, clean)
                self.assertEqual(classify(ambiguous), CANDIDATE)
                collisions += 1
        self.assertEqual(collisions, 360)


if __name__ == "__main__":
    unittest.main()
