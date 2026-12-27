"""Offline timing comparison and optional isolated guest FC03 response fixture.

No OPC access, credentials, writes to files or outbound connections. No profile
is opened. The listener exists only on explicit request. Use in an isolated guest
with a single read-only laboratory profile, never alongside an operational gateway.
"""
import argparse
from itertools import pairwise
import select
import socket
import struct
from time import monotonic

from timing import EVENTS, KUT, PORTIONS, cycle_map, positions


def scenario(seconds):
    """Only a sensitivity calculation. Do not infer the driver's timer from this."""
    if seconds not in (1, 2, 3, 5, 10):
        raise ValueError("Unknown trial")
    intervals = [(b - a, sum(a < event[0] < event[-1] < b for event in EVENTS))
                 for (a, _), (b, _) in pairwise(KUT) if b - a >= 15000]
    if [n for _, n in intervals] != [2] * 4:
        raise ValueError("Measurements changed")
    trim = (10 - seconds) * 1000
    gaps = [gap - n * trim for gap, n in intervals]
    late = []
    for i, (event, parts) in enumerate(zip(EVENTS, PORTIONS, strict=True), 1):
        deadline = event[-1] - event[0] - trim
        for size, elapsed in parts:
            if elapsed >= deadline:
                late.append((i, size, elapsed - deadline))
    return gaps, late


def silence():
    # 0404. Milliseconds after 22:20:00. The clock and the other good frames
    # have different boundaries, and the seven errors are not one-byte reads.
    before, after = (17095, 33369), (136105, 33488)
    good = 22761, 132570
    errors = (38595, 54480, 69908, 85806, 101224, 116723, 132271)
    if not before[0] < good[0] < min(errors) <= max(errors) < good[1] < after[0]:
        raise ValueError("Inconsistent observation boundaries")
    # 0405. The late 45-byte portion cannot be assigned to a particular request.
    sends = (22768, 38672, 54494, 69926, 85824, 101239, 116739)
    to_error = [e - t for e, t in zip(errors, sends, strict=True)]
    if to_error != [15827, 15808, 15414, 15880, 15400, 15484, 15532]:
        raise ValueError("Transmission timestamps do not match")
    gateway = (22752, 126444, 132557)
    if not (gateway[1] - gateway[0] == 103692 and gateway[1] - sends[-1] == 9705
            and sends[-1] < gateway[1] < errors[-1] < gateway[-1] < good[-1]):
        raise ValueError("Gateway observation mismatch")
    return after[0] - before[0], after[1] - before[1], good[1] - good[0], [b - a for a, b in pairwise(errors)]


def report():
    for name, delays in [
        ("RX до ERR", [e[2] - e[1] for e in EVENTS]),
        ("ERR до TX", [e[3] - e[2] for e in EVENTS]),
        ("TX до следующего TX в Gateway", [e[4] - e[0] for e in EVENTS]),
    ]:
        print(name, min(delays), "…", max(delays), "мс")
    print("Условный расчёт при подстановке другого ожидания в обе паузы каждой пары.")
    for seconds in (10, 5, 3, 2, 1):
        gaps, late = scenario(seconds)
        print(f"{seconds:2d} с  {gaps} мс  от 15 с: {sum(g >= 15000 for g in gaps)}/4"
              f"  порций после нового запроса: {len(late)}, эпизодов: {len(set(p[0] for p in late))}/8")
    print("Время драйвера при изменении настроек здесь не измеряется.")
    gap, step, missing, intervals = silence()
    print("Отдельная серия без ответов в 22:20. Пауза счётчика", gap, "мс, прирост", step,
          "с, между успешными приёмами", missing, "мс, интервалы между семью ERR", intervals)


def framed(body):
    crc = 65535
    for byte in body:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return body + struct.pack("<H", crc)


def request_group(packet, groups):
    if len(packet) != 8 or packet[:2] != b"\x01\x03" or framed(packet[:6]) != packet:
        raise ValueError("Прервано. Ожидалось только чтение FC03 с корректной CRC.")
    block = struct.unpack(">HH", packet[2:6])
    if block not in groups:
        raise ValueError("Прервано. Состав запросов отличается от лабораторных 18 групп.")
    return groups.index(block) + 1


