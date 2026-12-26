"""Build a separate offline manual-control candidate from r1q and Manual Status.

No port, PLC or panel I/O. A refused reference is usable locally only on two
positive reads of the actual target. An error, timeout or stale cache is not a read.
"""
import argparse
from hashlib import sha256
from pathlib import Path
import re

from audit_oshsky_r1m import (aligned_mentions, checked, dependencies, group_report,
                              indexed, opc_words, short)
from audit_oshsky_remote_writers import bus_audit, master_tables
from build_cascade_r10 import bit, cmp, d, mov, r, w
from build_oshsky_cascade_r3 import assemble, network_inventory, u16
from build_oshsky_without_cl50 import remove_reviewed_networks
from prepare_oshsky_frequency_notice import PANEL, TEXT, build_panel
from prepare_oshsky_r1n import selection
from prepare_oshsky_r1q import CANDIDATE

NAME = 'Oshsky_Manual_Readback_OFFLINE'
TAG = 27632
NEW = {f'R{n}' for n in range(2384, 2389)} | {f'M{n}' for n in (1509, 1510, *range(1512, 1520))}


def review(raw, panel):
    if sha256(raw).hexdigest() != CANDIDATE or sha256(panel).hexdigest() != PANEL:
        raise ValueError('Require saved r1q and Manual Status')
    part, codes = indexed(raw)
    tables = master_tables(part['records'])
    if tables['R6000'] != [[1, 1, 1, 13, 282, 4, 4099]]:
        raise ValueError('Unexpected target feedback descriptor')
    snapshots = [x for x in tables['R5000'] if x[2] == 7 and x[-1] == 4097]
    if snapshots != [[1+i, 1, 7, 12, 2800+8*i, 4, 4097] for i in range(4)]:
        raise ValueError('Expected four U0-00..06 poll rows')
    bus = bus_audit(codes, part['records'], include_sources=True)
    readers, writers = dependencies(codes, bus)
    tokens = {m[0].decode('utf-16-be') for m in re.finditer(
        rb'(?<!\x00[A-Za-z0-9_])\x00[MRDTXY](?:\x00[0-9]){1,5}(?!\x00[0-9])', panel)}
    for offset in (0, 1):
        text = panel[offset:].decode('utf-16-be', errors='ignore')
        for size, start in re.findall(r'#Batch 16-Bit Unsigned Int#(\d+)#R#R#(\d+)#', text):
            tokens.update(f'R{int(start)+i}' for i in range(int(size)//2))
    opc = opc_words()
    if (NEW.intersection(readers) or NEW.intersection(writers) or NEW.intersection(tokens)
            or NEW.intersection(opc) or aligned_mentions(codes, set(), NEW)
            or any(x.encode() in raw for x in NEW)):
        raise ValueError('Manual confirmation storage is not private')
    # Reuse the exact r1n review against this PLC and panel, never a range of labels.
    groups = group_report(codes, {}, readers, writers, tokens, opc)
    retired = selection(codes, {'groups': groups})
    return codes, bus, {k: v for k, v in retired.items() if not k.startswith('96.')}


def compact(codes):
    # The saved F10/F27 workers already use SET, RST and MOV under one
    # condition. Only join contiguous, identical, side-effect-free tests.
    keys = list(codes)
    tails, joined = {}, {}
    for i in range(4):
        for ok in (True, False):
            n = (126 if ok else 129) + 10*i
            pos, = [j for j, k in enumerate(keys) if short(k) == f'65.M{n}']
            group = keys[pos:pos+3]
            prefix = bit('ORG', 1638 if ok else 1639) + cmp('AND', '=', r(2403), i+1)
            if ok:
                prefix += bit('AND', 1600)
            actions = (bit('SET', (1620 if ok else 1624)+i),
                       bit('RST', (1624 if ok else 1620)+i), mov(r(2390+i), 0 if ok else 90))
            for j, k in enumerate(group):
                if short(k) != f'65.M{n+j}' or codes[k] != prefix + actions[j]:
                    raise ValueError('Unexpected store or error sequence')
            joined[group[0]] = prefix + b''.join(actions)
            tails.update({k: codes[k] for k in group[1:]})
    return joined, tails


def plan(codes):
    edits, before = {}, {}
    def key(name):
        k, = [k for k in codes if short(k) == name]
        return k

    def add(anchor, name, body):
        items = before.setdefault(key(anchor), [])
        index = sum(map(len, before.values())) + 1
        prefix = '95.SMR' if anchor.startswith('95.') else '65.CMR'
        items.append((f'{prefix}{index:03} | {name}', body))

    def replace(label, old, new):
        k = key(label)
        if codes[k].count(old) != 1:
            raise ValueError('Unexpected anchor ' + label)
        edits[k] = codes[k].replace(old, new)

    # The read-done pulse is generated on a completed FC03. This path must
    # never be satisfied by a latched code 4, a response from another job,
    # a Modbus exception or the expiry of the manual deadline.
    add('65.M163', 'MAN_REPLY_CURRENT',
        bit('ORG', 1639) + bit('AND', 1600) + bit('AND', 817) + bit('ANDN', 815)
        + bit('AND', 823) + bit('ANDN', 819) + bit('AND', 801) + bit('AND', 804)
        + bit('ANDN', 809) + w(0x9200+91) + cmp('AND', '=', d(287), 4) + bit('OUT', 1509))
    add('65.M163', 'MAN_REPLY_IN_RANGE',
        bit('ORG', 1509) + cmp('AND', '=', d(292), r(2403), False)
        + cmp('AND', '=', d(293), r(2404), False)
        + cmp('AND', '>', d(282), 99) + cmp('AND', '<', d(282), 501) + bit('OUT', 1510))
    for i in range(4):
        pump = i+1
        held = 1512+i
        request, snapshot, actual = r(2180+i), r(2384+i), r(2420+i)
        gate = f'65.M{167+5*i}'
        # Invalidate by session, channel, fault kind and edit. Zero cannot
        # match a valid request. The readback is only a display until a
        # different transaction, the drive's own seven-word poll, agrees.
        add(gate, f'MAN_FORGET_{pump}',
            bit('ORGN', 1600) + bit('ORN', 1614+i) + bit('ORN', 610+i)
            + bit('ORN', 1624+i) + bit('ORN', 1748+i) + cmp('OR', '<>', r(2390+i), 4)
            + cmp('OR', '<>', snapshot, request, False) + mov(snapshot, 0))
        add(gate, f'MAN_VERIFY_{pump}',
            bit('ORG', 1744+i) + bit('OR', held) + bit('AND', 1748+i) + bit('AND', 1610+i)
            + cmp('AND', '>', snapshot, 99)
            + cmp('AND', '=', actual, r(2802+8*i), False) + bit('OUT', held))
        # Deliberately after the check. A cached status cannot qualify a new job.
        add(gate, f'MAN_REMEMBER_{pump}',
            bit('ORG', 1510) + cmp('AND', '=', r(2403), pump)
            + mov(snapshot, r(2404), False) + mov(actual, d(282), False))

        # Both alternatives still go through the shared hardware, mode,
        # link, target validity, source and individual fault/stop checks.
        old = codes[key(gate)]
        valid = bit('AND', 1620+i) + bit('ANDN', 1624+i)
        if old[:2] != bit('ORG', 1600) or old.count(valid) != 1:
            raise ValueError('Unexpected manual permit')
        replace(gate, old, bit('ORG', 1620+i) + bit('ANDN', 1624+i) + bit('OR', held)
                + bit('AND', 1600) + old[2:].replace(valid, b''))
        replace(f'65.M{168+5*i}',
                bit('ORG', 1630+i) + bit('AND', 1610+i) + cmp('AND', '=', r(2190+i), request, False),
                cmp('ORG', '=', r(2190+i), request, False) + bit('OR', held)
                + bit('AND', 1630+i) + bit('AND', 1610+i))
        # A rising input must have been enabled on the prior and current scans.
        drop = f'65.M{169+5*i}'
        add(drop, f'MAN_PRESS_EDGE_{pump}', w(0xe000) + bit('ORG', 380+i) + bit('OUT', 1516+i))
        # Keep the native reject/clear unmodified. Bind the edge again at
        # consumption so a panel write later in the scan cannot bypass it.
        replace(f'70.{10+i}', bit('ORG', 380+i),
                bit('ORG', 380+i) + bit('AND', 1516+i)
                + bit('AND', 1530+i) + bit('AND', 1634+i))
        # Check both a pending remote request and its final dispatch. A
        # new request and a confirmation can arrive in the same scan.
        ordinary = bit('AND', 1634+i) + bit('AND', 1530+i) + bit('ANDN', held)
        replace(f'65.CMD{36+2*i:03}', bit('OUT', 1908), ordinary + bit('OUT', 1908))
        replace(f'65.CMD{66+2*i:03}', bit('AND', 200+i), bit('AND', 200+i) + ordinary)

        # A latched frequency incident must not obscure a current loss.
        replace(f'95.M{12+12*i:03}', bit('AND', 1614+i),
                bit('AND', 1614+i) + bit('AND', 610+i))
        replace(f'95.M{15+12*i:03}', bit('AND', 1624+i),
                bit('AND', 1624+i) + bit('AND', 610+i))
        # A distinct status avoids a normal 'accepted' caption. Keep
        # the original error record and the alarm/stop chains intact.
        # Outside a mismatch session this word may also carry the old
        # pending indication (7), disjoint from all allowed targets.
        add(f'95.M{16+12*i:03}', f'MAN_PENDING_{pump}',
            bit('ORG', 1644+i) + bit('ANDN', 1624+i) + mov(snapshot, 7))
        add(f'95.M{16+12*i:03}', f'MAN_OTHER_HZ_{pump}',
            bit('ORG', 1634+i) + bit('OR', pump, 'Y') + bit('AND', held) + mov(r(2380+i), 9))
        replace(f'95.M{17+12*i:03}', bit('ORG', 1620+i),
                bit('ORG', 1620+i) + bit('OR', held))
    add('95.M006', 'MAN_READBACK_FORMAT', bit('ORG', 2008) + mov(r(2388), TAG))
    return edits, before


def build_plc(raw, panel):
    source, original_bus, retired = review(raw, panel)
    joined, tails = compact(source)
    removed = {**retired, **tails}
    smaller, _ = remove_reviewed_networks(raw, removed)
    _, rem = indexed(smaller)
    edits, before = plan(rem)
    edits.update(joined)
    output, _, _, _ = assemble(smaller, *network_inventory(smaller), edits, before)
    part, actual = indexed(output)
    expected = []
    for k, v in source.items():
        if k not in removed:
            expected.extend((label.split(' | ')[0], code) for label, code in before.get(k, ()))
            expected.append((k, edits.get(k, v)))
    if list(actual.items()) != expected or u16(part['image'], 264) < 1:
        raise ValueError('Network order or memory differs')
    final_bus = bus_audit(actual, part['records'], include_sources=True)
    if original_bus != final_bus or final_bus['unresolvedPointers']:
        raise ValueError('Changed bus workers or descriptors')
    _, writers = dependencies(actual, final_bus)
    _, original = dependencies(source, original_bus)
    for addr, owners in writers.items():
        extra = owners - original.get(addr, set()) - joined.keys()
        if not extra or addr in NEW:
            continue
        if addr not in {f'R{n+i}' for n in (2380, 2420) for i in range(4)}:
            raise ValueError('Unexpected new writer for ' + addr)
    if NEW - writers.keys() or NEW.intersection(opc_words()):
        raise ValueError('Private words not accounted for')
    return output


def build_hmi(panel):
    helper = Path(__file__).resolve().parents[1] / 'assets/hmi/oshsky-cascade-r3/oshsky_manual_readback.c'
    return build_panel(panel, tag=TAG, words=14, helper=helper, warnings=TEXT+('ПЧ не принял задание!', 'Повторите подготовку'))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('plc', 'panel', 'destination'):
        cli.add_argument(name, type=Path)
    args = cli.parse_args()
    panel = checked(args.panel, PANEL)
    result = {'pdw': build_plc(checked(args.plc, CANDIDATE), panel), 'skm': build_hmi(panel)}
    args.destination.mkdir()
    for ext, raw in result.items():
        path = args.destination / f'{NAME}.{ext}'
        with path.open('xb') as out:
            out.write(raw)
        if path.read_bytes() != raw:
            raise ValueError('Output readback differs')
        print(ext, len(raw), sha256(raw).hexdigest())
    part, codes = indexed(result['pdw'])
    print(len(codes), 'networks,', u16(part['image'], 264), 'words free')


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Run without -O')
    main()
