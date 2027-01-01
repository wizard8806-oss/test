"""Offline comparison of the Gateway startup log with synthetic TCP tables.

Each symbolic endpoint stands for a complete local family/address/port key.
Times are ordered ticks on one clock. A missing or ambiguous binding time
is None. Neither the Windows API nor a reader is called by this model.
"""

from dataclasses import dataclass, replace
from itertools import combinations, permutations
import unittest

from test_oshsky_gateway_startup import CANDIDATE, PAIRS, classify, simulate


KEYS = frozenset(port for _, port in PAIRS)
UNKNOWN = "no stable observation"
PRESENT = "listeners seen, startup not established"
APPEARED = "new TCP bindings seen in Listen"


@dataclass(frozen=True)
class Row:
    endpoint: str
    pid: int
    bound: int | None  # TCP owner table context bind, not the listen call
    state: str = "Listen"


@dataclass(frozen=True)
class Table:
    tick: int
    rows: tuple[Row, ...] | None  # None means incomplete, () means observed empty
    pid: int | None = 1
    started: int | None = 2


def observed(before, main, first, repeat):
    """Describe only the TCP evidence. Never infer the modem or allow a read."""
    if first.pid is None or first.started is None:
        return UNKNOWN
    if (first.pid, first.started) != (repeat.pid, repeat.started):
        return UNKNOWN
    if not 0 < first.started < first.tick < repeat.tick or first.pid <= 0:
        return UNKNOWN
    for sample in (first, repeat):
        if sample.rows is None or len(sample.rows) != len(KEYS):
            return UNKNOWN
        if {row.endpoint for row in sample.rows} != KEYS:
            return UNKNOWN
        if any(r.state != "Listen" or r.pid != first.pid for r in sample.rows):
            return UNKNOWN
    if set(first.rows) != set(repeat.rows):
        return UNKNOWN
    if before.rows != () or main is None or not max(before.tick, first.started) < main < first.tick:
        return PRESENT
    if any(r.bound is None or not main < r.bound < first.tick for r in first.rows):
        return PRESENT
    return APPEARED


BEFORE = Table(10, ())
MAIN_TICK = 20
ROWS = tuple(Row(port, 1, 21 + n) for n, (_, port) in enumerate(PAIRS))
FIRST = Table(30, ROWS)
REPEAT = Table(40, ROWS[::-1])


class WindowsListeners(unittest.TestCase):
    def test_group_and_all_prior_client_subsets(self):
        collisions = 0
        for order in permutations(PAIRS):
            self.assertEqual(classify(simulate(order)), CANDIDATE)
            self.assertEqual(observed(BEFORE, MAIN_TICK, FIRST, REPEAT), APPEARED)
            for size in range(1, len(PAIRS) + 1):
                for retained in combinations(PAIRS, size):
                    old = {port for _, port in retained}
                    rows = tuple(replace(r, bound=5) if r.endpoint in old else r for r in ROWS)
                    baseline = replace(BEFORE, rows=tuple(r for r in rows if r.endpoint in old))
                    self.assertEqual(simulate(order, retained, "accepted"), simulate(order))
                    self.assertEqual(observed(baseline, MAIN_TICK, Table(30, rows),
                                              Table(40, rows)), PRESENT)
                    collisions += 1
        self.assertEqual(collisions, 360)

    def test_preexisting_bind_even_when_listener_was_not_seen(self):
        for when in (None, 5, MAIN_TICK, FIRST.tick):
            rows = (replace(ROWS[0], bound=when),) + ROWS[1:]
            self.assertEqual(observed(BEFORE, MAIN_TICK, Table(30, rows), Table(40, rows)), PRESENT)

    def test_missing_history_or_unsure_order(self):
        self.assertEqual(observed(Table(10, None), MAIN_TICK, FIRST, REPEAT), PRESENT)
        for main in (None, BEFORE.tick, FIRST.tick):
            self.assertEqual(observed(BEFORE, main, FIRST, REPEAT), PRESENT)

    def test_restarted_owner(self):
        # A fresh process can predate MAIN. PID reuse between samples is different.
        fresh = replace(FIRST, started=15)
        self.assertEqual(observed(BEFORE, MAIN_TICK, fresh, replace(REPEAT, started=15)), APPEARED)
        self.assertEqual(observed(BEFORE, MAIN_TICK, FIRST, replace(REPEAT, started=32)), UNKNOWN)
        self.assertEqual(observed(BEFORE, MAIN_TICK, replace(FIRST, started=None),
                                  replace(REPEAT, started=None)), UNKNOWN)

    def test_missing_conflicting_or_bound_only(self):
        for rows in (None, (), ROWS[1:], ROWS + ROWS[:1], (ROWS[1],) + ROWS[1:],
                     (replace(ROWS[0], endpoint="other"),) + ROWS[1:],
                     (replace(ROWS[0], state="Bound"),) + ROWS[1:],
                     (replace(ROWS[0], pid=2),) + ROWS[1:]):
            self.assertEqual(observed(BEFORE, MAIN_TICK, Table(30, rows), Table(40, rows)), UNKNOWN)

    def test_rebind_with_same_owner_and_key(self):
        changed = (replace(ROWS[0], bound=35),) + ROWS[1:]
        self.assertEqual(observed(BEFORE, MAIN_TICK, FIRST, Table(40, changed)), UNKNOWN)

    def test_route_is_not_a_field_of_a_listener(self):
        # Hypothetical internal reorder *after* correct startup announcements.
        # Both histories keep the same sockets and all OS events, including
        # bind/listen permissions. No claim that this occurred in the product.
        def tcp_view(routes):
            return replace(REPEAT, rows=tuple(r for r in ROWS if r.endpoint in routes))

        original = {port: modem for modem, port in PAIRS}
        for left, right in combinations(original, 2):
            actual = original.copy()
            actual[left], actual[right] = actual[right], actual[left]
            self.assertNotEqual(actual, original)
            self.assertEqual(tcp_view(original), tcp_view(actual))
            self.assertEqual(observed(BEFORE, MAIN_TICK, FIRST, tcp_view(actual)), APPEARED)


if __name__ == "__main__":
    unittest.main()
