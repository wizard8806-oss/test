"""Offline comparison of complete Oshsky FC03 replies. Never opens a socket."""
import argparse
import json
from collections import Counter
from math import isfinite


def interval(old, new):
    """Tuples of reception seconds, PLC clock, successful sample clock, sequence."""
    t, hb, stamp, seq = old
    u, now, last, number = new
    elapsed = u - t
    step = (now - hb) % 65536
    if not seq or not number:
        return 'no_baseline', None
    if not 0 < elapsed <= 15 or abs(step - elapsed) > 2:
        return 'gap_or_reset', None
    if step == 0:
        return 'clock_static', None
    if seq == number:
        return ('unchanged' if last == stamp else 'inconsistent'), None
    if number != seq % 65535 + 1:
        return 'skipped_or_reset', None
    delta = (last - stamp) % 65536
    if delta > step + (hb - stamp) % 65536 or (now - last) % 65536 > step:
        return 'inconsistent', None
    return 'adjacent', delta


def analyze(rows):
    clocks = {}
    previous = {}
    paired = {}
    stats = [Counter() for _ in range(4)]
    gaps = Counter()

    def end_stream():
        clocks.clear()
        previous.clear()
        paired.clear()

    for row in rows:
        kind = row.get('kind')
        if kind in ('header', 'summary'):
            # Different files can reuse elapsed times and cycle numbers.
            end_stream()
            continue
        if kind != 'response':
            continue
        addr = row.get('address')
        success = row.get('ok') is True
        if not success:
            # The collector closes the stream after any failed request.
            end_stream()
        if addr not in (2500, 3610):
            continue
        w = row.get('words')
        t = row.get('response_elapsed')
        main = addr == 2500
        if (not success or not isinstance(w, list) or len(w) != (14 if main else 18)
                or type(t) not in (float, int) or not isfinite(t) or t < 0
                or type(row.get('cycle')) is not int
                or any(type(x) != int or not 0 <= x <= 65535 for x in w)
                or (w[9] != 27401 if main else w[0] != 27428)):
            gaps[f'bad_{addr}'] += 1
            end_stream()
            continue
        if addr in clocks and t <= clocks[addr]:
            gaps['clock_breaks'] += 1
            end_stream()
        if addr in clocks:
            dt = t - clocks[addr]
            gaps[f'max_{addr}'] = max(gaps[f'max_{addr}'], round(dt, 3))
            for limit in (1.6, 15):
                gaps[f'over_{limit}_{addr}'] += int(dt > limit)
        clocks[addr] = t
        gaps[f'n_{addr}'] += 1
        if main:
            paired[row['cycle']] = t, w
            for i, s in enumerate(stats):
                s[f'Q{w[10+i]}'] += 1
                if w[10+i] in (1, 2):
                    s[f'raw_{w[i]}_{w[4+i]}'] += 1
            continue
        pair = paired.pop(row['cycle'], None)
        if pair:
            skew = t - pair[0]
            gaps['pairs'] += 1
            gaps['max_skew'] = max(gaps['max_skew'], round(abs(skew), 3))
            gaps['hb_different'] += int(pair[1][8] != w[1])
        for i, s in enumerate(stats):
            s[f'faultQ{w[6+i]}'] += 1
            # r1l also requires a nonzero number of the drive's own sample.
            confirmed = w[6+i] == 1 and w[14+i] != 0
            if confirmed:
                s[f'code_{w[2+i]}'] += 1
            elif w[6+i] == 1:
                s['missing_sequence'] += 1
            if pair:
                s['Q_disagreement'] += int((pair[1][10+i] in (1, 2)) != confirmed)
            new = t, w[1], w[10+i], w[14+i]
            if i in previous:
                status, ticks = interval(previous[i], new)
                s[status] += 1
                if ticks is not None:
                    s[f'ticks_{ticks}'] += 1
            previous[i] = new
    return dict(reception=gaps, drives=stats)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trace')
    with open(parser.parse_args().trace, encoding='utf-8-sig') as stream:
        print(json.dumps(analyze(map(json.loads, stream)), indent=2))
