"""One signed, fixed-purpose WRX run on the paired PC. No serial or login API."""
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import time
import zipfile

ROOT = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
import relay as r
import stand as st


# Original vendor package, pinned independently of any path or value in an office task.
VENDOR_SHA = "827c685f4f5973098d6503e8ace605f8008c140209778330ded3411d2f1a636c"
PREFS = Path("workspace/.metadata/.plugins/org.eclipse.core.runtime/.settings/wrxconfiguration.prefs")
IMEI = re.compile("[0-9]{15}")
INSTANCE = re.compile(r"USB\\VID_[0-9A-F]{4}&PID_[0-9A-F]{4}(?:&MI_[0-9A-F]{2})?\\[0-9A-Z&_.-]{1,128}", re.I | re.ASCII)
BASE = {"eclipse.preferences.version": "1", "BAUDRATE": "115200",
        "CONNECTION": "serial_local", "CONNECTION-TYPE": "USB"}
TIMEOUT = "НЕТ СВЕЖЕГО IMEI"
INTERRUPTED = "СЕАНС WRX ПРЕРВАН"
USB_LOST = "USB НЕДОСТУПЕН"
LOGIN = "НУЖЕН ВХОД НА ПК"
MISMATCH = "НЕТ СОВПАДЕНИЯ"


def context(client, tid):
    """Check the local one-window dispatch as well as the signed job, receipt and ack."""
    state = json.loads((client.home / "inflight.json").read_bytes())
    num = st.latest(client)
    jid = "stand-" + num
    r.check(client.worker and st.load_pair(st.ROOT / st.PAIR).get("scope") == st.WRX
            and state.get("thread") == tid and state.get("id") == jid
            and state.get("delivery") == "inline_work" and state.get("status") == "queued"
            and state.get("wrx_runner") == str(ROOT / "wrx.py")
            and jid + ".report" not in client.box.files
            and not (client.home / (jid + ".report.pending")).exists(), "Нет текущего сеанса")
    job = st.verified_run(client, st.binding(client, tid), num)
    ack = client.get(jid, "ack")
    r.check(job["checks"]["action"] == st.WRX and job["issued"] <= ack["at"] <= time.time()
            and st.live(job) and state["input"] == r.digest(st.instruction(job)[0].encode()),
            "Нет действующего разрешения")
    return job


def inputs(spec):
    r.check(isinstance(spec, dict) and set(spec) == {"zip", "prefs", "instance", "export_imei", "gateway_imei"}
            and all(isinstance(v, str) and v for v in spec.values()), "Неполные сведения")
    identity = spec["export_imei"]
    instance = spec["instance"].upper()
    r.check(IMEI.fullmatch(identity) and identity == spec["gateway_imei"] and len(set(identity)) > 1
            and INSTANCE.fullmatch(instance) and not instance.startswith("USB\\VID_067B"),
            "Стенд не опознан")
    return identity, instance


def profile(data):
    items = {}
    for line in data.decode("utf-8-sig").splitlines():
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        r.check(sep and key not in items, "Неоднозначный профиль")
        items[key] = value
    port = items.pop("PORT", "")
    r.check(items == BASE and re.fullmatch(r"COM[1-9][0-9]{0,2}", port),
            "Нужен фиксированный локальный USB")
    return port


def prepare_copy(spec, folder):
    """Only the validated fixed port is carried over. Never execute a supplied binary."""
    archive, prefs = Path(spec["zip"]), Path(spec["prefs"])
    for p in (archive, prefs):
        r.check(p.is_absolute() and (os.name != "nt" or re.fullmatch("[A-Za-z]:", p.drive))
                and p.resolve(strict=True) == p, "Нужен обычный локальный файл")
    root = prefs.parents[len(PREFS.parts)-1]
    r.check(root / PREFS == prefs and archive.parent == root.parent and archive.suffix.lower() == ".zip"
            and prefs.stat().st_size <= 2048 and archive.stat().st_size <= 80 * 1024**2,
            "Не та отдельная копия")
    port = profile(prefs.read_bytes())
    data = archive.read_bytes()
    r.check(r.digest(data) == VENDOR_SHA, "Поставка WRX отличается")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        z.extractall(folder)  # Only the exact trusted ZIP above, in a fresh private directory.
    (folder / PREFS).write_bytes("".join(f"{k}={v}\r\n" for k, v in dict(BASE, PORT=port).items()).encode())
    r.check(profile((folder / PREFS).read_bytes()) == port, "Не подтверждён профиль")
    return port


