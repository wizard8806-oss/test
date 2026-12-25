"""One manual STOP-only test on the dedicated Oshsky tabletop rig.

No command line entry point. The office supplies its verified, live Windows
PnP and idle check. A successful check alone never starts the trial.
"""
import csv
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import sys
from threading import Event, Thread
import time

import oshsky_bench_fatek48 as plc
import oshsky_drive_sim as sim
import oshsky_panel_start as panel


PROGRAMMER = "COM2"
ADAPTER = "COM31"
PERIOD = 1.2
SETTINGS = {"R04043": 0x5641, "R04045": 0x14, "D04043": 0,
            "R04044": 0x5641, "R04047": 0x5510}
FIELDS = (*plc.PROTECTION, *SETTINGS)
COUNTERS = tuple(f"R{3624+i:05d}" for i in range(4))


def _utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class _Watch:
    """Own the programmer on just one thread at a time."""

    def __init__(self, port, samples):
        self.port = port
        self.samples = samples
        self.writer = csv.writer(samples)
        self.writer.writerow(("utc", "start_s", "end_s", *FIELDS))
        samples.flush()
        self.last = self.started = None
        self.finish = Event()
        self.failure = None

    def sample(self, *, before):
        if self.started is not None:
            while (delay := self.started + PERIOD - time.monotonic()) > 0:
                if self.finish.wait(delay):
                    return
        if self.finish.is_set():
            return
        stamp = _utc()
        start = time.monotonic()
        if self.started is not None and start - self.started > 1.5:
            raise TimeoutError("missed programmer sample")
        profile = plc.SETUP if self.last is None else plc.PROTECTION
        v = plc.read_once(self.port, PROGRAMMER, profile)
        end = time.monotonic()
        if end - start >= PERIOD:
            raise TimeoutError("slow programmer read")
        if v["R03651"] != 0x070A:
            raise ValueError("unexpected r1q setup")
        if profile is plc.SETUP and any(v[key] != value for key, value in SETTINGS.items()):
            raise ValueError("unexpected port settings")
        row = v["D00300"] & 255
        result = v["D00300"] >> 8
        if (row >= 10 or v["D00301"] not in (0x103, 0x203, 0x303, 0x403)
                or result not in (0, 10)):
            raise ValueError("unexpected poll")
        if self.last is not None:
            if (v["R02840"] - self.last["R02840"]) % 65536 not in (1, 2):
                raise ValueError("PLC clock")
            if row == (self.last["D00300"] & 255):
                raise ValueError("poll did not advance")
        if before:
            if result != 10 or any(v.get(f"M{610+i:04d}") or v.get(f"R{2510+i:05d}")
                                   for i in range(4)):
                raise ValueError("response before simulation")
            if self.last and COUNTERS[0] in self.last and any(
                    self.last[key] != v[key] for key in COUNTERS):
                raise ValueError("unexpected update")
        self.writer.writerow((stamp, start, end, *(v.get(key, "") for key in FIELDS)))
        self.samples.flush()
        self.last = v
        self.started = start

    def monitor(self):
        try:
            while not self.finish.is_set():
                self.sample(before=False)
        except BaseException as exc:
            self.failure = exc
            self.finish.set()

    def check(self):
        if self.failure is not None:
            raise self.failure
        if (self.finish.is_set() or not self.port.is_open or self.started is None
                or time.monotonic() - self.started >= 2 * PERIOD):
            raise TimeoutError("programmer supervision lost")


class _Supervised:
    """Gate even the last write if a check failed during the reply delay."""

    def __init__(self, port, watch):
        self.port, self.watch = port, watch
        self.first = None
        self.deadline = time.monotonic() + 150

    @property
    def in_waiting(self):
        self.watch.check()
        return self.port.in_waiting

    def read(self, size):
        self.watch.check()
        data = self.port.read(size)
        if size == 1 and data:
            self.first = time.monotonic()
        self.watch.check()
        return data

    def write(self, data):
        if self.port.in_waiting:
            raise sim.UnexpectedFrame("traffic before response")
        self.watch.check()
        now = time.monotonic()
        if self.first is None or now - self.first >= .130 or now >= self.deadline:
            raise sim.UnexpectedFrame("reply deadline exceeded")
        self.first = None
        return self.port.write(data)


@contextmanager
def _opened(driver, name, size, parity, timeout):
    # Win32 pySerial uses exclusive CreateFile. Never open to probe or retry.
    port = driver.Serial(name, 9600, bytesize=size, parity=parity, stopbits=1,
                         timeout=timeout, write_timeout=timeout if size == 7 else .2)
    try:
        if (not port.is_open or port.port != name or port.baudrate != 9600
                or (port.bytesize, port.parity, port.stopbits) != (size, parity, 1)
                or port.timeout != timeout or port.xonxoff or port.rtscts or port.dsrdtr):
            raise ValueError("unexpected adapter")
        yield port
    finally:
        port.close()
        if port.is_open:
            raise OSError("handle still open")


def _trial(driver, folder):
    with (folder.joinpath("samples.csv").open("x", newline="", encoding="utf-8") as samples,
          folder.joinpath("requests.csv").open("x", newline="", encoding="utf-8") as requests,
          folder.joinpath("events.csv").open("x", newline="", encoding="utf-8") as events,
          _opened(driver, PROGRAMMER, 7, "E", 1) as programmer):
        watch = _Watch(programmer, samples)
        for _ in range(6):  # SETUP then five full STOP and RUN interlock samples
            watch.sample(before=True)
        watch.check()
        monitor = Thread(target=watch.monitor, name="STOP monitor")
        monitor.start()
        try:
            with (_opened(driver, ADAPTER, 8, "N", .030) as port,
                  panel.PanelLog(requests, events) as log):
                events.write(f"{_utc()},start,{time.monotonic()},\n")
                events.flush()
                totals = sim.listen(_Supervised(port, watch), log, 150, .100,
                                    frame_timeout_s=.030, loss_trial=True)
                watch.check()
        finally:
            watch.finish.set()
            monitor.join()
        if watch.failure is not None:
            raise watch.failure
        return totals


def show(check_idle, folder):
    """Show one foreground prompt. Caller verifies bundle and physical isolation."""
    if sys.platform != "win32":
        raise panel.Cancelled("Windows required")
    folder = Path(folder)
    wheel = Path(sim.__file__).with_name("pyserial-3.5-py2.py3-none-any.whl")
    if not wheel.is_file():
        raise panel.Cancelled("portable driver missing")
    sim.self_test()
    driver = sim.serial_module()
    if driver.VERSION != "3.5" or wheel not in Path(driver.__file__).parents:
        raise panel.Cancelled("unexpected serial package")
    if check_idle() is not True:
        raise panel.Cancelled("preflight failed")
    folder.mkdir(exist_ok=False)
    return panel.start_when_ready(check_idle, lambda: _trial(driver, folder), protection=True)
