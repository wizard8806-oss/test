"""One comparison in the isolated laboratory. No configurable network endpoints."""
from dataclasses import replace
import hashlib
from pathlib import Path
import socket
import subprocess
import sys

if __name__ == "__main__" and not __package__:
    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here.parent))
    __package__ = here.name

from .combined_client import GATEWAY, SIZES, now, query, require
from .drain import Recovery, discard, QUIET_MS, RECONNECT_MS
from .drain_client import Link, pause
from .recovery_sample import History
from .sample_trials import GOOD, PRIOR
from .zero_stream import ReadStream, Rejected


def cancel(stream, link, size):
    require(link.read_until(1, now()+2000) == bytes(1), "missing prefix")
    if isinstance(stream, ReadStream):
        stream.reply(bytes(1), now())
    else:
        stream.advance(now(), bytes(1))
    restore = Recovery(stream, link, now)
    require(restore.closed.reason == "eof" and restore.closed.discarded == size, "drain failed")
    return restore


def connect(restore):
    pause(restore.closed.closed_ms + RECONNECT_MS)
    link = Link()
    try:
        up = now()
        restore.connected(up)
        # This fixture never emits unsolicited data during the quiet period.
        while now() < up + QUIET_MS:
            try:
                link.read_until(1, up + QUIET_MS)
            except TimeoutError:
                continue
            raise ValueError("pre-request traffic")
        return link
    except BaseException:
        link.close()
        raise


def trial(broken, kind):
    history = History(SIZES)
    start = now()
    link = Link()
    try:
        stream = ReadStream()
        link.sock.sendall(stream.request(query(9), now()))
        restore = cancel(stream, link, 37)
        base = restore.closed.closed_ms
        plans = []
        for stop in ([broken, 0] if broken else [0]):
            if not stop and kind == "forget":
                # Intentional negative control. No real sample may do this.
                history = History(SIZES)
            try:
                attempt = history.begin()
            except Rejected as exc:
                require(str(exc) == "exhausted" and broken == 4, "unexpected exhaustion")
                return ("exhausted", base-start, now()-base, -1, *plans, "-")
            link = connect(restore)
            active = now()
            plans.append("/".join(map(str, attempt.plan[:stop or 4])))
            result = None
            try:
                for i, size in enumerate(attempt.plan):
                    link.sock.sendall(attempt.issue(now(), recovery=restore if not i else None))
                    if i+1 == stop:
                        restore = cancel(attempt, link, size)
                        break
                    while attempt.waiting:
                        try:
                            part = link.read_until(257, attempt.deadline)
                        except TimeoutError:
                            part = None
                        result = attempt.advance(now(), part)
                        require(result is None or i == 3, "partial result")
                if stop:
                    continue
                require(result in (GOOD, replace(GOOD, pressure_x100=PRIOR.pressure_x100)),
                        "unexpected sample")
                state = "fresh" if result == GOOD else "stale pressure"
            except Rejected as exc:
                require(not stop, "unexpected early cancellation")
                state = str(exc)
            done = now()
            require(discard(attempt, link, now).reason == "eof", "end not confirmed")
            return (state, base-start, done-base, done-active,
                    plans[0] if broken else "-", plans[-1])
    finally:
        link.close()


def run(broken, kind, index):
    require(socket.if_nameindex() == [(1, "lo")], "isolated loopback required")
    require(hashlib.sha256(Path("Gateway291.jar").read_bytes()).hexdigest() == GATEWAY,
            "wrong gateway")
    args = ["java", "-Xmx128m", "-XX:ActiveProcessorCount=2", "-Djava.awt.headless=true",
            "-Duser.home=/lab", "-Djava.net.preferIPv4Stack=true", "-cp", ".:Gateway291.jar",
            "SampleReplay", str(broken), kind, str(index)]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True) as proc:
        try:
            require(any(line.strip() == "READY" for line in proc.stdout), "startup")
            result = trial(broken, kind)
            log = proc.communicate("done\n", timeout=5)[0]
            require("Client already connected" not in log, "busy")
            require(proc.returncode == 0 and "DONE" in log.splitlines(), "peer verification")
        finally:
            if proc.poll() is None:
                proc.terminate()
    print(broken, kind, index+1, *result, sep=",")


if __name__ == "__main__":
    run(int(sys.argv[1]), sys.argv[2], int(sys.argv[3]))