def observe(app, expected, deadline, job):
    # A status poll neither opens a port nor requests a retry. Only WRX can retry.
    empty = None
    while time.monotonic() < deadline and job["issued"] <= time.time() < job["expires"]:
        if not app.same_usb():
            return USB_LOST
        field = app.sample()
        if field is not None:
            handle, value = field
            if not value:
                empty = handle
            elif IMEI.fullmatch(value):
                if handle != empty:  # Reject stale/prepopulated values, even an exact match.
                    return TIMEOUT
                if not app.same_usb():
                    return USB_LOST
                if time.monotonic() >= deadline or not job["issued"] <= time.time() < job["expires"]:
                    return TIMEOUT
                return st.WRX_MATCH if value == expected else MISMATCH
        time.sleep(max(0, min(.12, deadline - time.monotonic())))
    return TIMEOUT


def bounded(app, job, expected):
    """One process group. The local watchdog is independent of chat/network progress."""
    if not st.live(job) or not app.same_usb():
        return st.WRX_STOP
    deadline = time.monotonic() + st.WRX_SECONDS
    timer = threading.Timer(st.WRX_SECONDS, app.stop)
    timer.daemon = True
    timer.start()
    status = INTERRUPTED
    try:
        if st.live(job) and time.monotonic() < deadline:
            app.start()
            status = observe(app, expected, deadline, job)
    except PermissionError:
        status = LOGIN
    except (OSError, r.Error, ValueError):
        status = INTERRUPTED
    finally:
        # Do not cancel the independent timer until the entire dedicated group is gone.
        try:
            app.stop()
            released = app.empty()
        finally:
            timer.cancel()
            timer.join()
    if not released:
        return st.WRX_UNCERTAIN
    if status == st.WRX_MATCH and (time.monotonic() >= deadline or time.time() >= job["expires"]):
        return TIMEOUT
    return status


def claim(home, job):
    # Never remove this marker, even on failure or a host restart.
    with (home / (job["id"] + ".wrx.used")).open("xb") as f:
        f.write(r.digest(r.raw(job)).encode("ascii"))
        f.flush()
        os.fsync(f.fileno())


def save_result(home, job, status):
    r.check(status in st.WRX_RESULTS, "Неизвестный результат")
    r.atomic(home / (job["id"] + ".wrx.result"),
             r.raw({"job": r.digest(r.raw(job)), "status": status}))


def confirm_result(home, job, note, error):
    """The chat cannot claim success without the local runner's matching receipt."""
    used = home / (job["id"] + ".wrx.used")
    result = home / (job["id"] + ".wrx.result")
    if not used.exists():
        if not error and note == st.WRX_STOP:
            return note, None
        return None, error or "report_withheld"
    try:
        record = json.loads(result.read_bytes())
        stamp = r.digest(r.raw(job))
        if (not error and note in st.WRX_RESULTS and note != st.WRX_UNCERTAIN
                and used.read_bytes() == stamp.encode("ascii")
                and record == {"job": stamp, "status": note}):
            return note, None
    except (OSError, ValueError):
        pass
    return st.WRX_UNCERTAIN, "verify_wrx_closed"


def execute(client, tid, source, app_factory):
    job = context(client, tid)
    claim(client.home, job)
    status = st.WRX_STOP
    try:
        data = source.read(16385)
        r.check(len(data) <= 16384, "Слишком большой ввод")
        spec = json.loads(data.decode("utf-8-sig"))
        expected, instance = inputs(spec)
        with tempfile.TemporaryDirectory(prefix="wrx-", dir=client.home) as tmp:
            folder = Path(tmp)
            port = prepare_copy(spec, folder)
            # Recheck the signed window and the current dispatch after all preparation.
            r.check(context(client, tid) == job, "Сменилось разрешение")
            with app_factory(folder, instance, port) as app:
                status = st.WRX_UNCERTAIN
                status = bounded(app, job, expected)
    except (OSError, ValueError, KeyError, IndexError, r.Error, zipfile.BadZipFile):
        if status != st.WRX_UNCERTAIN:
            status = st.WRX_STOP if status == st.WRX_STOP else INTERRUPTED
    save_result(client.home, job, status)
    return status


def main():
    r.check(os.name == "nt" and len(sys.argv) == 1 and sys.flags.isolated, "Только локальный сеанс")
    import wrx_windows
    office = Path(os.environ["LOCALAPPDATA"]) / "OshskyRelay-v1"
    home = office / "desk"
    tid = json.loads((home / "binding.json").read_bytes())["id"]
    client = r.Relay(home, True, None, paired_home=office)
    # No network here. Verify the office receiver's already downloaded signed records.
    client.box.files = json.loads((home / "seen.json").read_bytes())
    return execute(client, tid, sys.stdin.buffer, wrx_windows.Session)


if __name__ == "__main__":
    try:
        print(main())
    except Exception:
        # Never relay paths, raw input, IMEI or driver exceptions to the console.
        print(st.WRX_STOP)
        sys.exit(1)
