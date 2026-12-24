"""Fixed diagnostic reads for the isolated Oshsky bench, FATEK Appendix 1.

The caller identifies and exclusively opens the programmer. This module never
selects or opens a device, drives Port 3, retries, or changes PLC state.
"""
import re


MARKERS = {"R02554": 32, "R02329": 27110, "R02509": 27401,
           "R03610": 27428, "R03642": 27432, "R03780": 27429}
STOP = ("X0008", "X0009", "WY0000", "M0360", "M0361", "M0362", "M0363",
        "R02300", "R02306", "R03640", "R03641", "R03643", "R03644",
        "R03781", "R03790", "R03791", "R03792", "R03793", "R02853")
COMMON = (*MARKERS, *STOP, "R02840", "R03651", "D00300", "D00301")
SETUP = COMMON + ("R04043", "R04045", "R04044", "R04047", "D04043")
SAMPLE = COMMON + ("R03630",) + tuple(
    f"R{n:05d}" for n in (*range(2500, 2509), *range(2510, 2514), *range(3611, 3628))
)

# Keep the same 60-element limit as SAMPLE and all the common interlocks.
RUN = ("M0740", "M1200", "M1201", "M1202", "M1203")
PROTECTION = (COMMON + ("X0001", "X0002", "X0003", "X0004", "M0620", "R00130")
              + RUN + tuple(f"M{n+i:04d}" for n in (610, 1559, 408) for i in range(4))
              + tuple(f"R{n+i:05d}" for n in (2510, 3624) for i in range(4)))


def _lrc(prefix):
    # FATEK sums the ASCII octets including STX, without complementing.
    return b"%02X" % (sum(prefix) & 255)


def _widths(keys):
    if keys is not SETUP and keys is not SAMPLE and keys is not PROTECTION:
        raise ValueError("unknown bench profile")
    return tuple(1 if key.startswith(("X", "M")) else 4 for key in keys)


def request(keys):
    _widths(keys)
    prefix = b"\x020148%02X" % len(keys) + "".join(keys).encode("ascii")
    return prefix + _lrc(prefix) + b"\x03"


def reply_length(keys):
    return 9 + sum(_widths(keys))


def decode(keys, raw):
    if type(raw) is not bytes or len(raw) != reply_length(keys):
        raise ValueError("bad response length")
    if not raw.startswith(b"\x0201480") or raw[-1:] != b"\x03" or raw[-3:-1] != _lrc(raw[:-3]):
        raise ValueError("bad framing, station, command, status or checksum")
    result = {}
    pos = 6
    for name, width in zip(keys, _widths(keys)):
        field = raw[pos:pos+width]
        if not re.fullmatch(b"[01]" if width == 1 else b"[0-9A-F]{4}", field):
            raise ValueError("bad component value")
        result[name] = int(field, 16)
        pos += width
    return result


def read_once(port, programmer, keys):
    """Read a single solicited reply on the already verified 7E1 programmer."""
    frame = request(keys)
    if (not port.is_open or port.port != programmer or
            (port.baudrate, port.bytesize, port.parity, port.stopbits) != (9600, 7, "E", 1)
            or port.xonxoff or port.rtscts or port.dsrdtr
            or not 0 < (port.timeout or 0) <= 2 or not 0 < (port.write_timeout or 0) <= 2):
        raise ValueError("wrong programmer or serial settings")
    if port.in_waiting or port.out_waiting:
        raise OSError("programmer busy")
    if port.write(frame) != len(frame):
        raise OSError("partial read request")
    values = decode(keys, port.read(reply_length(keys)))
    if port.in_waiting:
        raise OSError("unexpected extra data")
    if any(values[k] != v for k, v in MARKERS.items()):
        raise ValueError("unexpected map")
    if any(values[k] for k in STOP):
        raise ValueError("selector, outputs or command state")
    if keys is PROTECTION and any(values[k] for k in RUN):
        raise ValueError("RUN permission or request")
    return values