def sample(words, seq):
    # Marker data, deliberately unrelated to the station or its commands.
    return framed(bytes([1, 3, 2 * words]) + struct.pack(">H", seq % 65536) * words)


def portions(mode, index, full):
    if mode == "silent":
        return []
    if mode == "byte":
        return [(EVENTS[index][1] - EVENTS[index][0], full[:1])]
    if mode != "chunks":
        raise ValueError("Unknown model")
    # Motion and size only. The extra bytes' real contents are unknown.
    return [(ms, full if size == len(full) else bytes(size)) for size, ms in PORTIONS[index]]


def serve(listener, mode, emit, *, scale=1.0, limit=300):
    """One bounded run. The next real request is allowed to arrive at any time.

    Only the requesting socket may receive any delayed fragments. Never relay
    them to another connection. Report time to the next request and the first
    complete group 13 sent, separately. Server send is not driver acceptance.
    """
    if listener.getsockname()[0] != "127.0.0.1" or mode not in ("byte", "chunks", "silent"):
        raise ValueError("Guest loopback only")
    groups = cycle_map()
    failures = [i for i, _, _ in positions()]
    total = 7 if mode == "silent" else len(failures)
    peer = None
    start = monotonic()
    deadline = start + limit
    seq = index = count = 0
    armed = False
    pending = []
    partial = bytearray()
    failed = previous = None

    def stamp(event, **data):
        emit(dict(event=event, elapsed_ms=round((monotonic() - start) * 1000), **data))

    def close_peer():
        if peer is not None:
            peer.close()
        if pending:
            stamp("discard", fragments=len(pending))
        pending.clear()
        partial.clear()

    try:
        while monotonic() < deadline and count < 700:
            now = monotonic()
            if pending and pending[0][0] <= now:
                _, body, clock = pending.pop(0)
                try:
                    peer.sendall(body)
                except (ConnectionError, TimeoutError):
                    close_peer()
                    peer = None
                    continue
                if clock:
                    now = monotonic()
                    if previous is not None:
                        stamp("clock_sent", interval_ms=round((now - previous) * 1000), failures=index)
                    else:
                        stamp("first_clock")
                    previous = now
                    armed = True
                    if index == total:
                        stamp("complete")
                        return
                continue
            until = min(deadline, pending[0][0]) if pending else deadline
            incoming = [listener] if peer is None else [peer, listener]
            ready = select.select(incoming, [], [], max(0, until - now))[0]
            if listener in ready:
                close_peer()
                peer, _ = listener.accept()
                peer.settimeout(1)
                stamp("connect")
                continue
            if not ready:
                continue
            try:
                part = peer.recv(8 - len(partial))
            except ConnectionError:
                part = b""
            if not part:
                close_peer()
                peer = None
                stamp("disconnect")
                continue
            partial.extend(part)
            if len(partial) < 8:
                continue
            when = monotonic()
            k = request_group(bytes(partial), groups)
            partial.clear()
            count += 1
            if failed is not None:
                stamp("next_request", case=index, group=k, interval_ms=round((when - failed) * 1000))
                failed = None
            if k == 13:
                seq += 1
            full = sample(groups[k - 1][1], seq)
            if armed and index < total and (mode == "silent" or k == failures[index]):
                pieces = portions(mode, index, full)
                index += 1
                failed = when
                armed = mode == "silent" or index % 2 == 1
                stamp("fault", case=index, group=k, sizes=[len(x) for _, x in pieces])
                pending.extend((when + scale * delay / 1000, buf, False) for delay, buf in pieces)
            else:
                pending.append((when + scale * 0.27, full, k == 13))
            pending.sort(key=lambda item: item[0])
        stamp("incomplete", failures=index, requests=count)
    finally:
        close_peer()


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--guest-once", choices=["byte", "chunks", "silent"])
    choice = args.parse_args().guest_once
    if choice is None:
        report()
    else:
        with socket.socket() as lab:
            lab.bind(("127.0.0.1", 54731))
            lab.listen(1)
            print("Учебный имитатор. Один прогон, максимум 5 минут. Только FC03.", flush=True)
            serve(lab, choice, lambda row: print(row, flush=True))
