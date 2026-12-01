"""Add read-only remote-contract visibility to a separate saved HMI r1c.

Existing HMI manual commands, reset WORD transfers and mute are unchanged.
Only the two obsolete external-sound mode cells are replaced in the capture
page; the shared alarm/mute capture and the entire Main are retained.
"""
import argparse
import hashlib
from pathlib import Path
import re
import struct

from build_native_merge_r16 import macro_mirrors
from build_oshsky_selective_hmi import record, positioned, qs, word
from build_oshsky_sound_transfer import address
from prepare_telemetry_hmi_r19 import replace_records
from verify_oshsky_reset_hmi_words import verify

SOURCE = "aa405a27188264935f9a990e43abc5620b7c6626ceaa188f75a39e08c09c7f9d"
STATUS = ["Нет свежей связи с ПЛК", "Пуск/Стоп: другая версия ПЛК",
          "Пуск/Стоп: сервис готов", "Ожидается подтверждение SCADA",
          "Заявка принята, RUN читать отдельно", "Пуск/Стоп: отказ ПЛК"]
MACRO = """
static void OshRemoteContract(IN *p)
{
    static unsigned short primed, moving, previous, lastSecond;
    unsigned short now=InfoBCD(LocalWord[60000]);
    unsigned short hb=OshRemoteStatus[8];
    unsigned short good=LocalBit[60107] && MapVersion==32u
        && OshContract[0]==27110u && CascadeBlock[0]==27402u && now<60u;
    if (!good) { primed=0; moving=0; }
    else if (!primed) { primed=1; moving=0; previous=hb; lastSecond=now; }
    else if (hb!=previous) { previous=hb; lastSecond=now; moving=1; }
    else if ((now+60u-lastSecond)%60u>=3u) moving=0;
    LocalWord[54800]=0u;
    if (good && moving) {
        if (OshRemoteStatus[2]!=27432u) LocalWord[54800]=1u;
        else if (OshRemoteStatus[3]==0u) LocalWord[54800]=2u;
        else if (OshRemoteStatus[3]==1u) LocalWord[54800]=3u;
        else if (OshRemoteStatus[3]==5u) LocalWord[54800]=4u;
        else if (OshRemoteStatus[3]==6u) LocalWord[54800]=5u;
        else LocalWord[54800]=1u;
    }
}
"""


def build(source):
    raw = Path(source).read_bytes()
    if hashlib.sha256(raw).hexdigest() != SOURCE:
        raise ValueError("Expected the saved native r1c")
    original, mirror = macro_mirrors(raw)
    if original != mirror or raw.count(original) != 2:
        raise ValueError("Macro mirrors differ")
    code = original[4:].decode("utf-16-be").replace("\r", "")
    if qs("LW54800") in raw or re.search(r"\b54800\b", code):
        raise ValueError("Local status cell already occupied")
    if code.count("void Macro_main(IN *p)") != 1 or code.count("    OshSelectiveReset(p);") != 1:
        raise ValueError("Unexpected original macro")
    code = code.replace("void Macro_main(IN *p)", MACRO+"\nvoid Macro_main(IN *p)")
    code = code.replace("    OshSelectiveReset(p);", "    OshSelectiveReset(p);\n    OshRemoteContract(p);")
    macro = qs(code.replace("\n", "\r\n"))
    changes = [(m.start(), original, macro) for m in re.finditer(re.escape(original), raw)]
    at = raw.index(qs("AlarmWords")+qs("Batch 16-Bit Unsigned Int"))-4
    if raw[at:at+4] != word(9):
        raise ValueError("Expected nine native macro variables")
    changes.append((at, word(9), word(10)))
    row_at = raw.index(qs("BootAck")+qs("16-Bit Unsigned Int"))
    row = (qs("OshRemoteStatus")+qs("Batch 16-Bit Unsigned Int")+qs("20")
           +qs("R")+address("R", 3640)+bytes(4))
    changes.append((row_at, b"", row))
    at = raw.index("AlarmWords#".encode("utf-16-be"))-4
    size = int.from_bytes(raw[at:at+4], "big")
    old = raw[at:at+4+size]
    packed = old[4:].decode("utf-16-be")
    entry = "OshRemoteStatus#Batch 16-Bit Unsigned Int#20#R#R#3640#0:Fatek FB Series:6#1#"
    if packed.count("BootAck#16-Bit Unsigned Int") != 1:
        raise ValueError("Packed variables differ")
    changes.append((at, old, qs(packed.replace("BootAck#16-Bit Unsigned Int", entry+"BootAck#16-Bit Unsigned Int"))))
    # Change only reviewed UI records. Preserve the shared sound capture.
    lo, obj, a, z, values = record(raw, 22, "SB62173")
    changes.append((lo, obj, obj.replace(qs("Захват ПЛК / CL50"), qs("Захват ПЛК / звук"))))
    lo, obj, a, z, values = record(raw, 23, "Text62132")
    changes.append((lo, obj, obj.replace(qs("Режим CL50 до"), qs("Пуск/Стоп SCADA"))))
    removed = ["Text62134", "ND62135"]
    # These thirteen rows describe only the removed external Port2 worker.
    # Keep the last row (R3605 mute generation) and the shared capture columns.
    for index in range(13):
        removed += ["Text"+str(62144+2*index), "ND"+str(62145+2*index)]
    for name in removed:
        lo, obj, a, z, values = record(raw, 23, name)
        changes.append((lo, obj, b""))
    old_at, old_obj, _, _, _ = record(raw, 23, "ND62133")
    _, template, a, z, values = record(raw, 24, "MD64009")
    always = record(raw, 24, "Text63205")[4][2]
    values = values[:80]
    values[2] = always
    values[22:25] = ["LW54800", "LW54800#0#1#100#54800#LW#1#", str(len(STATUS))]
    for _ in STATUS:
        values += ["0", "38+52+63", "38+52+63", "38+52+63"]
    values += ["0"]
    for _ in STATUS:
        values += ["244+247+248", "0", "14"]
    for label in STATUS:
        for _ in range(5):
            values += ["14", label, "Arial"]
    new_name = "MD65001"
    if qs(new_name) in raw:
        raise ValueError("Native identity collision")
    values = [new_name if v == "MD64009" else v for v in values]
    tail = template[z:]
    old_uid = str(int(struct.unpack(">d", tail[-8:])[0]))
    tail = tail[:-8].replace(qs(old_uid), qs("65001"))+struct.pack(">d", 65001)
    item = (positioned(template[:a], (570, 322, 438, 52), 14)
            +word(len(values))+b"".join(qs(v) for v in values)+tail)
    changes.append((old_at, old_obj, item.replace(qs("MD64009"), qs(new_name))))
    at = raw.index(qs("Screen23")+b"\xff"*4)+len(qs("Screen23"))+4
    count = raw[at:at+4]
    changes.append((at, count, word(int.from_bytes(count, "big")-len(removed))))
    output = replace_records(raw, changes)
    verify(output)
    if tuple(macro_mirrors(output)) != (macro, macro):
        raise ValueError("New macro mirrors differ")
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    data = build(args.source)
    with args.output.open("xb") as out:
        out.write(data)
    print(len(data), hashlib.sha256(data).hexdigest())
