"""Replay candidate networks and unmodified native macro text, with synthetic I/O.

No drive, serial line, RUN output, hardware timing or full-scan emulation.
Use the same three arguments as prepare_oshsky_manual_readback.py.
"""
from copy import deepcopy
from pathlib import Path
import sys

from audit_oshsky_r1m import checked, indexed, short
from build_cascade_r10 import w
from build_oshsky_cascade_r3 import u16
from build_oshsky_selective_hmi import record
from prepare_oshsky_frequency_notice import HOME, LABELS, TEXT
from prepare_oshsky_manual_readback import CANDIDATE, NAME, PANEL, TAG, build_hmi, build_plc, compact
from test_oshsky_r1q_protection import Bench, GATES, boundaries, transitions
from validate_oshsky_home_manual import group, manual_io_rungs
from validate_oshsky_manual_reasons import frame, permission_names, prepared, run_macro


def selected(codes):
    names = permission_names() | manual_io_rungs()
    names.update(f'70.{j}' for j in (*range(14, 21), 32))
    names.update(f'65.M{j}' for j in range(104, 117))
    names.update(f'65.M122{x}' for x in 'ABCD')
    names.update(f'65.M{j}' for j in (120, 121, 122, 163, 164))
    names.update(f'65.F{j}' for j in (16, 26, 27, 28, 29, 30, 31))
    names.update(f'65.CMD{j:03}' for j in (*range(12, 20), *range(36, 44), *range(60, 63), *range(66, 74)))
    for i in range(4):
        names.update(f'65.M{j+7*i:03}' for j in (50, 51, 53))
        names.update(f'65.M{j+10*i}' for j in (123, 124, 126, 129, 132))
        names.add(f'65.M{171+5*i}')
        names.update(f'65.T{j+9*i:03}' for j in (1, 2, 4, 5))
    names.update(short(k) for k in codes if k.startswith(('65.CMR','95.SMR'))
                 or '_COMM_OK_' in k or '_COMM_TIMEOUT_RESET' in k)
    result = [(short(k), v) for k, v in codes.items() if short(k) in names]
    assert {name for name, _ in result} == names
    return result


class Cycle:
    """Evaluate selected networks in native order. Timers and I/O completion are inputs."""
    def __init__(self, logic):
        self.logic = logic
        self.cpu = prepared(R101=50, M964=1, R2110=300, R2509=27401)
        # The saved mismatch rung has an extra 8FEF conductor on its
        # error branch. Model propagation and separately test no propagation.
        self.cpu.set(M2015=1)
        self.prev = {}
        for i in range(4):
            self.cpu.set(**{f'M{1748+i}': 1, f'R{2420+i}': 350, f'R{2802+8*i}': 350,
                            f'R{2510+i}': 1})
        self.step()
        assert group(self.cpu, 'M', 1530) == (1,)*4

    def step(self, **inputs):
        m = self.cpu
        m.set(**dict(dict(M816=0, M602=0, M601=0, M815=0, M819=0, M1602=0, M809=0,
                          M801=0, M804=0, M803=0, R2508=m.value('R2508')+1), **inputs))
        for name, raw in self.logic:
            if raw.startswith(w(0xe000)):
                src = m.contact(int.from_bytes(raw[2:4], 'big') & 4095)
                assert src[0] == 'M' and src[1] in (*range(380,384), 816, *range(1740,1744))
                level = m.bits.get(src, False)
                m.bits[src] = level and not self.prev.get(src, False)
                self.prev[src] = level
                m.execute(raw[2:])
                m.bits[src] = level
            else:
                m.execute(raw)
        assert m.value('R2388') == TAG
        return group(m, 'Y', 1)

    def response(self, i, value, **inputs):
        # F26..F31 consume the synthetic FC03 completion and compute the
        # delta, terminal success/error, unit, and manual completion path.
        n = i+1
        return self.step(**dict(dict(M1602=1, M801=1, M809=1, M816=1, R2405=40,
                                     R2403=n, R2404=350, D292=n, D293=350, D282=value), **inputs))

    def poll(self, i, value, **inputs):
        return self.step(M602=1, D301=256*(i+1)+3, D300=i,
                         **{f'R{2802+8*i}': value}, **inputs)

    def press(self, i):
        return self.step(**{f'M{380+i}': 1})

    def ready(self, i):
        return self.cpu.value(f'M{1530+i}')

    def report(self):
        m = self.cpu
        return frame(m)+[m.value(f'R{j}') for j in range(2384,2394)]


OFF = (0,)*4


def only(i):
    return tuple(int(j == i) for j in range(4))


