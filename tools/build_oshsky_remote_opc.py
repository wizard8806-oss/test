"""Prepare a separate 117-tag OPC profile; never import or start a poller."""
import argparse
from pathlib import Path
from copy import copy
import hashlib
from zipfile import ZipFile

from build_oshsky_remote_scada import TAGS, WRITABLE
from build_oshsky_selective_opc import build as append_tags, tags_at

SOURCE = "8b9152bc50d547aef1f842eb010b5613f63129fffa9a52bcbfc8f4f4d0a098ac"


SAVED_117 = "264ea947309fe7d4d82615675b44858956e5141a69d8419e4d441f62243b8375"

def validate_remote_tags(tags):
    if "RemoteAutoHold" in tags:
        raise ValueError("Obsolete native alias: RemoteAliveCounter is required")
    for name,address in TAGS.items():
        tag=tags.get(name,{})
        expected="ReadWrite" if name in WRITABLE else "ReadOnly"
        if (tag.get("Address")!=str(address) or tag.get("Access")!=expected
                or tag.get("TypeInDevice")!="uint16"
                or tag.get("Region")!="HOLDING_REGISTERS"):
            raise ValueError("Missing or incompatible remote tag: "+name)

    allowed_writes={"PressureSP_Command":2100,"ResetScadaPrepare":3792,
                    "ResetScadaConfirm":3793,"RemotePrepare":3640,"RemoteConfirm":3641}
    for name,tag in tags.items():
        if tag.get("Access")!="ReadWrite":
            continue
        if (name not in allowed_writes or tag.get("Address")!=str(allowed_writes[name])
                or tag.get("TypeInDevice")!="uint16"
                or tag.get("Region")!="HOLDING_REGISTERS"):
            raise ValueError("Unreviewed writable endpoint or alias: "+name)

def rename_saved_tag(data):
    old=b'"RemoteAutoHold"'
    if data.count(old)!=1 or b'"RemoteAliveCounter"' in data:
        raise ValueError("Expected one old heartbeat alias and no new alias")
    return data.replace(old,b'"RemoteAliveCounter"')

def upgrade_saved_native(source, output):
    source,output=Path(source),Path(output)
    raw=source.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=SAVED_117:
        raise ValueError("Expected preserved native OPC117")
    old=tags_at(source)
    if len(old)!=117 or old["RemoteAutoHold"]["Address"]!="3648":
        raise ValueError("Saved OPC117 differs")
    with ZipFile(source) as z,ZipFile(output,"x") as out:
        changed=0
        for item in z.infolist():
            data=z.read(item)
            if item.filename.lower().endswith(".mbc"):
                data=rename_saved_tag(data)
                item=copy(item)
                item.filename=output.with_suffix(".mbc").name
                changed+=1
            out.writestr(item,data)
    new=tags_at(output)
    validate_remote_tags(new)
    if changed!=1 or set(new)!=set(old)-{"RemoteAutoHold"}|{"RemoteAliveCounter"}:
        raise ValueError("Unexpected tag inventory")
    for name,tag in old.items():
        if name!="RemoteAutoHold" and new[name]!=tag:
            raise ValueError("Unrelated native tag changed: "+name)
    if source.read_bytes()!=raw:
        raise ValueError("Source changed")
    return len(new)

def build(source, output):
    count=append_tags(source, output, SOURCE, 107, TAGS, WRITABLE)
    validate_remote_tags(tags_at(output))
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--upgrade-saved-native",action="store_true")
    args = parser.parse_args()
    operation=upgrade_saved_native if args.upgrade_saved_native else build
    print(operation(args.source, args.output))
