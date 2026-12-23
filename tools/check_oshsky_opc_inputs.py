"""Offline only: compare the two saved PLC programs and simulate input changes.

Use the issued r1m.pdw and bench r1q.pdw, in that order. No OPC client,
equipment connection or program downloads. This cannot test a server queue.
"""
import argparse
import csv
import hashlib
import io
from pathlib import Path

from audit_oshsky_r1m import BINDINGS, BINDINGS_SHA, PDW, checked, indexed
from prepare_oshsky_r1q import CANDIDATE
from test_oshsky_remote_control_native import LocalStation, check as check_commands
from test_oshsky_reset_source import exercise as check_resets


def check_map():
    raw = BINDINGS.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != BINDINGS_SHA:
        raise ValueError("Unreviewed bindings")
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    writable = [r for r in rows if r["permission"] != "ReadOnly"]
    assert len(rows) == 117 and len(writable) == 5
    assert all((r["permission"], r["device_type"], r["words"]) ==
               ("ReadWrite", "uint16", "1") for r in writable)
    assert {r["item"].split(".")[-1]: int(r["pdu"]) for r in writable} == {
        "PressureSP_Command": 2100, "RemotePrepare": 3640, "RemoteConfirm": 3641,
        "ResetScadaPrepare": 3792, "ResetScadaConfirm": 3793,
    }


def setpoint_history(nets, samples):
    # Only the copy, edit detection, last edit and display mirror. No PI job,
    # drive logic, operator interaction or changes to retained hardware data.
    keys = ("10.03 | PRESSURE_SETPOINT#1", "65.J13 | AUTO_PI_EDIT_CHANGED#1",
            "65.J14 | AUTO_PI_EDIT_PRESSURE#1", "95.A001 | HMI_TREND_SETPOINT#1")
    cpu = LocalStation()
    history = []
    for sample in samples:
        if sample is not None:
            cpu.regs["R", 2100] = sample
        for k in keys:
            cpu.execute(nets[k])
        assert not cpu.transmissions and not any(k == "Y" for k, _ in cpu.bits)
        value = cpu.regs["R", 2100]
        assert cpu.regs["R", 110] == cpu.regs["R", 2360] == cpu.regs["D", 692] == value
        history.append((value, cpu.bits["M", 980]))
    return history


def check_setpoint(nets):
    # Compare silence, duplicate latest sample and a delayed earlier sample.
    for old, new in ((300, 310), (310, 300)):
        prefix = [(old, True), (new, True)]
        for incoming, expected in ((None, (new, False)), (new, (new, False)), (old, (old, True))):
            assert setpoint_history(nets, (old, new, incoming)) == prefix + [expected]


def main():
    if not __debug__:
        raise RuntimeError("Run with Python assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("r1m", type=Path)
    parser.add_argument("r1q", type=Path)
    args = parser.parse_args()
    check_map()
    versions = [("r1m", args.r1m, PDW), ("r1q", args.r1q, CANDIDATE)]
    programs = [checked(path, sha) for _, path, sha in versions]
    source, bench = [indexed(raw)[1] for raw in programs]
    assert set(source) - set(bench) == {"65.CNF026", "65.CNF027"}
    assert list(bench) == [k for k in source if k in bench]
    assert all(source[k] == body for k, body in bench.items())
    for (name, path, _), raw, nets in zip(versions, programs, (source, bench)):
        check_setpoint(nets)
        print(name, "six input histories passed. The late older value changed the mirror.")
        check_commands(path)
        print(name, "command ticket, expiry and boot checks passed")
        check_resets(raw)
    print("PLC networks only. No evidence of a write by MasterOPC or a change at the plant.")


if __name__ == "__main__":
    main()