def qualified(logic, i, actual=450):
    run = Cycle(logic)
    # Begin with a different accepted reference. Edit only the requested
    # value and prove that the native manual path asks for a transfer.
    assert run.step(**{f'R{2180+i}': actual, f'R{2190+i}': actual,
                       f'R{2420+i}': actual, f'R{2802+8*i}': actual}) == OFF
    assert run.step(**{f'R{2180+i}': 350}) == OFF
    assert run.cpu.value(f'M{1644+i}') and not run.ready(i)
    assert run.response(i, actual) == OFF
    assert run.cpu.value('D287') == 4 and not run.ready(i)
    assert run.poll(i, actual) == OFF and not run.ready(i)
    assert run.step() == OFF and run.ready(i)
    assert run.cpu.value(f'R{2380+i}') == 9
    assert run.cpu.value(f'R{2420+i}') == actual
    assert run.cpu.value(f'R{2394+i}') == 1
    assert not run.cpu.value(f'M{1620+i}')  # No fictitious normal ACK.
    return run


def check_sequences(logic):
    rows = []
    for i in range(4):
        channel, start = only(i), f'M{380+i}'
        live = qualified(logic, i)
        rows.extend([live.report(), live.report()])
        assert live.press(i) == channel and live.step() == channel
        rows.append(live.report())
        assert live.cpu.value(f'R{2380+i}') == 9
        assert live.step(**{f'M{384+i}': 1}) == OFF
        assert live.step() == OFF

        # Without a sampled edge, an input appearing later in the scan
        # must not set a RUN latch even with all other permits healthy.
        late = qualified(logic, i)
        late.cpu.set(**{start: 1})
        late.cpu.execute(next(code for key, code in logic if key == f'70.{10+i}'))
        assert not late.cpu.value(f'M{360+i}')

        # Successful, in-range FC03 with a different value, confirmed in a
        # new own poll. Test the actual tolerance and both signed boundaries.
        for hz in (0, 1, 99, 100, 101, 348, 349, 350, 351, 352, 449, 500, 501, 32768, 65535):
            m = Cycle(logic)
            m.cpu.set(**{f'M{1620+i}': 0, f'R{2190+i}': 32768, f'R{2420+i}': 32768})
            assert m.response(i, hz) == OFF
            assert m.poll(i, hz) == OFF and m.step() == OFF
            normal = abs(hz-350) <= 1
            valid = 100 <= hz <= 500
            assert bool(m.ready(i)) == valid, (i, hz)
            assert bool(m.cpu.value(f'M{1512+i}')) == (valid and not normal)
            assert m.press(i) == (channel if valid else OFF)
            assert m.step() == (channel if valid else OFF)
        # A valid-looking old cache, another unit or disagreement cannot
        # substitute for a new confirmation. Do not park an early press.
        m = Cycle(logic)
        m.cpu.set(**{f'R{2802+8*i}': 450})
        assert m.response(i, 450) == OFF
        assert m.press(i) == OFF and not m.ready(i)
        assert m.poll((i+1) % 4, 450) == OFF and m.step() == OFF and not m.ready(i)
        assert m.poll(i, 440) == OFF and m.step() == OFF and not m.ready(i)
        assert m.poll(i, 450) == OFF
        for _ in range(4):
            assert m.press(i) == OFF and m.ready(i)
        assert m.step() == OFF and m.press(i) == channel
        assert m.poll(i, 440) == OFF
        assert m.step() == OFF and m.poll(i, 450) == OFF and m.step() == OFF

        # FC03 exception, wrong tag, timeout, missing terminal error, and
        # an aborted job. None should grant an alternate reference.
        for invalid in (dict(M815=1), dict(D292=(i+1)%4+1), dict(D293=349),
                        dict(T91=1), dict(M819=1), dict(M801=0), dict(M2015=0)):
            m = Cycle(logic)
            m.cpu.set(**{f'M{1620+i}': 0})
            assert m.response(i, 450, **invalid) == OFF
            assert not m.cpu.value('M1510'), (i, invalid)
            assert m.poll(i, 450) == OFF and m.step() == OFF
            assert not m.ready(i) and m.press(i) == OFF
        for error in (1, 2, 3, 4, 5, 6, 90, 100):
            m = Cycle(logic)
            # No dedicated completion, even if an old code 4 is still visible.
            assert m.step(M1602=1, R2405=40, R2403=i+1, M801=1, M804=1,
                          D287=error, D282=450, D292=i+1, D293=350) == OFF
            assert m.poll(i, 450) == OFF and m.step() == OFF
            assert not m.ready(i) and m.press(i) == OFF, (i, error)
        for alternative in (False, True):
            before = qualified(logic, i) if alternative else Cycle(logic)
            # A pending remote confirmation cannot use the local warning path.
            remote = dict(R3643=1, R3644=11+i, R3641=9, R3645=9)
            rmt = deepcopy(before)
            assert rmt.step(**remote) == (OFF if alternative else channel)
            assert rmt.cpu.value('R3643') == (6 if alternative else 5)
            for fail in ({f'T{62+i}': 1}, dict(M601=1, M602=1, D301=256*(i+1)+3)):
                m = deepcopy(before)
                assert m.press(i) == channel and m.step() == channel
                assert m.step(**fail, **remote, **{start: 1}) == OFF
                assert not m.cpu.value(f'M{610+i}') and not m.ready(i)
                assert not any(group(m.cpu, 'M', 360)) and m.cpu.value('R3643') == 6
                assert m.poll(i, 450, **{f'T{62+i}': 0, start: 1}) == OFF
                assert not m.cpu.value(f'M{710+i}') and not m.ready(i)
                # Model subsequent operator re-preparation, confirmed source
                # and transfer. A continuously asserted Start is still old.
                assert m.step(**{f'M{710+i}': 1, f'M{1660+i}': 1, start: 1}) == OFF
                assert m.response(i, 450 if alternative else 350, **{start: 1, f'M{1660+i}': 0}) == OFF
                assert m.poll(i, 450 if alternative else 350, **{start: 1}) == OFF
                for _ in range(4):
                    assert m.press(i) == OFF and m.ready(i)
                assert m.step() == OFF and m.press(i) == channel
            # The guards apply both to the start edge and the running latch.
            for failure in (dict(X5=0), dict(X6=0), dict(X7=0), dict(X8=1), dict(X9=0),
                            dict(R101=1200), dict(M311=1), dict(M696=1, D251=i+1), dict(M1924=1),
                            {f'X{i+1}': 0}, {f'M{384+i}': 1}, {f'M{710+i}': 0},
                            {f'D{260+i}': 6}, {f'D{3601+i}': 1}, {f'M{610+i}': 0}):
                m = deepcopy(before)
                assert m.step(**failure, **{start: 1}) == OFF, (i, failure, 'start')
                m = deepcopy(before)
                assert m.press(i) == channel
                assert m.step(**failure) == OFF, (i, failure, 'running')
        for change in ({f'R{2180+i}': 340}, {f'M{1748+i}': 0}, {f'R{2802+8*i}': 0}):
            m = qualified(logic, i)
            assert m.press(i) == channel
            assert m.step(**change) == OFF and not m.ready(i)
        m = qualified(logic, i)
        assert m.press(i) == channel
        for j in range(4):
            if j != i:
                assert m.step(**{f'M{610+j}': 0}) == channel
    return rows


