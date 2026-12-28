"""Simple-SCADA 2.6.15 native screen definitions. All coordinates are in project pixels."""

from dataclasses import dataclass

BG, PANEL, STRIP, TEXT, SUB, GREEN, BLUE, AMBER = (
    0x0B141F,
    0x142232,
    0x1E3549,
    0xEEF5FC,
    0xAFC2D3,
    0x60E0C6,
    0x75CDFF,
    0xFFD080,
)
SITES = ("Кут «Ошский»", "Стенд")
PAGES = ("PageProcess", "PageControlBench")
HOURS = (1, 6, 24, 48)


@dataclass(frozen=True)
class Tile:
    name: str
    caption: str
    rect: tuple
    scale: float
    bg: int
    fg: int
    action: str
    operator: bool
    field: bool
    hidden: bool
    panel: bool


def layout():
    pages = {}
    names = set()

    def page(key, prefix):
        tiles = pages[key] = []

        def add(
            name,
            text,
            x,
            y,
            width,
            height,
            scale=1.0,
            bg=PANEL,
            fg=TEXT,
            action="",
            op=False,
            field=False,
            hidden=False,
            panel=False,
        ):
            code = prefix + name
            assert code.casefold() not in names and len(code) <= 31
            names.add(code.casefold())
            assert 0 <= x and 64 <= y and x + width <= 1920 and y + height <= 1080
            assert not field or (op and action and hidden)
            if not panel:
                for other in tiles:
                    if other.panel:
                        continue
                    a, b, w, h = other.rect
                    assert x + width <= a or x >= a + w or y + height <= b or y >= b + h, (code, other.name)
            tiles.append(
                Tile(code, text, (x, y, width, height), scale, bg, fg, action, op, field, hidden, panel)
            )

        add("Base", "", 0, 64, 1920, 1016, bg=BG, panel=True)
        return add

    def navigate(index):
        return f"UiGoPage('{PAGES[index]}',GetClientName);"

    def archive(index):
        return f"PairJournal({index},GetClientName);"

    def trend(index, hours=1):
        return f"PairTrend({index},{hours},GetClientName);"

    for site, title in enumerate(SITES):
        ui = page(PAGES[site], "P3" + str(site))
        actor = "GetClientName,GetUserName,GetUserID"

        def entry(key, k, x, y, width, ui=ui, site=site, actor=actor):
            ui(
                key,
                "—",
                x,
                y,
                width,
                52,
                1.16,
                STRIP,
                GREEN,
                f"PairEdit({site},{k},P3{site}{key}Buf.AsStr,{actor});",
                op=True,
                field=True,
                hidden=True,
            )

        ui("Title", title, 40, 83, 380, 66, 1.44, BG)
        ui("Mode", "Нет данных", 430, 83, 422, 66, 1.03, BG, GREEN)
        ui(
            "Link",
            "Ожидание ПЛК",
            866,
            83,
            586,
            66,
            0.98,
            BG,
            SUB,
            archive(site) if site else "UiGoPage('PageDiagnostics',GetClientName);",
        )
        ui("Alarm", "Аварии неизвестны", 1464, 83, 416, 66, 0.98, BG, AMBER, archive(site))
        ui("Head", "", 38, 168, 1844, 133, panel=True)
        for name, label, x, width, fg in (
            ("PV", "Давление, бар", 65, 278, BLUE),
            ("SP", "АВТО, бар", 375, 360, GREEN),
            ("Follow", "Ведомые, Гц", 774, 355, GREEN),
            ("Run", "Команды RUN", 1170, 305, TEXT),
            ("Count", "Счётчик ПЛК", 1513, 334, TEXT),
        ):
            edit = name in ("SP", "Follow")
            ui(name + "Label", label, x, 181, 172 if edit else width, 41, 0.88, PANEL, SUB)
            if edit:
                ui(name + "Edit", "Ввод", x + 175, 181, 175, 41, 0.83, PANEL, GREEN, hidden=True)
            ui(name, "—", x, 222, 167 if edit else width, 66, 1.64, PANEL, fg)
            if edit:
                entry(name + "In", 0 if name == "SP" else 5, x + 175, 230, 175)
        for pump in range(1, 5):
            x, n = 38 + (pump - 1) * 466, str(pump)
            ui("Card" + n, "", x, 321, 446, 408, panel=True)
            ui("Line" + n, "", x, 321, 446, 5, bg=STRIP, panel=True)
            ui("Pump" + n, "Насос " + n, x + 20, 338, 171, 48, 1.18)
            ui("Role" + n, "—", x + 197, 338, 228, 48, 0.88, PANEL, SUB)
            ui("State" + n, "Нет данных ПЛК", x + 20, 424, 406, 43, 0.90)
            for j, (key, label) in enumerate((("Hz", "Частота, Гц"), ("Amps", "Ток, А"))):
                start = x + 20 + j * 210
                ui(key + "Cap" + n, label, start, 472, 190, 37, 0.88, PANEL, SUB)
                ui(key + n, "—", start, 511, 190, 54, 1.42)
            ui("HoursCap" + n, "Время RUN, ч", x + 20, 616, 205, 38, 0.86, PANEL, SUB)
            ui("Hours" + n, "—", x + 232, 616, 194, 38, 0.92)
            ui("CodeCap" + n, "Код ПЧ", x + 20, 575, 121, 38, 0.86, PANEL, SUB)
            ui("Code" + n, "—", x + 142, 575, 143, 38, 0.93)
            # Reserve x+296..426 on that line for the existing protected station reset.
            ui("Hint" + n, "—", x + 20, 386, 406, 37, 0.86, PANEL, SUB)
            entry("HzIn" + n, pump, x + 20, 661, 136)
            for k, label, a, color, ink in (
                (10, "Пуск", 166, 0x15504A, 0x97F5E0),
                (20, "Стоп", 300, 0x452732, 0xFFB2AD),
            ):
                ui(
                    ("Start" if k == 10 else "Stop") + n,
                    label,
                    x + a,
                    661,
                    124,
                    52,
                    1.0,
                    color,
                    ink,
                    f"PairChoose({site},{k + pump},{actor});",
                    op=True,
                    hidden=True,
                )
        ui("Rib", "", 38, 745, 1844, 68, panel=True)
        ui("Info", "Состояние станции неизвестно", 58, 751, 1360, 56, 0.9)
        for key, label, left, ok in (("Accept", "Подтвердить", 1434, "True"), ("Cancel", "Отмена", 1670, "False")):
            ui(
                key,
                label,
                left,
                753,
                214 if ok == "True" else 190,
                52,
                0.96,
                STRIP,
                GREEN if ok == "True" else TEXT,
                f"PairDecide({site},{ok},{actor});",
                op=True,
                hidden=True,
            )
        ui("Log", "", 38, 831, 1844, 190, panel=True)
        ui("Rotation", "—", 58, 838, 735, 46, 0.90, PANEL, SUB)
        ui("Spread", "", 805, 838, 479, 46, 0.88, PANEL, SUB)
        ui("Recent", "События", 58, 893, 215, 49, 1.03)
        ui("Break", "", 58, 945, 348, 48, 0.81, PANEL, SUB)
        ui("Charts", "Графики  →", 1300, 838, 200, 48, 0.96, PANEL, GREEN, trend(site))
        ui("Journal", "Аварии и события  →", 1516, 838, 348, 48, 0.96, PANEL, GREEN, archive(site))
        for j in range(3):
            ui("Row" + str(j), "—", 432, 888 + j * 41, 1424, 40, 0.86, PANEL, SUB, archive(site))

    remote = page("PageRemoteControl", "P3R")
    remote("Header", "Пуск и останов в АВТО", 38, 84, 950, 68, 1.48, BG)
    remote(
        "Note",
        "Ручной пуск доступен в карточке насоса на странице станции.",
        38,
        163,
        1830,
        52,
        0.98,
        BG,
        SUB,
    )
    for site, title in enumerate(SITES):
        n = str(site)
        top = 242 + 344 * site
        remote("Panel" + n, "", 38, top, 1844, 316, panel=True)
        remote("Title" + n, title + "  →", 66, top + 22, 540, 58, 1.24, PANEL, GREEN, navigate(site))
        remote("Mode" + n, "Нет данных ПЛК", 640, top + 22, 600, 58, 1.02, PANEL, SUB)
        remote("State" + n, "—", 1260, top + 22, 590, 58, 0.99, PANEL, SUB)
        remote("Result" + n, "—", 66, top + 100, 1780, 70, 0.96, PANEL, TEXT)
        for k, label, x, w, fg, bg in (
            (1, "Пуск АВТО", 66, 340, 0x97F5E0, 0x15504A),
            (2, "Стоп АВТО", 430, 340, 0xFFB2AD, 0x452732),
            (3, "Подтвердить", 1040, 400, GREEN, STRIP),
            (4, "Отмена", 1460, 382, TEXT, STRIP),
        ):
            call = (
                f"PairChoose({site},{k},{actor});" if k < 3 else f"PairAutoDecide({site},{k == 3},{actor});"
            )
            remote(
                "Choice" + n + str(k), label, x, top + 205, w, 72, 1.02, bg, fg, call, op=True, hidden=True
            )
    remote(
        "Hint",
        "Сначала выберите действие. После ответа ПЛК проверьте станцию и команду перед подтверждением.",
        38,
        934,
        1840,
        72,
        0.94,
        BG,
        SUB,
    )

    overview = page("PageUiOverview", "P3O")
    overview("Header", "Все станции", 38, 84, 740, 68, 1.5, BG)
    overview("Links", "Ожидание данных двух станций", 806, 84, 1060, 68, 1.05, BG, SUB)
    charts = page("PageUiCharts", "P3G")
    charts("Header", "Графики", 38, 84, 740, 68, 1.5, BG)
    charts("Caption", "Давление, уставка и частоты четырёх ПЧ", 804, 84, 1066, 68, 1.02, BG, SUB)
    alarms = page("PageUiAlarms", "P3A")
    alarms("Header", "Аварии и события", 38, 84, 816, 68, 1.5, BG)
    for i, (group, caption) in enumerate(
        ((-1001, "Активные"), (-1000, "Без квитирования"), (-1, "Весь журнал"))
    ):
        alarms(
            "Open" + str(i),
            caption,
            875 + 339 * i,
            90,
            322,
            56,
            1,
            STRIP,
            GREEN,
            f"GoToMessagesGroupClient(GetClientName,{group});",
        )
    for s, title in enumerate(SITES):
        n, top = str(s), 184 + 298 * s
        click = navigate(s)
        for add in (charts, alarms):
            add("Card" + n, "", 38, top, 1844, 278, panel=True)
            add("Title" + n, title + "  →", 66, top + 17, 489, 56, 1.3, PANEL, GREEN, click)
            add("Link" + n, "Ожидание ПЛК", 570, top + 17, 730, 56, 0.99, PANEL, SUB, click)
        # Two full rows, each with its own recent events, pressure history and drives.
        card = 154 + s * 439
        overview("Card" + n, "", 38, card, 1844, 426, panel=True)
        overview("Title" + n, title + "  →", 64, card + 8, 430, 55, 1.24, PANEL, GREEN, click)
        overview("Link" + n, "Ожидание ПЛК", 508, card + 8, 532, 55, 0.94, PANEL, SUB, click)
        overview("Mode" + n, "Режим неизвестен", 1050, card + 8, 395, 55, 0.95, PANEL, SUB, click)
        overview("Break" + n, "", 1452, card + 8, 408, 55, 0.86, PANEL, SUB, archive(s))
        for key, label, x, width, color in (
            ("PV", "Давление, бар", 64, 253, BLUE),
            ("SP", "Уставка, бар", 328, 215, GREEN),
            ("Follow", "Ведомые, Гц", 556, 216, GREEN),
            ("Run", "Команды RUN", 788, 224, TEXT),
            ("Count", "Счётчик ПЛК", 1022, 238, TEXT),
        ):
            overview(key + "Label" + n, label, x, card + 73, width, 36, 0.88, PANEL, SUB, click)
            overview(key + n, "—", x, card + 110, width, 55, 1.35, PANEL, color, click)
        overview("Alarm" + n, "Аварии неизвестны", 64, card + 167, 1200, 44, 0.92, PANEL, AMBER, archive(s))
        overview("Plot" + n, "Давление за час, бар", 1298, card + 74, 557, 39, 0.85, PANEL, SUB, trend(s))
        overview("Grid" + n, "", 1298, card + 117, 556, 91, bg=BG, panel=True)
        for j in range(60):
            overview("Point" + n + "_" + str(j), "", 1306 + j*9, card + 158, 8, 6, bg=BLUE, hidden=True)
        overview("Log" + n, "Аварии и события  →", 1298, card + 227, 556, 69, 0.97, STRIP, GREEN, archive(s))
        overview("Chart" + n, "Графики  →", 1298, card + 318, 556, 69, 0.97, STRIP, GREEN, trend(s))
        for k in range(2):
            overview(("Last" if k == 0 else "Prior") + n, "", 64, card + 320 + k * 45, 1210, 43, 0.87, PANEL, SUB, archive(s))
        for j in range(4):
            x = 64 + j * 305
            key = n + str(j + 1)
            overview("Drive" + key, f"ПЧ {j + 1}", x, card + 219, 103, 45, 0.9, STRIP, SUB, click)
            overview("Hz" + key, "—", x + 103, card + 219, 183, 45, 0.98, STRIP, TEXT, click)
            overview("State" + key, "Нет данных", x, card + 264, 286, 45, 0.83, STRIP, SUB, click)
            charts(
                "Hours" + n + str(j),
                str(HOURS[j]) + " ч",
                66 + 448 * j,
                top + 104,
                425,
                78,
                1.25,
                STRIP,
                GREEN,
                trend(s, HOURS[j]),
            )
        charts("Range" + n, "Выберите период", 1320, top + 17, 520, 56, 1.02, PANEL, SUB)
        charts("Values" + n, "—", 66, top + 198, 1778, 54, 1.03)
        alarms("Journal" + n, "Журнал станции  →", 1330, top + 17, 518, 56, 1.02, STRIP, GREEN, archive(s))
        alarms("Status" + n, "Аварии неизвестны", 66, top + 77, 1760, 44, 1.06, PANEL, AMBER, archive(s))
        for j in range(3):
            alarms("Row" + n + str(j), "—", 66, top + 126 + j * 45, 1770, 44, 0.96, PANEL, SUB, archive(s))
    charts(
        "Note",
        "Масштаб, курсор и выбор линий доступны в штатной панели графиков.",
        38,
        821,
        1840,
        64,
        1.04,
        BG,
        SUB,
    )
    charts(
        "Help",
        "За время без достоверных показаний на графике будет пропуск.",
        38,
        898,
        1840,
        61,
        0.99,
        BG,
        SUB,
    )
    alarms("Past", "Кут «Ошский»  ·  прежние архивы приводов", 38, 803, 1784, 60, 1.08, BG, SUB)
    for j in range(4):
        alarms(
            "Past" + str(j),
            f"ПЧ {j + 1}",
            38 + 465 * j,
            881,
            443,
            63,
            1.01,
            STRIP,
            GREEN,
            f"GoToMessagesGroupClient(GetClientName,{j + 1});",
        )
    return pages
