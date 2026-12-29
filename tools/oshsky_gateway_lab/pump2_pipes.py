"""Isolated FC03 bridge with a client and a Gateway simulator on private pipes.

The four one-way pipes are created afresh for each trial. No network endpoints,
station files, executable payloads or application settings are used.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from multiprocessing import Pipe
from multiprocessing.connection import wait
from pathlib import Path
import sys
import time

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = "oshsky_gateway_lab"

from .bridge import exchange
from .drain_trials import framed, request, response
from .zero_stream import valid_crc


def now():
    return time.monotonic_ns() // 1_000_000


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def read(pipe):
    try:
        data = pipe.recv_bytes(257)
    except EOFError:
        return b""
    require(data, "empty message is not EOF")
    return data


class Peer:
    def __init__(self, tx, rx):
        self.tx, self.rx = tx, rx

    def sendall(self, data):
        self.tx.send_bytes(data)

    def finish_sending(self):
        self.tx.close()

    def read_until(self, count, deadline):
        if not wait([self.rx], max(0, deadline - now()) / 1000):
            raise TimeoutError
        block = read(self.rx)
        require(len(block) <= count, "drain limit")
        return block

    def close(self):
        self.tx.close()
        self.rx.close()


class Pair:
    now = staticmethod(now)

    def __init__(self, client, output, peer):
        self.client, self.output, self.peer = client, output, peer
        self.arrivals = []
        self.delivery = None

    def event(self, until):
        ready = wait([self.client, self.peer.rx], max(0, until - now()) / 1000)
        if self.client in ready:
            return "client", read(self.client)
        if self.peer.rx in ready:
            data = read(self.peer.rx)
            self.arrivals.append(now())
            return "peer", data
        return "tick", None

    def deliver(self, data):
        require(self.peer.rx.closed and self.peer.tx.closed, "premature output")
        require(self.delivery is None, "multiple outputs")
        self.output.send_bytes(data)
        self.delivery = now()


def gateway(rx, tx, size, first, gap, fault):
    """Return only after the bridge ends its one request. No second transaction."""
    with closing(tx):
        require(wait([rx], 6), "no request or shutdown")
        query = read(rx)
        if fault == "write":
            require(not query, "write forwarded")
            return
        require(query == request(size) and valid_crc(query), "request changed")
        frame = response(size, 111 if fault == "old" else 321)
        if fault == "crc":
            frame = frame[:-1] + bytes([frame[-1] ^ 1])
        time.sleep(first / 1000)
        tx.send_bytes(b"\0")
        if fault == "double":
            tx.send_bytes(b"\0")
        # On Windows poll() peeks into an already closed pipe (error 109).
        # wait() reports closure as readable. Confirm actual EOF once.
        if wait([rx], gap / 1000):
            require(not read(rx), "extra request before reply")
            return
        if fault == "split":
            tx.send_bytes(frame[:-1])
            time.sleep(0.015)
            tx.send_bytes(frame[-1:])
        else:
            tx.send_bytes(frame)
        if fault == "duplicate":
            tx.send_bytes(frame)
        require(wait([rx], 6) and not read(rx), "extra request or missing shutdown")


def trial(size, first, gap, fault, expected, *, route=exchange):
    with ExitStack() as stack:
        def channel():
            return tuple(stack.enter_context(side) for side in Pipe(duplex=False))

        client, send_query = channel()
        receive_result, output = channel()
        gw_in, send = channel()
        receive, gw_out = channel()
        pair = Pair(client, output, Peer(send, receive))
        query = request(size)
        if fault == "write":
            query = framed(query[:1] + b"\x06" + query[2:6])
        # Only the completely new simulator has a known empty history.
        history = (size,) if fault in ("old", "fresh") else ()
        if fault == "unknown":
            history = None
        with ThreadPoolExecutor(max_workers=1) as worker:
            task = worker.submit(gateway, gw_in, gw_out, size, first, gap, fault)
            start = now()
            send_query.send_bytes(query)
            result = route(pair, size, history=history)
            output.close()
            task.result(timeout=7)
        frame = read(receive_result)
        require(not frame or not read(receive_result), "trailing output")
        require(result.status == expected, f"{fault}: {result.status}, expected {expected}")
        require(result.recovery.closed.reason == "eof", "missing peer EOF")
        if expected == "accepted":
            require(frame == response(size, 321) and valid_crc(frame), "invalid client frame")
            require(result.received == size + 1, "incomplete input")
        else:
            require(not frame and pair.delivery is None, "unexpected delivery")
        span = pair.arrivals[-1] - pair.arrivals[0] if len(pair.arrivals) > 1 else None
        latency = pair.delivery - start if pair.delivery is not None else None
        return result.status, span, len(frame), latency


# Request to first byte and first byte to next portion, in ms. Contents synthetic.
CASES = (
    (9, 301, 207, "single", "accepted"),
    (57, 101, 253, "single", "accepted"),
    (15, 216, 99, "single", "accepted"),
    (17, 74, 177, "single", "accepted"),
    (17, 74, 177, "split", "accepted"),
    (9, 5, 1214, "late", "incomplete"),
    (15, 216, 99, "double", "unit"),
    (57, 101, 253, "crc", "CRC"),
    (9, 301, 207, "duplicate", "second"),
    (17, 74, 177, "unknown", "ambiguous"),
    (15, 0, 0, "write", "invalid read"),
)


if __name__ == "__main__":
    require(len(sys.argv) == 1, "fixed simulator only")
    print("case size first_ms gap_ms result span_ms delivered_bytes client_ms")
    for case in CASES:
        print(case[3], *case[:3], *trial(*case), flush=True)