def simultaneous_losses(logic):
    # All four drives in the test share the serial worker, but a reply
    # for one drive must never be accepted on behalf of another.
    all_ready = Cycle(logic)
    for i in range(4):
        all_ready.response(i, 410+10*i)
        all_ready.poll(i, 410+10*i)
        all_ready.step()
    assert group(all_ready.cpu, 'M', 1512) == (1,)*4
    count = 0
    for active in range(1, 16):
        running = deepcopy(all_ready)
        initial = tuple((active >> i) & 1 for i in range(4))
        assert running.step(**{f'M{380+i}': v for i, v in enumerate(initial)}) == initial
        assert running.step() == initial
        for loss in range(1, 16):
            m = deepcopy(running)
            remain = tuple(((active & ~loss) >> i) & 1 for i in range(4))
            assert m.step(**{f'T{62+i}': (loss >> i) & 1 for i in range(4)}) == remain
            assert m.step(**{f'T{62+i}': 0 for i in range(4)}) == remain
            for i in range(4):
                if (loss >> i) & 1:
                    assert m.poll(i, 410+10*i) == remain
            assert m.step() == remain
            count += 1
    print(count, 'simultaneous drive/link combinations passed')


def check_compacted(before, after):
    # Compare the old triples of actions to the joined conditions in the
    # delivered program for every completion target and prior latch state.
    joins, tails = compact(before)
    keys = list(before)
    count = 0
    for key in joins:
        k = keys.index(key)
        old = keys[k:k+3]
        assert all(t in tails and t not in after for t in old[1:])
        for address in range(6):
            for mask in range(32):
                x = prepared(R2403=address, M1600=mask & 1, M1638=(mask >> 1) & 1,
                             M1639=(mask >> 2) & 1)
                for i in range(4):
                    x.set(**{f'M{1620+i}': (mask >> 3) & 1, f'M{1624+i}': (mask >> 4) & 1,
                             f'R{2390+i}': 100})
                y = deepcopy(x)
                for name in old:
                    x.execute(before[name])
                y.execute(after[key])
                assert (x.bits, x.regs) == (y.bits, y.regs)
                count += 1
    print(count, 'compacted condition comparisons')


