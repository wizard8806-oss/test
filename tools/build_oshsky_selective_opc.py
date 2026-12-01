"""Create a separate SCADA reset profile from the active, verified OPC90 file."""
from copy import copy
import hashlib
import json
import re
from pathlib import Path
from zipfile import ZipFile

from review_masteropc_process_tags_01 import review

SOURCE = "ba567d2342786b88c55f15f469701fca1008c29f913629a22758553022b1ceef"
TAGS = {
    "ResetVersion": 3780, "ResetPhase": 3781, "ResetSource": 3782, "ResetDrive": 3783,
    "ResetTicket": 3784, "ResetInitialFault": 3785, "ResetReason": 3786,
    "ResetVerifiedFromSeq": 3787, "ResetReplyStatus": 3788, "ResetReplyStationFunction": 3789,
    "ResetScadaPrepare": 3792, "ResetScadaConfirm": 3793, "ResetScadaReply": 3795,
    "ResetInhibit1":3796, "ResetInhibit2":3797, "ResetInhibit3":3798, "ResetInhibit4":3799,
}
WRITABLE = {"ResetScadaPrepare", "ResetScadaConfirm"}


def tags_at(path):
    return {t["path"].split(".")[-1]: t for t in review(path)["codex_tags"]}


def build(source, output, source_sha=SOURCE, baseline_count=90, tags=TAGS, writable=WRITABLE):
    source, output = Path(source), Path(output)
    if hashlib.sha256(source.read_bytes()).hexdigest() != source_sha:
        raise ValueError("Expected Oshsky OPC90 gap16/max28")
    old = tags_at(source)
    if len(old)!=baseline_count or old.keys() & tags.keys():
        raise ValueError("The 90-tag baseline differs")
    if {str(n) for n in tags.values()} & {t["Address"] for t in old.values()}:
        raise ValueError("Overlapping OPC addresses")
    with ZipFile(source) as archive, ZipFile(output, "x") as dest:
        found = 0
        for item in archive.infolist():
            data = archive.read(item)
            if item.filename.lower().endswith(".mbc"):
                content = data.decode("cp1251")

                def template(name):
                    pos = content.index('"'+name+'"')
                    before = list(re.finditer(r'"tag"\s*:\s*\{', content[:pos]))[-1].end()-1
                    obj, used = json.JSONDecoder().raw_decode(content[before:])
                    if obj["NameInTree"] != name or obj["TypeInDevice"] != "uint16":
                        raise ValueError("Native OPC template differs")
                    return obj, before + used

                ro, pos = template("Vfd1FreqRaw")
                rw, _ = template("PressureSP_Command")
                if ro["Access"]!="ReadOnly" or rw["Access"]!="ReadWrite":
                    raise ValueError("Baseline access differs")
                extra = []
                for name, address in tags.items():
                    t = dict(rw if name in writable else ro, NameInTree=name, Address=str(address))
                    if t["EnableProgramAfterTagRead"]!="False" or t["EnableProgramBeforeTagWrite"]!="False":
                        raise ValueError("Unexpected automatic script on reset endpoint")
                    extra.append('"tag":'+json.dumps(t, ensure_ascii=False))
                data = (content[:pos]+","+",".join(extra)+content[pos:]).encode("cp1251")
                # MasterOPC opens the descriptor with the same stem as the MBP.
                item = copy(item)
                item.filename = output.with_suffix(".mbc").name
                found += 1
            dest.writestr(item, data)
    with ZipFile(output) as archive:
        descriptors = [n for n in archive.namelist() if n.lower().endswith(".mbc")]
        if descriptors != [output.with_suffix(".mbc").name]:
            raise ValueError("Native descriptor does not match the saved profile name")
    after = tags_at(output)
    if found!=1 or after.keys()!=old.keys() | tags.keys() or any(after[n]!=t for n,t in old.items()):
        raise ValueError("Unexpected change outside new reset endpoints")
    for name,n in tags.items():
        if after[name]["Address"]!=str(n) or after[name]["Access"]!=("ReadWrite" if name in writable else "ReadOnly"):
            raise ValueError("Unexpected reset tag "+name)
    return len(after)
