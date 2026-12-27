"""Offline checks for the 27 December summary. No connection to any device.

The timing experiment uses generated FC03 replies, not private traffic. A
simple silence-based separator is one hypothesis, not the MasterOPC parser.
Run with python3 -B from a checkout of this repository.
"""

import csv
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = next(d for d in (Path.cwd(), *HERE.parents)
            if (d / "tools/oshsky_night_log.py").is_file())
sys.path.insert(0, str(ROOT / "tools"))
from oshsky_night_log import crc16


def totals(rows):
    """Aggregate window counts without presenting overlapping windows as rates."""
    return tuple(sum(int(r[k]) for r in rows)
                 for k in ("rx_count", "rx_1b", "rx39_gaps_ge15s", "tx8_gaps_ge8s",
                           "tx8_ge8s_sum_ms"))


def check_windows():
    with (HERE / "office-windows.csv").open(encoding="utf-8", newline="") as source:
        data = list(csv.DictReader(source))
    assert len(data) == 20
    windows = {(r["station"], r["from_local"]): r for r in data}
    assert len(windows) == len(data)
    for r in data:
        assert r["window_s"] == "300"
        assert r["group"] == windows["bench", r["from_local"]]["group"]
        assert 0 <= int(r["rx_1b"]) <= int(r["rx_count"])
        assert (int(r["rx39_max_ms"]) >= 15000) == (int(r["rx39_gaps_ge15s"]) > 0)
        assert int(r["tx8_ge8s_sum_ms"]) >= 8000 * int(r["tx8_gaps_ge8s"])
    bench = [r for r in data if r["station"] == "bench"]
    kut = [r for r in data if r["station"] == "kut"]
    peaks, back, gaps = ([r for r in kut if r["group"] == group]
                         for group in ("visible_vfd2", "background", "gap_no_clear_peak"))
    assert (len(peaks), len(back), len(gaps)) == (4, 4, 2)
    assert totals(peaks) == (2230, 43, 20, 24, 267328)
    assert totals(back) == (3024, 0, 5, 2, 31080)
    assert totals(gaps) == (1157, 34, 9, 18, 211369)
    assert totals(bench) == (7688, 0, 0, 1, 15473)
    assert [r["from_local"] for r in data if r["coverage_note"]] == ["11:50:30"]
    assert totals([r for r in peaks if not r["coverage_note"]]) == (1877, 31, 14, 17, 190684)
    assert totals([r for r in back if r["from_local"] != "11:55:30"]) == (2397, 0, 1, 1, 15516)
    print("Gateway table verified. All intervals are assigned by their left endpoint.")


def make_reply(n):
    assert 1 <= n <= 28
    payload = bytes([1, 3, n * 2]) + bytes(range(2 * n))
    return payload + crc16(payload).to_bytes(2, "little")


def first_group(portions, timeout):
    """A candidate consists of all pieces until the first long silence."""
    last_t, data = portions[0]
    for t, piece in portions[1:]:
        assert t >= last_t
        if t - last_t > timeout:
            break
        data += piece
        last_t = t
    return data


def valid(candidate, n):
    return (len(candidate) == 5 + 2 * n and candidate[:3] == bytes([1, 3, n * 2])
            and crc16(candidate) == 0)


def test_examples():
    # 15:00:45 and 15:02:51. Timestamps match Gateway offsets.
    # The two expected sizes are hypothetical. An exact request is unavailable.
    for n, t1, t2, t3 in [(6, 75, 274, 6145), (26, 92, 273, 9033)]:
        reply = make_reply(n)
        extra = bytes([0x7e])
        broken = reply[:-1] + bytes([reply[-1] ^ 1])
        # The split control intentionally uses one byte LESS in its second piece.
        cases = {
            "whole": [(t2, reply)],
            "split": [(t1, reply[:1]), (t2, reply[1:])],
            "extra": [(t1, extra), (t2, reply), (t3, extra)],
            "bad_crc": [(t2, broken)],
        }
        for timeout in (100, 250, 500):
            result = {key: valid(first_group(pieces, timeout), n)
                      for key, pieces in cases.items()}
            assert result == {"whole": True, "split": timeout >= t2-t1,
                              "extra": False, "bad_crc": False}
            print(f"reply={len(reply)} bytes, gap={t2-t1} ms, threshold={timeout} ms", result)
    assert not any(valid(bytes(58), n) for n in range(1, 29))
    # Every full normal reply must have odd length from 7 to 61 for this profile.
    assert all(len(make_reply(n)) in range(7, 62, 2) for n in range(1, 29))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O to enable checks")
    check_windows()
    test_examples()
