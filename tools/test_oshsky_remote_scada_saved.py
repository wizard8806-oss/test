"""Check the saved native r6 against preserved r5a without starting a Server."""
import argparse
from pathlib import Path
import struct

from build_native_operator_console_01 import string
from build_oshsky_remote_scada import BUTTONS, TAGS
from build_oshsky_selective_scada import RESET_BUTTONS, with_reset_operator_access
from patch_oshsky_scada_radio_reader import parse_scripts
from verify_scada_variable_metadata_native import Layout


def normalized_pages(raw, pointer_values=None):
    """Ignore only runtime component pointers reassigned by native Save As.

    Persistent page/event IDs, geometry, captions, rights and every other byte
    remain part of the comparison. The custom Operator ACL is 14 bytes.
    """
    pos = 0

    def read(fmt):
        nonlocal pos
        value = struct.unpack_from("<"+fmt, raw, pos)[0]
        pos += struct.calcsize("<"+fmt)
        return value

    def text(wide=False):
        nonlocal pos
        size = read("I")*(2 if wide else 1)
        assert 0 <= size <= 100000 and pos+size <= len(raw)
        value = raw[pos:pos+size]
        pos += size
        return value

    next_id, count = read("q"), read("I")
    pages = []
    for page_index in range(count):
        start = pos
        text(); text(True); read("q")
        pointers = [pos]; read("I")
        for fmt in ("q", "q", "q", "I", "I", "B", "I"):
            read(fmt)
        assert read("I") == 1
        text(); text(True); read("q")
        read("I"); read("I"); text()
        pointers.append(pos)
        for fmt in ("I", "q", "q", "I", "I", "B", "I"):
            read(fmt)
        object_count = read("I")
        for object_index in range(object_count):
            kind = read("H")
            if kind == 10:
                # Saved r5a's sole native TrendViewer1 is the last object on
                # Charts. Its reviewed body is 302 bytes, including its native
                # period selection. Compare all of it except the common UID.
                assert page_index == 4 and object_index == object_count-1
                assert text() == b"TrendViewer1"
                pointers.append(pos+107)
                pos += 302
                assert raw.startswith(string("PageUiSettings"), pos)
                continue
            assert kind == 4, (page_index, object_index, pos-2, kind)
            text()
            body = pos
            mode, rights_count = struct.unpack_from("<BI", raw, body+62)
            if mode == 0:
                assert rights_count == 0
                extra = 0
            else:
                assert mode == 3 and rights_count == 1
                assert raw[body+62:body+76] == struct.pack("<BIqB", 3, 1, 0, 0)
                extra = 9
            pointers.append(body+107+extra)
            pos += 141+extra
            text(True)
            pos += 9
        normalized = bytearray(raw[start:pos])
        for pointer in pointers:
            if pointer_values is not None:
                pointer_values.append(struct.unpack_from("<I", raw, pointer)[0])
            normalized[pointer-start:pointer-start+4] = bytes(4)
        pages.append(bytes(normalized))
    assert pos == len(raw) and next_id > 0
    return pages


def verify_later_runtime_pointers(old, new, kind):
    """Save As assigns these pointers after the newly added page (192 bytes)."""
    assert len(old) == len(new)
    first_offset, count = (99, 25) if kind == "Trends.str" else (183, 101)
    first = struct.unpack_from("<I", old, first_offset)[0]
    normalized = bytearray(new)
    for uid in range(first, first+4*count, 4):
        marker = struct.pack("<I", uid)+(b"\xff"*8 if kind == "Windows.swn" else b"")
        assert old.count(marker) == 1
        pos = old.index(marker)
        assert struct.unpack_from("<I", new, pos)[0] == uid+192
        struct.pack_into("<I", normalized, pos, uid)
    assert bytes(normalized) == old, kind+" changed outside reviewed runtime pointers"


def check(source, saved):
    source, saved = Path(source), Path(saved)
    old_pages = (source/"Pages.spg").read_bytes()
    pages = (saved/"Pages.spg").read_bytes()
    assert struct.unpack_from("<qI", pages) == (12, 8)
    old_ids, new_ids = [], []
    assert normalized_pages(pages, new_ids)[:7] == normalized_pages(old_pages, old_ids), "Existing seven pages changed"
    assert new_ids[:len(old_ids)] == [uid+40 for uid in old_ids]
    assert pages.count(string("PageRemoteControl")) == 1
    buttons = [b[0] for b in BUTTONS]+["RemoteConfirmButton"]
    assert with_reset_operator_access(pages, [*RESET_BUTTONS, *buttons]) == pages
    old_rows = parse_scripts((source/"Scripts/Scripts.ssc").read_bytes())
    rows = parse_scripts((saved/"Scripts/Scripts.ssc").read_bytes())
    assert len(rows) == 107
    by_name = {name: (ident, head, lines) for ident, name, head, lines in rows}
    allowed = {"StationDiagnostics", "StationDiagnosticsTimer", "OperatorConsole"}
    for ident, name, head, lines in old_rows:
        assert by_name[name][0] == ident
        if name not in allowed:
            assert by_name[name][2] == lines, "Old event body changed: "+name
    for name, _, code in BUTTONS:
        body = "\n".join(by_name[name+"_Event"][2])
        assert f"OshRemotePrepare({code},GetClientName,GetUserName,GetUserID);" in body
    connected = by_name["RemoteConnected_Event"]
    assert connected[1][:2] == bytes.fromhex("0102")
    assert "OshRemoteClientConnected;" in "\n".join(connected[2])
    variables = {v["name"]: v for v in Layout((saved/"Variables.svr").read_bytes()).run().records}
    for name in TAGS:
        v = variables[name]
        assert v["external"] and not v["offset"] and not v["scaling"]
        assert v["address"] == "codex.Device1."+name
    compiled = (saved/"Scripts/Compiled/program.exs").read_bytes()
    assert "OshRemotePrepare".encode("utf-16le") in compiled
    assert "OshRemoteConfirm".encode("utf-16le") in compiled
    for name in ("Servers.ssr", "Groups.seg"):
        assert (source/name).read_bytes() == (saved/name).read_bytes(), name+" changed"
    for name in ("Trends.str", "Windows.swn"):
        verify_later_runtime_pointers((source/name).read_bytes(), (saved/name).read_bytes(), name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("saved", type=Path)
    args = parser.parse_args()
    check(args.source, args.saved)
    print("PASS native r6: seven original pages, old events, 11 Operator click targets, 10 bindings, compiled remote procedures")
