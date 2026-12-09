"""Prepare a narrow offline trace of the saved Oshsky popup path.

Reads Scripts.ssc and writes a separate diagnostic Scripts.ssc. Never changes
the input, Editor, Server, project properties, permissions, or field data.
Native compile/load and actual Client dispatch remain separate checks.
"""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import struct


_spec = importlib.util.spec_from_file_location(
    "_popup_audit", Path(__file__).with_name("audit_native_ui_navigation.py"))
_audit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_audit)
Reader = _audit.Reader
digest = lambda value: hashlib.sha256(value).hexdigest()

WINDOW_BODY = """procedure UiOpenWindow(Index: Integer; const Client: string);
var Window: TM_Window;
begin
  if (Client = '') or (Index < 0) or (Index >= UiStationCount) then Exit;
  Window := GetWindowByName('UiWindow_' + UiKey(Index));
  if Window <> nil then Window.ShowClient(Client);
end;"""


def pack(lines):
    out = [struct.pack("<I", len(lines))]
    for line in lines:
        raw = line.encode("utf-16le")
        out.extend((struct.pack("<I", len(raw) // 2), raw))
    return b"".join(out)


def instrument_console(text, token):
    if "OshPopupTrace" in text:
        raise ValueError("Existing popup diagnostics require review")
    if text.count(WINDOW_BODY) != 1:
        raise ValueError("UiOpenWindow differs from the reviewed body")
    parts = re.split(r"(?m)^implementation[ \t]*\n", text)
    if len(parts) != 2:
        raise ValueError("Expected one implementation section")
    interface, implementation = parts
    first_routine = re.search(r"(?m)^(?:procedure|function)\s", implementation)
    if first_routine is None:
        raise ValueError("Missing implementation routines")
    global_var = re.search(
        r"(?m)^var[ \t]*\n", implementation[:first_routine.start()])
    if global_var is None:
        raise ValueError("Missing reviewed global variable section")
    at = global_var.end()
    implementation = (implementation[:at] +
                      "  OshPopupTraceBootSent: Boolean;\n" +
                      implementation[at:])
    trace = f"""procedure OshPopupTraceStep(const Step: string);
begin
  try
    Log_Add('[{token}] ' + Step, True);
  except
  end;
end;

procedure UiOpenWindow(Index: Integer; const Client: string);
var Window: TM_Window;
begin
  OshPopupTraceStep('HELPER_ENTER');
  if Client = '' then begin
    OshPopupTraceStep('HELPER_CLIENT_EMPTY'); Exit;
  end;
  if (Index < 0) or (Index >= UiStationCount) then begin
    OshPopupTraceStep('INDEX_OUT_OF_RANGE'); Exit;
  end;
  Window := GetWindowByName('UiWindow_' + UiKey(Index));
  if Window = nil then begin
    OshPopupTraceStep('WINDOW_MISSING'); Exit;
  end;
  OshPopupTraceStep('BEFORE_SHOW');
  Window.ShowClient(Client);
  OshPopupTraceStep('AFTER_SHOW');
end;"""
    implementation = implementation.replace(WINDOW_BODY, trace, 1)
    hook = "procedure OperatorUiUpdate;\nvar Index: Integer;\nbegin\n"
    if implementation.count(hook) != 1:
        raise ValueError("OperatorUiUpdate differs from the reviewed entry")
    boot = """  if not OshPopupTraceBootSent then begin
    OshPopupTraceStep('BOOT');
    OshPopupTraceBootSent := True;
  end;
"""
    implementation = implementation.replace(hook, hook + boot, 1)
    return (interface + "procedure OshPopupTraceStep(const Step: string);\n" +
            "implementation\n" + implementation)


def instrument_event(text):
    pattern = (r"\A(?P<unit>unit\s+UiPopup0_OnClick\s*;\s*)?"
               r"begin\s+UiOpenWindow\(\s*0\s*,\s*GetClientName\s*\);"
               r"\s*end\.\s*\Z")
    match = re.fullmatch(pattern, text)
    if match is None:
        raise ValueError("UiPopup0_OnClick differs from the reviewed event")
    return (match["unit"] or "") + """var PopupClient: string;
begin
  OshPopupTraceStep('ENTER');
  PopupClient := GetClientName;
  if PopupClient = '' then OshPopupTraceStep('CLIENT_EMPTY')
  else OshPopupTraceStep('CLIENT_PRESENT');
  OshPopupTraceStep('BEFORE_HELPER');
  UiOpenWindow(0, PopupClient);
  OshPopupTraceStep('AFTER_HELPER');
end."""


def patch_scripts(raw, token):
    if not re.fullmatch(r"OSHWIN_[A-Z0-9_]{8,40}", token):
        raise ValueError("Expected an ASCII OSHWIN_ diagnostic token")
    before = _audit.scripts(raw)  # bounded strings, IDs, framing, duplicates
    if len(before) != 107:
        raise ValueError("Expected the saved 107-script Oshsky candidate")
    expected = {7: "OperatorConsole", 24: "UiPopup0_OnClick"}
    for uid, name in expected.items():
        if before.get(uid, {}).get("name") != name:
            raise ValueError("Script ID/name changed; review the actual file")
    r = Reader(raw)
    r.number("q"); r.take(r.count(1024))
    if r.number("I") != 0:
        raise ValueError("Nested script folders are unsupported")
    count = r.count(2048)
    chunks = [raw[:r.pos]]
    for _ in range(count):
        start = r.pos
        uid, name = r.number("q"), r.text(True)
        r.take(17)
        text_start = r.pos
        lines = [r.text(True) for _ in range(r.count(8192))]
        if uid not in expected:
            chunks.append(raw[start:r.pos])
            continue
        text = "\n".join(lines)
        updated = (instrument_console(text, token) if name == "OperatorConsole"
                   else instrument_event(text))
        chunks.append(raw[start:text_start] + pack(updated.split("\n")))
    r.done()
    result = b"".join(chunks)
    after = _audit.scripts(result)
    changed = {uid for uid in before if before[uid] != after[uid]}
    if changed != set(expected):
        raise ValueError("Unexpected diagnostic scope")
    for uid in before:
        if ((before[uid]["name"], before[uid]["meta"]) !=
                (after[uid]["name"], after[uid]["meta"])):
            raise ValueError("Script names/metadata changed")
    return result


def prepare(source, output, expected_sha256, token):
    source, output = Path(source).absolute(), Path(output).absolute()
    if source.is_symlink() or not source.is_file():
        raise ValueError("Expected a regular saved Scripts.ssc")
    if source.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("Unexpected script size")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha256):
        raise ValueError("Expected an explicit source SHA256")
    if not output.parent.is_dir():
        raise ValueError("Create the private output directory first")
    output = output.parent.resolve() / output.name
    metadata = output.with_name(output.name + ".json")
    if (output.exists() or output.is_symlink() or metadata.exists() or
            metadata.is_symlink()):
        raise ValueError("Existing output preserved")
    # Some managed workspaces expose empty read-only .git sentinels at /tmp
    # and /workspace. A real checkout has a worktree pointer or a HEAD file.
    if any((parent / ".git").is_file() or
           (parent / ".git" / "HEAD").is_file() for parent in output.parents):
        raise ValueError("Private script output must remain outside Git")
    raw = source.read_bytes()
    if digest(raw) != expected_sha256.lower():
        raise ValueError("Saved source SHA256 changed; no output written")
    result = patch_scripts(raw, token)
    if source.read_bytes() != raw:
        raise ValueError("Source changed during preparation")
    report = dict(token=token, sourceSHA256=digest(raw),
                  outputSHA256=digest(result), scriptCount=107,
                  changedScripts=["OperatorConsole", "UiPopup0_OnClick"],
                  sourceChanged=False, fieldCommandsSent=0,
                  nativeCompileObserved=False, nativeClickObserved=False)
    created = []
    try:
        with output.open("xb") as f:
            created.append(output)
            f.write(result)
        with metadata.open("x", encoding="utf8") as f:
            created.append(metadata)
            json.dump(report, f, indent=2)
            f.write("\n")
    except BaseException:
        for path in reversed(created):
            path.unlink()
        raise
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scripts", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--expected-sha256", required=True)
    parser.add_argument("--token", required=True)
    args = parser.parse_args()
    print(json.dumps(prepare(args.scripts, args.output,
                             args.expected_sha256, args.token), indent=2))


if __name__ == "__main__":
    main()