def panel_check(codes, base, hmi, live_rows):
    assert hmi.count('OshManState#Batch 16-Bit Unsigned Int#28#R#R#2380#'.encode('utf-16-be')) == 1
    for i in range(4):
        for page, numbers in ((1, (40065, 40066)), (7, (9028, 9032, 9036))):
            for first in numbers:
                obj = f'BB{first+i*(33 if page == 1 else 28)}'
                assert record(base, page, obj)[1] == record(hmi, page, obj)[1]
        for kind, n in (('NE',9018), ('ND',9022), ('MD',9024)):
            obj = f'{kind}{n+28*i}'
            assert record(base, 7, obj)[1] == record(hmi, 7, obj)[1]
        for page, num, labels in ((1, 40056+33*i, HOME), (7, 9012+28*i, LABELS)):
            contents = record(hmi, page, f'MD{num}')[-1]
            messages = labels + TEXT + ('ПЧ не принял задание!', 'Повторите подготовку')
            assert contents[82+7*len(messages)::3] == [s for s in messages for _ in range(5)]
    rows, expected = [], []
    for i in range(4):
        m = qualified(codes, i)
        def capture(item):
            rows.append(m.report())
            expected.append((i, item))
        capture(9)
        assert m.press(i) == only(i)
        capture(9)
        assert m.step(**{f'T{62+i}': 1}) == OFF
        capture('lost')
        assert m.poll(i, 450, **{f'T{62+i}': 0}) == OFF
        capture(10)
        m = Cycle(codes)
        m.response(i, 450)
        capture(3)
        m = Cycle(codes)
        m.response(i, 450, M815=1)
        capture(2)
        m = Cycle(codes)
        m.press(i)
        m.step(**{f'R{2180+i}': 400, f'R{2500+i}': 350, f'R{2510+i}': 2})
        capture(8)
    rows += live_rows
    expected += [(j//3, 9) for j in range(len(live_rows))]
    # Warm up once. Replace the tag or remove the panel link, and ensure
    # the local labels do not offer normal acceptance or use stale data.
    bad_version = list(rows[0])
    bad_version[-6] = 0
    no_link = list(rows[0])
    no_link[0] = 0
    rows = [rows[0], *rows, bad_version, no_link]
    baseline = run_macro(base, [r[:-10] for r in rows], home=True)
    got = run_macro(hmi, rows, home=True, readback=True)
    for j, ((_, other), (_, native)) in enumerate(zip(baseline, got)):
        assert other == native, j
    assert got[0][0] == got[-1][0] == [0]*8
    assert got[-2][0] == baseline[-2][0] and got[-2][0][0] != 6
    for (i, code), (states, _) in zip(expected, got[1:-2], strict=True):
        want = (3,3) if code == 'lost' else (len(LABELS)+code, len(HOME)+code)
        assert (states[i],states[i+4]) == want, (i, code, states)
    print(len(rows), 'panel frames, 20 buttons and 12 frequency objects unchanged')


def verify(base, panel, folder):
    old = checked(base, CANDIDATE)
    hmi = checked(panel, PANEL)
    raw = (folder / f'{NAME}.pdw').read_bytes()
    skm = (folder / f'{NAME}.skm').read_bytes()
    assert raw == build_plc(old, hmi) and skm == build_hmi(hmi)
    before, a = indexed(old)
    part, b = indexed(raw)
    assert part['payload'] == before['payload']
    assert u16(part['image'], 264) > 0
    for key, code in a.items():
        if not key.startswith(('65.M', '70.', '95.M', '65.CMD')):
            assert code == b[key], key
    check_compacted(a, b)
    logic = selected(b)
    rows = check_sequences(logic)
    simultaneous_losses(logic)
    print(len(logic), 'networks, four channels, local starts, drive faults, link recovery and stop guards passed')
    panel_check(logic, hmi, skm, rows)
    bench = Bench(raw)
    names = {list(a)[n] for n in GATES}
    bench.gates = tuple(body for k, body in b.items() if k in names
                        or k.startswith('65.CMR') and not body.startswith(w(0xe000)))
    assert names <= b.keys()
    for i in range(8):
        bench.tick(i, i, received=(350+i-4,) if i >= 4 else None)
    assert transitions(bench) == 600
    boundaries(bench)
    assert not bench.transmissions
    print('600 mode/group/loss transitions, watchdog boundaries passed')


if __name__ == '__main__':
    if not __debug__ or len(sys.argv) != 4:
        raise SystemExit(__doc__)
    verify(*map(Path, sys.argv[1:]))
