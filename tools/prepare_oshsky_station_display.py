"""Stage the cabinet selector and six-curve chart for a private Editor copy.

Reads five display files. Creates only Scripts/Scripts.ssc and Trends.str
in a new folder outside Projects. No activation, compiled code or OPC files.
"""
import argparse
from pathlib import Path
import re
import struct

from patch_oshsky_scada_radio_reader import pack, parse_scripts
from prepare_oshsky_trends import prepare, require

CAPTION = "Станция · насосная группа"
PAGE = ("ProcessTitle", 1190.0, 58.0)
WINDOW = ("WndR4Heading", 500.5, 31.2)
INPUTS = ("Scripts/Scripts.ssc", "Pages.spg", "Windows.swn", "Trends.str", "Variables.svr")
MODE_GROUP = """function R4ModeGroup(Mode: Int64): Integer;
begin
  Result := -1;
  case Mode of
    0: Result := 0;
    10,11,12: Result := 1;
    20,21,22: Result := 2;
    90: Result := 3;
  end;
end;"""


def heading(data, expected):
    """Require the actual static Text and its measured size, not a similar label."""
    name, width, height = expected
    marker = struct.pack("<HI", 4, len(name)) + name.encode("ascii")
    require(data.count(marker) == 1, "Не найден единственный заголовок " + name)
    begin = data.index(marker) + len(marker)
    body = data[begin:begin+150]
    require(len(body) >= 141 and body[49:54] == bytes(5), "Изменился формат заголовка")
    w, h = struct.unpack_from("<ff", body, 16)
    require(abs(w - width) < 0.1 and abs(h - height) < 0.1, "Изменился размер " + name)
    for acl in (bytes(5), struct.pack("<BIqB", 3, 1, 0, 0)):
        if body.startswith(acl, 62):
            require(struct.unpack_from("<q", body, 70+len(acl))[0] == -1,
                    "У заголовка есть обработчик")
            if expected == PAGE:
                require(data.startswith(pack([CAPTION])[4:], begin+136+len(acl)),
                        "Изменился исходный заголовок станции")
            return name
    raise ValueError("Неизвестный формат доступа " + name)


def mode_lines(title):
    return f"""  if (not Live) or (Mode < 0) then {title}.Text:='Режим работы: Нет данных'
  else case R4ModeGroup(Mode) of
    0: {title}.Text:='Режим работы: Не выбран';
    1: {title}.Text:='Режим работы: Автоматический';
    2: {title}.Text:='Режим работы: Ручной';
    3: {title}.Text:='Режим работы: Ошибка селектора';
    else {title}.Text:='Режим работы: Неизвестен';
  end;""".splitlines()


MEMBERSHIP = """    if Live and (Mode=0) then
    begin
      if MemberGood and (M=1) then Role:='Участие в АВТО: да'
      else if MemberGood and (M=0) then Role:='Участие в АВТО: нет'
      else Role:='Участие в АВТО: ?';
    end;""".splitlines()


def change_console(raw, pages, windows):
    require(__debug__, "Нужен Python с включёнными проверками")
    title, mirror = heading(pages, PAGE), heading(windows, WINDOW)
    rows = parse_scripts(raw)
    found = [row for row in rows if row[1] == "OperatorConsole"]
    require(len(found) == 1, "Нужен один OperatorConsole")
    target = found[0]
    lines = target[3]
    for name in (title, mirror):
        used = re.compile(r"\b" + re.escape(name) + r"\s*\.", re.I)
        require(not any(used.search(line) for row in rows for line in row[3]),
                "Заголовок уже используется в скриптах")
    require(MODE_GROUP in "\n".join(lines), "Изменилась расшифровка режима")

    def locate(text):
        indexes = [i for i, line in enumerate(lines) if line.strip() == text]
        require(len(indexes) == 1, "Нужна сверка OperatorConsole в строке " + text)
        return indexes[0]

    mode = locate("if not UiWord(0,'StationMode',Mode) then Mode:=-1;")
    label = locate("R4LinkText.Text:=Reason;")
    auto = locate("MemberGood:=Live and UiWord(0,'Pump'+Num+'AutoMember',M);")
    state = locate("State:=R4DriveState(Live,FGood,OwnFault,S,Code,F,RunMask,N);")
    window = locate("WndR4LinkText.Text:=R4LinkText.Text;")
    require(mode < label < auto < state < window and lines[state-1].strip() ==
            "else Role:=Role+' · АВТО: ?';", "Изменён порядок обновления данных")
    new = lines.copy()
    new.insert(window+1, f"  {mirror}.Text:={title}.Text;")
    new[state:state] = MEMBERSHIP
    new[label+1:label+1] = mode_lines(title)

    old, changed = pack(lines), pack(new)
    require(raw.count(old) == 1, "Нет единственного тела OperatorConsole")
    result = raw.replace(old, changed)
    expected = rows.copy()
    expected[rows.index(target)] = (*target[:3], new)
    require(parse_scripts(result) == expected and result.replace(changed, old) == raw,
            "Посторонние изменения в скриптах")
    return result


def stage(project, output):
    source, dest = project.resolve(strict=True), output.resolve()
    require(not dest.exists() and dest != source and source not in dest.parents
            and all(p.name.casefold() != "projects" and not (p/"Project.spr").exists()
                    for p in (dest, *dest.parents)), "Нужна новая папка вне проектов")
    files = [source / key for key in INPUTS]
    require(all(p.is_file() and p.resolve().is_relative_to(source)
                and 0 < p.stat().st_size < 16777216 for p in files), "Проверьте файлы проекта")
    data = [p.read_bytes() for p in files]
    scripts = change_console(*data[:3])
    trends = prepare(*data[3:])
    require(data == [p.read_bytes() for p in files], "Исходные файлы изменились")
    dest.mkdir(mode=0o700)
    (dest/"Scripts").mkdir(mode=0o700)
    for name, body in ((INPUTS[0], scripts), (INPUTS[3], trends)):
        with (dest/name).open("xb") as stream:
            stream.write(body)
        require((dest/name).read_bytes() == body, "Ошибка сохранения " + name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("new_folder", type=Path)
    args = parser.parse_args()
    stage(args.project, args.new_folder)
    print("Подготовлены исходники индикации и общий график. Нужна компиляция в копии Editor.")
