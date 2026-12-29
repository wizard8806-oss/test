"""Time a series of independent, one-use FC03 simulators on private pipes.

The fake source cannot retain a reply across calls. The history control models
what happens if that guarantee is lost. No sockets, files or driver calls.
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

from .bridge import exchange, exchange_adaptive, exchange_after_zero
from .drain_trials import request, response
from .pump2_pipes import Pair, Peer, read, require, trial
from .zero_stream import valid_crc


# Only lengths and intervals from the median of five complete V4 cycles.
SIZES = (13, 57, 45, 57, 9, 23, 7, 7, 37, 15, 7, 57, 39, 9, 17, 41, 25, 45)
REPLY_MS = (253, 368, 301, 384, 301, 317, 249, 305, 334, 285, 331, 335,
            306, 281, 337, 344, 324, 368)
GAPS_MS = (32, 16, 15, 17, 15, 18, 30, 15, 15, 15, 19, 10, 16, 15, 17, 19, 12, 1036)


BASELINE = ("direct", "bridge", "bridge", "direct", "history")
ADAPTIVE = ("direct", "adaptive", "zero", "bridge", "adaptive", "direct", "risk", "late")
WITH_HISTORY = ("history", "risk", "late")
AFTER_ZERO = ("direct", "extended", "gap945", "adaptive", "gap1214", "extended", "direct")
# Synthetic source. (Zero-based step, request to first byte, first byte to frame).
# Only response sizes and delays come from the logs. No field data or addresses.
PREFIX = {"zero": (14, 160, 177), "gap945": (4, 252, 945), "gap1214": (4, 5, 1214)}


def route_for(mode):
    if mode in ("bridge", "history"):
        return exchange
    if mode in ("extended", "gap945", "gap1214"):
        return exchange_after_zero
    return exchange_adaptive


def _source(rx, tx, step, mode):
    i = step % len(SIZES)
    with closing(tx):
        require(wait([rx], 6), "missing request")
        raw = read(rx)
        require(raw == request(SIZES[i]) and valid_crc(raw), "unexpected request")
        # Only one position in the entire series may receive a prefix.
        stale = mode == "late" and step == 3
        if mode in PREFIX and step == PREFIX[mode][0]:
            _, first, gap = PREFIX[mode]
            time.sleep(first / 1000)
            tx.send_bytes(b"\0")
            time.sleep(gap / 1000)
        else:
            time.sleep(2 if stale else REPLY_MS[i] / 1000)
        tx.send_bytes(response(SIZES[i], 1001 if stale else 1000 + step))
        require(wait([rx], 6) and not read(rx), "extra request or missing EOF")


def run_read(worker, step, mode):
    """One checked response. The history control stops at the first collision."""
    require(mode in BASELINE + ADAPTIVE + AFTER_ZERO and 0 <= step <= 90, "fixture")
    size = SIZES[step % len(SIZES)]
    with ExitStack() as stack:
        def channel():
            return tuple(stack.enter_context(end) for end in Pipe(duplex=False))

        rx, send = channel()
        receive, tx = channel()
        task = worker.submit(_source, rx, tx, step, mode)
        if mode == "direct":
            send.send_bytes(request(size))
            require(wait([receive], 6), "source timeout")
            frame = read(receive)
            send.close()
            require(wait([receive], 1) and not read(receive), "extra source data")
        else:
            client, submit = channel()
            result, output = channel()
            pair = Pair(client, output, Peer(send, receive))
            submit.send_bytes(request(size))
            old = SIZES[:step] if mode in WITH_HISTORY else ()
            outcome = route_for(mode)(pair, size, history=old)
            output.close()
            frame = read(result)
            prefix = int(mode in PREFIX and step == PREFIX[mode][0])
            require(outcome.received == size + prefix and outcome.recovery.closed.reason == "eof",
                    "incomplete exchange")
            if prefix:
                require(len(pair.arrivals) == 2 and pair.delivery is not None
                        and pair.delivery >= pair.arrivals[-1] + 500, "missing hold")
            if size in old:
                require(outcome.status == "ambiguous" and not frame, "history check failed")
                task.result(timeout=1)
                return None
            require(outcome.status == "accepted" and frame and not read(result),
                    "missing or duplicate output")
        task.result(timeout=1)
        require(frame == response(size, 1000 + step) and valid_crc(frame), "frame mismatch")
        return frame


def cycle(worker, mode):
    """Start of call 1 to start of call 19, including the final idle time."""
    start = time.monotonic_ns()
    for step in range(len(SIZES) + 1):
        if step == len(SIZES):
            boundary = time.monotonic_ns()
        if run_read(worker, step, mode) is None:
            require(mode in WITH_HISTORY and step == 3, "unexpected rejection")
            return step, None, None
        if step == len(SIZES) - 1:
            last = time.monotonic_ns()
        if step < len(SIZES):
            time.sleep(GAPS_MS[step] / 1000)
    require(mode not in WITH_HISTORY, "collision missed")
    return len(SIZES), (boundary - start) / 1e6, (last - start) / 1e6


def check_after_zero():
    """Compare the original limit, the longer limit and the ambiguous controls."""
    print("mode fault gap_ms status observed_ms delivered_bytes client_ms", flush=True)
    for mode, fault, gap, verdict in (
            ("adaptive", "single", 945, "incomplete"),
            ("adaptive", "single", 1214, "incomplete"),
            ("extended", "single", 945, "accepted"),
            ("extended", "single", 1214, "accepted"),
            ("extended", "split", 1214, "accepted"),
            ("extended", "single", 1650, "incomplete"),
            ("extended", "old", 945, "ambiguous"),
            ("extended", "fresh", 945, "ambiguous"),
            ("extended", "unknown", 1214, "ambiguous"),
            ("extended", "crc", 945, "CRC"),
            ("extended", "duplicate", 1214, "second"),
            ("extended", "double", 945, "unit"),
            ("extended", "write", 0, "invalid read")):
        first = 252 if gap == 945 else 5
        result = trial(9, first, gap, fault, verdict, route=route_for(mode))
        print(mode, fault, gap, *result, flush=True)


if __name__ == "__main__":
    require(sys.argv[1:] in ([], ["--adaptive"], ["--after-zero"]), "fixed simulator only")
    modes = {"--adaptive": ADAPTIVE, "--after-zero": AFTER_ZERO}
    series = modes[sys.argv[1]] if sys.argv[1:] else BASELINE
    print("mode completed cycle_ms last_ms", flush=True)
    with ThreadPoolExecutor(max_workers=1) as worker:
        for mode in series:
            print(mode, *cycle(worker, mode), flush=True)
    if series is AFTER_ZERO:
        check_after_zero()
