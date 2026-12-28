"""Generate two isolated UI routes sharing one typed Simple-SCADA implementation."""

import re
import struct
from pathlib import Path

from build_native_operator_console_01 import I64, U32, string
from patch_oshsky_scada_radio_reader import pack, parse_scripts
from prepare_oshsky_pair_scada import replace_once
from prepare_oshsky_trends import require

ASSETS = Path(__file__).resolve().parents[1] / "assets/scada/oshsky-pair-v3"
PUBLIC = """procedure PairTick;
procedure PairConnect;
procedure PairJournal(Site: Integer; const Client: string);
procedure PairTrend(Site, Hours: Integer; const Client: string);
procedure PairEdit(Site, Slot: Integer; const Input, Client, UserLabel: string; UserID: Int64);
procedure PairChoose(Site, Action: Integer; const Client, UserLabel: string; UserID: Int64);
procedure PairAutoDecide(Site: Integer; Accept: Boolean; const Client, UserLabel: string; UserID: Int64);
procedure PairDecide(Site: Integer; Accept: Boolean; const Client, UserLabel: string; UserID: Int64);"""
GLOBALS = """var
  PairTeal, PairGreen, PairRed, PairAmber, PairGrey, PairBlue, PairText, PairPurple: Integer;
  PairSteps, PairInk: array[0..5] of Integer;
  PairLast: array[0..5] of Int64;
  PairSampleAt, PairMoveAt: array[0..5] of Double;
  PairRow: array[0..5] of string;
  PairKnown: array[0..31] of Boolean;
  PairBefore: array[0..31] of Int64;
  PairPlotMinute, PairPlotPV: array[0..119] of Integer;
  PairPlotAt: array[0..1] of Double;
  PairReadAt, PairBreakAt: array[0..1] of Double;
  PairLastBreak: array[0..1] of string;
  PairWaitSlot: array[0..1] of Integer;
  PairWaitMode, PairWaitTarget, PairWaitHeart: array[0..1] of Int64;
  PairWaitAt: array[0..1] of Double;
  PairOwner, PairNote: array[0..1] of string;
  PairNoteAt: array[0..1] of Double;
  PairAt: array[0..1] of Double;
  PairUser, PairSelectedMode: array[0..1] of Int64;
  PairDisplayed: array[0..11] of string;
  PairWaiting: array[0..1] of Boolean;
  PairAction, PairShow: array[0..1] of Integer;
"""


def direct_draft(old):
    """Copy just the native +/- draft checks. No command assignment in this helper."""
    m = re.findall(
        r"(?ims)^procedure StationSpAdjust\(Delta: Integer;.*?^end;", old.split("\nimplementation\n", 1)[-1]
    )
    require(len(m) == 1, "Нужен единственный StationSpAdjust")
    draft = m[0].replace("procedure StationSpAdjust(", "procedure PairDirectDraft(")
    draft = replace_once(
        draft,
        r"if\s*\(Delta\s*<>\s*-10\)\s*and\s*\(Delta\s*<>\s*10\)\s*then Exit;",
        "if not SpPressureValid(Delta) then Exit;",
    )
    draft = replace_once(draft, r"Candidate\s*:=\s*SpDraftRaw\s*\+\s*Delta;", "Candidate := Delta;")
    require(
        all(
            s in draft
            for s in [
                "SpPressureValid(Candidate)",
                "SpControlActor(",
                "SpControlGate(",
                "SpControlOwnDraft(",
                "SpControlPending",
                "SpDraftBase",
            ]
        )
        and not re.search(r"\.Value\s*:=|StationSpApply|RemoteWrite|ResetWrite", draft, re.IGNORECASE),
        "Изменилось создание черновика",
    )
    return draft


def assignments(i, mapping):
    return f"    {i}: begin\n" + "".join(f"      {k}:={v};\n" for k, v in mapping.items()) + "    end;"


