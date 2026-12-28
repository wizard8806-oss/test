"""Clocked client for CombinedReplay only. No production mode or route selection.

Run one synthetic trial inside an isolated Linux network namespace with loopback
as its sole interface. The actor testing the result, not ReadStream, knows the
source and marker of the simulated reply. Nothing is published.
"""
import hashlib
from pathlib import Path
import socket
import struct
import subprocess
import sys
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from zero_stream import ReadStream, Rejected
else:
    from .zero_stream import ReadStream, Rejected


SIZES = (13, 57, 45, 57, 9, 23, 11, 7, 37, 15, 7, 57, 39, 9, 17, 41, 25, 45)
GATEWAY = "15909cdb6b07a032930055fa3edfdf8724f8389a2ed29c4059cba45497922e06"
COUNTER = 13
PAUSE_MS = 1051
NORMAL_MS = 319


def now():
    return time.monotonic_ns() // 1_000_000


def query(pos):
    """Only the eighteen synthetic FC03 blocks of the test peer."""
    if not 1 <= pos <= len(SIZES):
        raise ValueError("position")
    body = struct.pack(">BBHH", 1, 3, 100 + 32 * pos, (SIZES[pos-1] - 5) // 2)
    crc = 65535
    for byte in body:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (40961 if crc & 1 else 0)
    return body + struct.pack("<H", crc)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(sock, stream, pos, *, leading=False):
    start = now()
    sock.sendall(stream.request(query(pos), start))
    zero = None
    if leading:
        chunk = sock.recv(257)
        zero = now()
        require(chunk == bytes(1) and stream.reply(chunk, zero) is None, "single byte")
    try:
        buf = None
        while buf is None:
            chunk = sock.recv(257)
            buf = stream.reply(chunk, now())
    except Rejected as exc:
        return start, zero, now(), str(exc)
    require(buf[1] == 3, "not data")
    return start, zero, now(), struct.unpack_from(">H", buf, 3)[0]


def test_client(pos, first, gap, kind, seconds):
    """The previous connection closes on rejection. Reconnect from scratch."""
    stream = ReadStream()
    sock = socket.create_connection(("127.0.0.1", 46020), timeout=2)
    retry_at = None
    counter = None
    try:
        start, zero, decision, result = read(sock, stream, pos, leading=True)
        require(abs(zero - start - first) < 100 and abs(decision - zero - gap) < 75, "timing")
        if kind == "cycle":
            require(result == 1000, "duplicate not reproduced")
            outcome = "stale_accepted"
        else:
            retry = kind != "fresh"
            if retry:
                require(result == "CRC" and stream.closed, "damaged frame")
                sock.close()
                time.sleep(seconds)
                stream = ReadStream()
                sock = socket.create_connection(("127.0.0.1", 46020), timeout=2)
            else:
                require(result == 3000, "new data")
            outcome = "fresh"
            if not retry and pos == COUNTER:
                counter = decision
            else:
                for i in range(18):
                    if retry and i == 0:
                        pos = 1
                    else:
                        if pos == 18:
                            time.sleep(PAUSE_MS / 1000)
                        pos = pos % 18 + 1
                    at, _, end, result = read(sock, stream, pos)
                    if retry and i == 0:
                        retry_at = at
                        require(seconds * 1000 <= at - decision < seconds * 1000 + 200, "timer")
                        if kind in ("late", "cross") or (kind == "fixed" and seconds == 3):
                            if result == 1000:
                                outcome = "stale_accepted"
                            else:
                                require(result in ("byte count", "excess bytes") and stream.closed, "unexpected result")
                                outcome = "stale_rejected"
                            break
                    require(result == 3000 + pos, "wrong follow-up")
                    if pos == COUNTER:
                        counter = end
                        break
            require(counter is not None or outcome.startswith("stale_"), "counter not reached")
        return (zero - start, decision - zero, decision - start,
                retry_at - decision if retry_at is not None else "",
                counter - start if counter is not None else "", outcome)
    finally:
        sock.close()


def run(pos, first, gap, kind, seconds):
    require(socket.if_nameindex() == [(1, "lo")], "isolated loopback required")
    require(hashlib.sha256(Path("Gateway291.jar").read_bytes()).hexdigest() == GATEWAY, "Gateway version")
    args = ["java", "-Xmx128m", "-XX:ActiveProcessorCount=2", "-Djava.awt.headless=true",
            "-Duser.home=/lab", "-Djava.net.preferIPv4Stack=true", "-cp", ".:Gateway291.jar",
            "CombinedReplay", str(pos), str(first), str(gap), kind, str(seconds)]
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as proc:
        try:
            require(any(line.strip() == "READY" for line in proc.stdout), "peer startup")
            record = test_client(pos, first, gap, kind, seconds)
            log = proc.communicate(timeout=4)[0]
            require(proc.returncode == 0 and "DONE" in log, "peer verification")
        finally:
            if proc.poll() is None:
                proc.terminate()
    print(pos, first, gap, kind, seconds, *record, sep=",", flush=True)


if __name__ == "__main__":
    position, lead, delay, scenario, repeat = sys.argv[1:]
    run(int(position), int(lead), int(delay), scenario, int(repeat))
