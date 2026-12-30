"""Build private, loopback-only MBPs for a two-node midnight trial. No OPC launch."""
import argparse
from copy import deepcopy
import hashlib
import io
from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "oshsky_gateway_lab"

from . import build_late_profiles as lab

PORTS = ("46170", "46171")
SIZES = (32, 62)


def _compact(source):
    # build() checks the original RO117 hash before parsing. verify() checks
    # the single-node shell, every tag and the absence of alternate routes.
    compact = lab.build(source, lab.COMPACT)
    lab.verify(compact, lab.COMPACT)
    with ZipFile(io.BytesIO(compact)) as z:
        root = lab.parse(z.read(z.namelist()[0]))
        companion = z.read("file1")
    node = root["node"]
    device = node["device"]
    for record, expected in (
        (root, dict(OPCDANotActiveTags="False", OPCUANotClients="False", CreateLogFile="True", LogTrace="True")),
        (node, dict(Enabled="True", CountAttemptConnection="1", EnableBreakingConnection="False",
                    SourceCodeScript="", RemoteIp="127.0.0.1")),
        (device, dict(Enabled="True", ReadingInterval="1000", TReadingInterval="ms",
                      BReadingInterval="0", TBReadingInterval="ms", PreambulaEnable="False",
                      SourceCodeScript="", OwnerIp="127.0.0.1")),
    ):
        lab.require(expected.items() <= record.items())
    lab.require(all(tag["SourceCodeRead"] == tag["SourceCodeWrite"] == ""
                    and tag["IEC104_Write"] == "false" for tag in device["tag"]))
    return root, companion


def build(source, size):
    """Twin32 is asymmetric. Twin62 needs a license allowing at least 62 tags."""
    lab.require(type(size) is int and size in SIZES)
    root, companion = _compact(source)
    root["Comment"] = f"ISOLATED LAB ONLY - Twin{size} - FC03 READ ONLY"
    root["node"] = [deepcopy(root["node"]), root["node"]]
    for node, name, port in zip(root["node"], ("A", "B"), PORTS, strict=True):
        node["NameInTree"] = name
        for prefix in ("", "R1", "R2", "R3"):
            node[prefix + "IPPort"] = port
        device = node["device"]
        # Start polling when a tester enters RunTime. No host startup settings.
        device["StartNow"] = "True"
        if name == "A" and size == 32:
            counter, = (tag for tag in device["tag"] if tag["Address"] == "2840")
            device["tag"] = [counter]

    data = io.BytesIO()
    with ZipFile(data, "w") as z:
        for name, content in ((f"Twin{size}.mbc", lab.encode(root).encode("cp1251")),
                              ("file1", companion)):
            item = ZipInfo(name, (2026, 12, 30, 0, 0, 0))
            item.create_system = 0
            z.writestr(item, content, compress_type=ZIP_DEFLATED)
    return data.getvalue()


def verify(data, size, source):
    """Require an exact local rebuild, including companion bytes and repeated keys."""
    lab.require(data == build(source, size))
    with ZipFile(io.BytesIO(data)) as z:
        lab.require(z.namelist() == [f"Twin{size}.mbc", "file1"] and not z.testzip())
        raw = z.read(z.namelist()[0])
    lab.require(raw.count(b'"node":') == 2 and raw.count(b'"tag":') == size)
    lab.require(b"50007" not in raw and b"50008" not in raw)
    nodes = lab.parse(raw)["node"]
    for node, name, port in zip(nodes, ("A", "B"), PORTS, strict=True):
        lab.require(node["NameInTree"] == name)
        lab.require(all((node[p + "IPAddress"], node[p + "IPPort"]) == ("127.0.0.1", port)
                        for p in ("", "R1", "R2", "R3")))
        device = node["device"]
        lab.require(device["StartNow"] == "True")
        tags = device["tag"]
        case = "one" if name == "A" and size == 32 else lab.COMPACT
        if not isinstance(tags, list):
            tags = [tags]
        lab.require([(int(t["Address"]), t["TypeInDevice"]) for t in tags] == lab.tag_specs(case))
        lab.require(all(t["Access"] == "ReadOnly" for t in tags))
    return hashlib.sha256(data).hexdigest()


def generate(source, directory):
    variants = {size: build(source, size) for size in SIZES}
    directory.mkdir(mode=0o700)
    for size, data in variants.items():
        digest = verify(data, size, source)
        target = directory / f"Twin{size}.mbp"
        with target.open("xb") as stream:
            stream.write(data)
        lab.require(target.read_bytes() == data)
        print(digest, target.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reviewed_ro117", type=Path)
    parser.add_argument("new_directory", type=Path)
    args = parser.parse_args()
    generate(args.reviewed_ro117.read_bytes(), args.new_directory)