def objects():
    pumps, stations = [], []
    for site in (0, 1):
        s = str(site)
        p = "P3" + s
        for j in range(1, 5):
            n = str(j)
            pumps.append(
                assignments(
                    site * 4 + j,
                    {
                        "RoleLabel": p + "Role" + n,
                        "MemberLabel": p + "Hint" + n,
                        "StateLabel": p + "State" + n,
                        "HzLabel": p + "Hz" + n,
                        "AmpLabel": p + "Amps" + n,
                        "HoursLabel": p + "Hours" + n,
                        "CodeLabel": p + "Code" + n,
                        "Bar": p + "Line" + n,
                        "TitleLabel": p + "Pump" + n,
                        "SummaryHz": "P3OHz" + s + n,
                        "SummaryState": "P3OState" + s + n,
                        "SummaryTitle": "P3ODrive" + s + n,
                        "StartBtn": p + "Start" + n,
                        "StopBtn": p + "Stop" + n,
                        "EditField": p + "HzIn" + n,
                        "Buffer": p + "HzIn" + n + "Buf",
                    },
                )
            )
        fields = ("Mode", "Link", "Alarm", "PV", "SP", "Follow", "Run", "Count")
        stations.append(
            assignments(
                site,
                {
                    **{k + "Label": p + k for k in (*fields, "Rotation", "Spread", "Break", "SPEdit", "FollowEdit")},
                    **{"Overview" + k: "P3O" + k + s for k in (*fields, "Last", "Prior", "Plot", "Break")},
                    "ChartLink": "P3GLink" + s,
                    "ChartValues": "P3GValues" + s,
                    "AlarmLink": "P3ALink" + s,
                    "AlarmStatus": "P3AStatus" + s,
                    "AutoStart": "P3RChoice" + s + "1",
                    "AutoStop": "P3RChoice" + s + "2",
                    "AutoMode": "P3RMode" + s,
                    "AutoState": "P3RState" + s,
                    "SPField": p + "SPIn",
                    "SPBuffer": p + "SPInBuf",
                    "FollowField": p + "FollowIn",
                    "FollowBuffer": p + "FollowInBuf",
                    **{k: p + "Row" + str(i) for i, k in enumerate(("First", "Second", "Third"))},
                    **{k + "A": "P3ARow" + s + str(i) for i, k in enumerate(("First", "Second", "Third"))},
                },
            )
        )
    return "\n".join(pumps), "\n".join(stations)


def procedures(groups):
    pump, station = objects()
    points = "\n".join(f"      {i}: Point:=P3OPoint{i//60}_{i%60};" for i in range(120))
    body = "\n".join(
        (ASSETS / ("Pair" + k + ".pas")).read_text("utf8") for k in ("State", "Control", "Pump", "Station")
    )
    body = body.replace("__PLOT_OBJECTS__", points)
    body = body.replace("__KUT_GROUP__", str(groups[0])).replace("__BENCH_GROUP__", str(groups[1]))
    body = body.replace("__PUMP_OBJECTS__", pump).replace("__STATION_OBJECTS__", station)
    require(
        "__" not in body
        and re.findall(r"(\w+)\.Value\s*:=", body, re.I) == ["Command", "Buffer"]
        and body.count("Command.Value:=Integer(Target);") == 1
        and "Command.Value:=Integer(Target);" in body.split("procedure PairSendHz(", 1)[1].split("\nend;", 1)[0],
        "Проверить точки записи",
    )
    return body


def scripts(raw, screens, groups):
    rows = parse_scripts(raw)
    first, folder = struct.unpack_from("<qI", raw)
    at = 16 + folder
    names = {r[1]: r for r in rows}
    require(
        len(rows) == len(names) == struct.unpack_from("<I", raw, at)[0] and first > max(r[0] for r in rows),
        "Проверить идентификаторы скриптов",
    )
    form = names["RemoteAutoStart_Event"][2]

    def modify(name, body):
        if name == "StationDiagnostics":
            require(
                "PairTick" not in body and "BenchSpGate" in body and "BenchOshRemoteConfirm" in body,
                "Нужна штатная версия StationDiagnostics",
            )
            # The old bench field events must stay inert even after the two version
            # tags are restored. Only the paired fields handle setpoints.
            body = replace_once(
                body,
                r"^function BenchFrequencyGate: Boolean;[\s\S]*?^end;",
                "function BenchFrequencyGate: Boolean;\nbegin\n  Result:=False;\nend;",
            )
            code = direct_draft(body) + "\n" + procedures(groups)
            body = replace_once(body, r"^interface[ \t]*$", "interface\n" + PUBLIC)
            body = replace_once(body, r"^implementation[ \t]*$", "implementation\n" + GLOBALS)
            return replace_once(body, r"^end\.\s*\Z", code + "\nend.")
        if name == "StationDiagnosticsTimer":
            return replace_once(body, r"\bBenchTickUi;", "BenchTickUi;\n  PairTick;")
        if name == "RemoteConnected_Event":
            return replace_once(body, r"\bBenchConnected;", "BenchConnected;\n  PairConnect;")
        return body

    required = {"StationDiagnostics", "StationDiagnosticsTimer", "RemoteConnected_Event"}
    require(required <= set(names), "Нет таймера или обработки переподключения")
    updated = [
        (*row[:3], modify(row[1], "\n".join(row[3])).split("\n")) if row[1] in required else row
        for row in rows
    ]
    events = {}
    for tiles in screens.values():
        for t in tiles:
            if not t.action:
                continue
            name = t.name + "_Event"
            require(name not in names and len(name) <= 31, "Повтор имени " + name)
            ident = first + len(events)
            events[t.name] = ident
            updated.append((ident, name, form, ["begin", "  " + t.action, "end."]))

    def records(items):
        return b"".join(I64(i) + string(n, True) + h + pack(lines) for i, n, h, lines in items)

    require(records(rows) == raw[at + 4 :], "Проверить кодировку скриптов")
    result = I64(first + len(events)) + raw[8:at] + U32(len(updated)) + records(updated)
    require(parse_scripts(result) == updated, "Сверка обработчиков событий")
    return result, events
