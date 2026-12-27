"""Package the stand viewer. Never put a session key, real records or logs in Git."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parent


def archive(record):
    readings = record["readings"]
    if not 1 <= len(readings) <= 5 or not all(
            re.fullmatch(r"\d\d:\d\d:\d\d", t) and type(n) is int and 0 <= n < 65536
            for t, n in readings):
        raise ValueError("Invalid sample list")
    time, count = readings[-1]
    frame = dict(time=time, counter=count, pressure=record["pressure"], target=record["target"], hz=record["hz"])
    if len(frame["hz"]) != 4 or not all(v is None or type(v) is int and 0 <= v <= 65535
                                        for v in [frame["pressure"], frame["target"], *frame["hz"]]):
        raise ValueError("Invalid readings")
    if not re.fullmatch(r"\d\d\.\d\d\.\d{4}", record["day"]):
        raise ValueError("Invalid date")
    def js(value):
        return json.dumps(value, ensure_ascii=True).replace('<', r'\u003c')
    return f"""
status('Сохранённые показания · {record["day"]}', 'Это запись по часам офисного ПК. Обновление отключено.');
show({js(frame)}, {js(readings[::-1])});
el('source').textContent={js(record["note"])};
"""


def build(record=None, *, personal=None):
    if personal is not None and (record is not None or not isinstance(personal, bytes)
                                 or len(personal) != 32 or not any(personal)):
        raise ValueError("Expected a personal 32-byte binding for a live viewer")
    page = (ROOT / "view.html").read_text(encoding="utf-8")
    script = (ROOT / "display.js").read_text(encoding="utf-8")
    if record is not None:
        script += archive(record)
        controls, connect = "", "'none'"
    else:
        controls = (ROOT / ("connect8.html" if personal is not None else "connect.html")).read_text(encoding="utf-8")
        connect = "https://ntfy.sh"
        args = ["node", "bundle.cjs"]
        if personal is not None:
            args.append("--personal")
        client = subprocess.check_output(args, cwd=ROOT).decode()
        # Embed the binding in memory, never on the command line or in the bundler.
        if personal is not None:
            if client.count("__PERSONAL_ROOT__") != 1:
                raise ValueError("Missing personal viewer template")
            client = client.replace("__PERSONAL_ROOT__", personal.hex())
        script += client
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    return (page.replace("__CONNECT__", connect).replace("__CONTROLS__", controls)
            .replace("__HASH__", digest).replace("__SCRIPT__", script))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("--archive", type=Path)
    args = cli.parse_args()
    data = json.loads(args.archive.read_text(encoding="utf-8")) if args.archive else None
    content = build(data)
    with args.output.open("xb") as out:
        out.write(content.encode())
