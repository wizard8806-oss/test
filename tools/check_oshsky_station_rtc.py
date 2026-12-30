"""Feed the existing offline r1q replay into two synthetic RTC wire layouts.

Use private PDW and SKM copies. The spy records the original lab outputs,
without changing the saved program, its memory or synthetic timings.
"""
from datetime import datetime, timedelta
from pathlib import Path
import sys
from unittest.mock import patch

import check_oshsky_station_image as lab
from oshsky_gateway_lab.station_rtc import capture, decode, encode
from test_oshsky_station_image import compact28, unpack28


def verify(pdw, skm):
    if not __debug__:
        raise RuntimeError("Assertions required")
    raw = lab.checked(pdw, lab.CANDIDATE)
    part, codes = lab.indexed(raw)
    panel = lab.checked(skm, lab.PANEL)
    writers, _ = lab.check_space(part, codes, panel)
    bus = lab.bus_audit(codes, part["records"], include_sources=True)
    readers, _ = lab.dependencies(codes, bus)
    # The decoder only recognizes a subset of special registers. Negative
    # findings are limited to the contacts and external references checked.
    contacts = {f"M{i}" for i in range(1952, 1956)}
    rtc = {f"R{i}" for i in range(4128, 4136)}
    assert contacts.isdisjoint(readers.keys() | writers.keys())
    assert (contacts | rtc).isdisjoint(lab.panel_words(panel) | lab.opc_words().keys())
    assert {lab.short(k) for k in writers["R2840"]} == {"95.A100"}
    with patch.object(lab, "moves", wraps=lab.moves) as recorded:
        ticks, count, switches, _ = lab.replay(raw, codes, writers)
    assert count == recorded.call_count == 67
    transitions = unknown = 0
    for i, call in enumerate(recorded.call_args_list):
        _, row = call.args
        # Each replay publication is one virtual second apart. No source
        # timestamp or RTC health information was obtained from hardware.
        dt = datetime(2026,12,31,23,59,30) + timedelta(seconds=i)
        fields = (dt.second, dt.minute, dt.hour, dt.day, dt.month, dt.year-2000)
        flags = (0,0,1,0)
        stamp = capture(fields, fields, status_before=flags, status_after=flags)
        age_ds = None if row[3] == lab.UNKNOWN else row[3]*10
        words = unpack28(compact28(row, row[0], age_ds))[0]
        for compact in (True, False):
            parsed = decode(encode(words, stamp, compact=compact), compact=compact)
            assert parsed.stamp == dt
            # Invalid frequency raw payloads may be normalized to unknown.
            assert parsed.words[:8] == words[:8] and parsed.words[12:] == words[12:]
            for k in range(4):
                if (words[5] >> (7 + k*2)) & 3:
                    assert parsed.words[8+k] == words[8+k]
        unknown += age_ds is None
        transitions += i > 0 and dt.year != (dt-timedelta(seconds=1)).year
    assert unknown == switches + 1 and transitions == 1
    assert pdw.read_bytes() == raw and skm.read_bytes() == panel
    print(f"{ticks} scans, {count} replies per layout, {transitions} year change")
    print(f"{unknown} unknown pressure ages preserved, including {switches} switches")


if __name__ == "__main__":
    verify(*(Path(x) for x in sys.argv[1:]))
