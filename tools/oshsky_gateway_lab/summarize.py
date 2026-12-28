"""Check the recorded Gateway series and the isolated retry period comparison."""
import csv
from itertools import product
from math import isfinite
from pathlib import Path
from statistics import median

FILE = Path(__file__).resolve().parents[2] / 'docs/reports/oshsky-gateway-modes-20261228.csv'
PERIODS_FILE = FILE.with_name('oshsky-retry-comparison-20261228.csv')
SCOPE_FILE = FILE.with_name('oshsky-gateway-scope-20261228.csv')
CASES = ('held', 'free', 'down', 'fin', 'late', 'latefree')
REPEATS = {'isolated': 3, 'memory': 1}


def check(row, period=10000):
    case, mode = row['scenario'], int(row['mode'])
    busy = case in ('held', 'down')
    # The test releases the client before the first retry at or after 115 s.
    before_release = (115000 - 1) // period
    rejected = (before_release if busy else int(case == 'late')) if mode == 0 else 0
    lost = before_release if case == 'down' and mode == 1 else 0
    assert int(row['rejections']) == rejected
    assert int(row['replaced']) == int(mode and (busy or case == 'late'))
    assert int(row['forwarded_without_answer']) == lost

    first, sent, fresh = (float(row[k]) for k in
                          ('first_forward_ms', 'successful_forward_ms', 'fresh_received_ms'))
    assert all(map(isfinite, (first, sent, fresh)))
    assert first <= sent < fresh
    # Timing bounds check the recorded tests only. They do not apply to field data.
    assert 0 <= first - (1 + rejected) * period < 500
    assert 0 <= sent - (1 + rejected + lost) * period < 500
    assert 269 <= fresh - sent < 600
    if case.startswith('late'):
        assert row['late_recipient'] == ('old' if mode == 0 and case == 'late' else 'new')
        assert 150 <= float(row['late_injected_ms']) - period < 250
    else:
        assert not row['late_recipient'] and not row['late_injected_ms']


def report(path=FILE):
    if not __debug__:
        raise ValueError('Assertions must be enabled')
    expected = {(batch, name, case, mode, trial)
                for batch, name, case, mode in product((1, 2), REPEATS, CASES, (0, 1))
                for trial in range(1, 1 + REPEATS[name])}
    with path.open(encoding='utf-8', newline='') as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        key = (int(row['batch']), row['transport'], row['scenario'],
               int(row['mode']), int(row['trial']))
        expected.remove(key)
        check(row)
    assert not expected
    print(f'{len(rows)} tests verified')
    for transport, case in product(REPEATS, CASES):
        group = [row for row in rows if (row['transport'], row['scenario']) == (transport, case)]
        print(transport, case, *(f'{median(float(r["fresh_received_ms"]) for r in group if r["mode"] == m)/1000:.3f}'
                                 for m in ('0', '1')))


def retry_report(path=PERIODS_FILE):
    if not __debug__:
        raise ValueError('Assertions must be enabled')
    expected = set(product((10000, 3000, 1000), ('free', 'held', 'down', 'late', 'latefree'), (0, 1)))
    with path.open(encoding='utf-8', newline='') as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        period = int(row['period_ms'])
        expected.remove((period, row['scenario'], int(row['mode'])))
        check(row, period)
    assert not expected
    print(f'{len(rows)} retry tests verified')


def scope_report(path=SCOPE_FILE):
    """Check each route before, during and after the common policy change."""
    if not __debug__:
        raise ValueError('Assertions must be enabled')
    expected = set(product((10, 3), (0, 1), (1, 2, 3), (1, 2, 3), (1, 2)))
    with path.open(encoding='utf-8', newline='') as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        key = tuple(int(row[k]) for k in ('repeat_s', 'initial_mode', 'run', 'phase', 'route'))
        expected.remove(key)
        period, initial, _, phase, _ = key
        mode = 1 - initial if phase == 2 else initial
        assert int(row['active_mode']) == mode
        assert row['kept'] == row['delayed_recipient'] == ('new' if mode else 'old')
        assert row['control'] == 'ok'
        assert 0 <= float(row['observed_ms']) - period * 1000 < 200
    assert not expected
    print(f'{len(rows)} two-route attempts verified')


if __name__ == '__main__':
    report()
    retry_report()
    scope_report()
