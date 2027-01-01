"""One synthetic MAIN receiver, after transport decoding. No network or device API.

A session and the arrival of a complete list are events from a trusted simulator.
The saved projection is diagnostic history, never permission to use a route.
"""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from uuid import uuid4
from xml.etree import ElementTree as ET


def _number(text, maximum):
    if not re.fullmatch(r"[1-9][0-9]{0,18}", text) or int(text) > maximum:
        raise ValueError("invalid number")
    return int(text)


def device_rows(payload):
    """Project the exercise's UTF-8 XML subset. Never save arbitrary XML fields."""
    if len(payload) > 131072 or b"<!" in payload or b"\0" in payload:
        raise ValueError("unsupported list")
    root = ET.fromstring(payload.decode("utf-8"))
    if root.tag != "deviceList" or not len(root):
        raise ValueError("expected nonempty list")
    rows = []
    ids, ports = set(), set()
    for node in root:
        if node.tag != "devices":
            raise ValueError("unexpected element")
        fields = {}
        for field in node:
            if field.tag not in ("id", "imei", "externalPort", "enabled", "type"):
                continue
            if field.tag in fields or len(field) or not field.text:
                raise ValueError("invalid field")
            fields[field.tag] = field.text
        key = _number(fields.get("id", ""), 2**63 - 1)
        imei = fields.get("imei", "")
        if not re.fullmatch(r"[0-9]{15}", imei):
            raise ValueError("invalid IMEI")
        port = _number(fields["externalPort"], 65535) if "externalPort" in fields else None
        if key in ids or (port is not None and port in ports):
            raise ValueError("ambiguous ID or port")
        ids.add(key)
        if port is not None:
            ports.add(port)
        enabled = fields.get("enabled")
        if enabled not in (None, "true", "false"):
            raise ValueError("invalid status")
        # Labels in this lab are synthetic. No assumption about vendor channel codes.
        rows.append(dict(id=key, imei=imei, port=port,
                         enabled=None if enabled is None else enabled == "true",
                         reported_type=fields.get("type")))
    return rows


class MemoryMain:
    """Single simulated group. Busy is an injected fact, not a discovery method."""

    def __init__(self, *, gateway_present):
        self.owner = "gateway" if gateway_present is True else "unknown"
        if gateway_present is False:
            self.owner = None
        self.logins = 0
        self.lists = 0

    def open(self):
        if self.owner is not None:
            raise RuntimeError("already occupied")
        self.owner = uuid4().hex
        self.logins += 1
        return self.owner

    def disconnect(self):
        self.owner = None


class ListClient:
    """Only the simulated recipient can compare a file to its last received list."""

    def __init__(self, main, directory):
        self.main = main
        self.directory = Path(directory)
        self.session = main.open()
        self.sequence = 0
        self._last = None

    def receive(self, payload):
        if self.main.owner != self.session:
            raise RuntimeError("expired session")
        self._last = None  # even a rejected update invalidates the previous copy
        self.main.lists += 1
        self.sequence += 1
        record = dict(requested_group="LAB-MAIN", session=self.session,
                      sequence=self.sequence, received_utc=datetime.now(timezone.utc).isoformat(),
                      devices=device_rows(payload))
        data = json.dumps(record, sort_keys=True).encode("utf-8")
        target = self.directory / f"{self.session}-{self.sequence}.json"
        temp = NamedTemporaryFile(dir=self.directory, delete=False)
        staging = Path(temp.name)
        try:
            with temp:
                temp.write(data)
            staging.replace(target)
        finally:
            staging.unlink(missing_ok=True)
        self._last = (target, data)
        return target

    def matches_last_receipt(self, path):
        """Exact local comparison only. Never infer liveness from a timestamp."""
        if self.main.owner != self.session or not self._last or path != self._last[0]:
            return False
        try:
            return path.read_bytes() == self._last[1]
        except OSError:
            return False
