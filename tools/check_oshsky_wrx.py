"""Офлайн-проверка одного или двух сохранённых XML WRX. Значения не выводятся."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
from xml.parsers import expat


class UnknownFormat(ValueError):
    pass


def reject(*_):
    raise UnknownFormat()


def tag(element):
    return element.tag.split("}")[-1].casefold()


def read_export(data):
    # WRX Configuration Tool 2.3.1 uses a model with a JAXB parameters adapter.
    # Recognizing the structure alone cannot establish identity or a full USB read.
    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = reject
    parser.ExternalEntityRefHandler = reject
    parser.Parse(data, True)
    root = ET.fromstring(data)
    if tag(root) != "model":
        reject()
    groups = [node for node in root if tag(node) == "parameters"]
    if len(groups) != 1 or not len(groups[0]):
        reject()
    records = {}
    for item in groups[0]:
        if tag(item) != "parameter":
            reject()
        fields = {}
        for field in item:
            key = tag(field)
            if key in fields:
                reject()
            field.tail = None  # Formatting whitespace belongs to the parent.
            fields[key] = field.text or ""
        command = fields.get("command", "").strip()
        if not command or command in records:
            reject()
        # Keep raw and displayed values separate. Never print either.
        values = tuple((tag(f), ET.tostring(f, encoding="utf-8"))
                       for f in item if tag(f) in {"value", "sringrawvalue", "stringrawvalue", "rawvalue"})
        records[command] = values
    if not any(records.values()):
        reject()
    return records


def summary(first, second=None):
    records = read_export(first)
    result = {
        "scope": "offline_xml_only",
        "sha256": sha256(first).hexdigest(),
        "bytes": len(first),
        "parameters": len(records),
        "without_value_element": sum(not v for v in records.values()),
    }
    if second is not None:
        other = read_export(second)
        shared = records.keys() & other.keys()
        result.update(second_sha256=sha256(second).hexdigest(),
                      second_bytes=len(second), identical_bytes=first == second,
                      second_parameters=len(other),
                      only_first=len(records.keys() - other.keys()),
                      only_second=len(other.keys() - records.keys()),
                      changed_value_elements=sum(records[k] != other[k] for k in shared))
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("xml", type=Path)
    p.add_argument("repeat", type=Path, nargs="?")
    args = p.parse_args()
    try:
        if args.repeat and args.xml.samefile(args.repeat):
            raise UnknownFormat()
        result = summary(args.xml.read_bytes(), args.repeat.read_bytes() if args.repeat else None)
    except OSError:
        print("FILE_READ_ERROR", file=sys.stderr)
        return 2
    except (ValueError, expat.ExpatError, ET.ParseError, LookupError):
        print("CHECK_WRX_EXPORT_AND_DISTINCT_INPUTS", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    if args.repeat and not result["identical_bytes"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
