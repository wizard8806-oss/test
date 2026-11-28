"""Run the five saved Simple-Scada events against local memory only."""
import argparse
from pathlib import Path
import subprocess
import tempfile

from patch_oshsky_scada_radio_reader import parse_scripts


def run(project, compiler, units):
    rows = parse_scripts((project / "Scripts/Scripts.ssc").read_bytes())
    bodies = {name: "\n".join(lines) for _, name, _, lines in rows}
    station = bodies["StationDiagnostics"]
    start = station.index("var\n  ResetDraftClient")
    declarations = station[start:station.index("  ResetHadLink: Boolean;", start) + len("  ResetHadLink: Boolean;")]
    reset = station[station.index("function ResetLive("):station.rindex("\nend.")]
    names = [f"R3Reset{i}_OnClick" for i in range(1, 5)] + ["R3ResetConfirm_OnClick"]
    events = [f"procedure {name};\n" + bodies[name].strip().removesuffix(".") + ";" for name in names]
    fixture = Path(__file__).parent / "fixtures/oshsky-selective-scada-host.pas.in"
    text = fixture.read_text(encoding="utf8")
    for marker, value in (("@@DECL@@", declarations), ("@@RESET@@", reset), ("@@CLICKS@@", "\n".join(events))):
        assert text.count(marker) == 1
        text = text.replace(marker, value)
    with tempfile.TemporaryDirectory(prefix="oshsky-selective-TEST_ONLY-") as tmp:
        source = Path(tmp) / "SelectiveScadaCheck.pas"
        source.write_text(text, encoding="utf8")
        subprocess.run([str(compiler), "-Mdelphi", "-Cr", "-Co", *(f"-Fu{p}" for p in units), source.name],
                       cwd=tmp, check=True, timeout=90)
        exe = source.with_suffix(".exe")
        subprocess.run([str(exe if exe.exists() else source.with_suffix(""))], cwd=tmp, check=True, timeout=30)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("--compiler", type=Path, default=Path("fpc"))
    parser.add_argument("--unit-path", type=Path, action="append", default=[])
    args = parser.parse_args()
    run(args.project, args.compiler, args.unit_path)
