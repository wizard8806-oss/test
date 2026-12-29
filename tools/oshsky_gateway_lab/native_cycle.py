"""One isolated Late_V4_31 driver session, with no connection to a real Gateway.

The client must issue five identical 18-read cycles and one boundary read.
Each verified position selects a fresh, independent simulated upstream.
No repeated or overlapping requests, writes, address selection or retries.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from select import select
import socket
import struct
import sys
from time import monotonic_ns

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = "oshsky_gateway_lab"

from .drain_trials import framed, response
from .pump2_cycle import run_read, SIZES
from .pump2_pipes import require


GROUPS = ((720, 4), (2100, 26), (2132, 20), (2180, 26), (2206, 2), (2300, 9),
          (2329, 1), (2360, 1), (2498, 16), (2550, 5), (2669, 1), (2800, 26),
          (2840, 17), (2884, 2), (3120, 6), (3610, 18), (3640, 10), (3780, 20))
QUERIES = tuple(framed(struct.pack(">BBHH", 1, 3, *group)) for group in GROUPS)
SECOND = 1_000_000_000
MODES = ("direct", "bridge", "adaptive", "zero", "extended", "gap945", "gap1214")


def isolation():
    links = socket.if_nameindex()
    require(len(links) == 1, "only one loopback interface allowed")
    if sys.platform == "win32":
        # Check the interface type independently of the Windows adapter name.
        import ctypes
        api = ctypes.WinDLL("iphlpapi.dll", winmode=0x800)  # System32 only
        luid = ctypes.c_uint64()
        error = api.ConvertInterfaceIndexToLuid(ctypes.c_uint32(links[0][0]), ctypes.byref(luid))
        ok = error == 0 and luid.value >> 48 == 24  # IF_TYPE_SOFTWARE_LOOPBACK
    else:
        ok = sys.platform == "linux" and links == [(1, "lo")]
    require(ok, "isolated loopback required")


def receive(client, index, end):
    deadline = min(end, monotonic_ns() + 15 * SECOND)
    query = bytearray()
    while len(query) < 8:
        remaining = deadline - monotonic_ns()
        require(remaining > 0, "request timeout")
        client.settimeout(remaining / SECOND)
        block = client.recv(9 - len(query))
        at = monotonic_ns()
        require(block and at < deadline, "early close or timeout")
        if not query:
            started = at
        query.extend(block)
    require(query == QUERIES[index], "unexpected FC03 request, order or CRC")
    return started


def session(client, mode):
    require(mode in MODES, "unsupported mode")
    require(tuple(5 + 2 * words for _, words in GROUPS) == SIZES, "fixture sizes")
    end = monotonic_ns() + 180 * SECOND
    rows = []
    with ThreadPoolExecutor(max_workers=1) as worker:
        for step in range(91):
            index = step % 18
            if index == 0:
                isolation()
            at = receive(client, index, end)
            if index == 0:
                if step:
                    rows.append(((at - start) / 1e6, (last - start) / 1e6))
                start = at
            require(not select([client], [], [], 0)[0], "closed or overlapping request")
            frame = run_read(worker, step, mode)
            require(frame == response(SIZES[index], 1000 + step), "wrong simulator reply")
            remaining = end - monotonic_ns()
            require(remaining > 0, "session timeout")
            client.settimeout(min(1, remaining / SECOND))
            require(not select([client], [], [], 0)[0], "closed or overlapping request")
            client.sendall(frame)
            last = monotonic_ns()
            require(last < end, "session timeout")
    return rows


def serve(mode):
    require(mode in MODES, "expected one of " + ", ".join(MODES))
    isolation()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if sys.platform == "win32":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", 46020))
        listener.listen(1)
        listener.settimeout(90)
        print("READY", mode, flush=True)
        client, remote = listener.accept()
    with client:
        require(remote[0] == "127.0.0.1", "loopback client required")
        rows = session(client, mode)
    print("mode cycle start_to_start_ms start_to_last_ms")
    for number, (period, active) in enumerate(rows, 1):
        print(mode, number, f"{period:.3f}", f"{active:.3f}")


if __name__ == "__main__":
    require(len(sys.argv) == 2, "expected one of " + ", ".join(MODES))
    serve(sys.argv[1])
