"""Local one-shot comparison of two passive Oshsky recordings, in office time.

No network or requests to devices. Read only the recorder's CSVs. Never use a
saved last value as evidence that something happened during a gap.
"""
from bisect import bisect_left, bisect_right
from collections import Counter
import csv
from datetime import datetime, timedelta
from itertools import pairwise
from pathlib import Path
import sys
import time


DAY = timedelta(days=1)
MINIMUM = datetime(2026, 12, 25, 0, 22)  # First logger started at 00:21:01.
END = datetime(2026, 12, 26, 8)
REPORT = "Сравнение ночей.html"
FOUR_ZERO = "4 × 0 Гц"
STATION = {"Станция", "Уставка", "Приводы", "Связь", "Карта", "Схема", "Автосмена"}


def rows(folder, name, columns):
    path = folder / name
    if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
        raise ValueError("Ссылка вместо файла")
    with path.open("rb") as stream:
        if stream.seek(0, 2) > (65 if name == "Link.csv" else 25)*1024*1024:
            raise ValueError("Превышен размер журнала")
        stream.seek(0)
        header = next(csv.reader([stream.readline().decode("utf-8-sig")], delimiter=";"), [])
        if len(header) not in columns or header[0] != "Время ПК":
            raise ValueError("Неизвестный формат журнала")
        for line in stream:
            if not line.endswith(b"\n"):
                break
            row = next(csv.reader([line.decode()], delimiter=";"))
            if len(row) != len(header):
                raise ValueError("Изменился формат журнала")
            stamp = datetime.fromisoformat(row[0])
            if stamp.tzinfo is not None:
                raise ValueError("Ожидалось местное время ПК")
            yield stamp, row


def station(folder, second):
    first = datetime(2026, 12, 25, 19) if second else MINIMUM
    last = END if second else END-DAY
    return sorted(((t, r) for t, r in rows(folder, "Station.csv", (23,) if second else (22,))
                   if first <= t < last and r[1] in STATION | {"Режим"}), key=lambda pair: pair[0])


def frequencies(row):
    values = []
    for value, quality in zip(row[4:8], row[8:12]):
        if not value or quality not in ("1", "2"):
            values.append(None)
            continue
        hz = float(value.replace(",", "."))
        values.append(hz if 0 <= hz <= 6553.5 else None)
    return values


def confirmed_frequencies(row):
    """Match the r1m/r1q STOP (1) and RUN (2) publication rungs."""
    return [
        hz if (q == "1" and hz == 0) or
              (q == "2" and hz is not None and 0 < hz <= 599) else None
        for hz, q in zip(frequencies(row), row[8:12])
    ]


def classify(values):
    if any(v is not None and v > 0 for v in values):
        return "P"
    return "Z" if all(v == 0 for v in values) else "U"


def seconds(a, b):
    return (b-a).total_seconds()


def calculate(records):
    times, drives, pauses = [], [], []
    stats = Counter()
    missing = [0]*4
    last_mode = last_run = None
    for stamp, row in records:
        if row[1] in STATION:
            if times and seconds(times[-1], stamp) > 10:
                pauses.append((times[-1], stamp))
                last_mode = last_run = None
            times.append(stamp)
        if len(row) == 23 and row[22]:
            last_mode = stamp, int(row[22])
            stats["mode_read"] += 1
            stats["mode_nonzero"] += last_mode[1] != 0
        if row[1] == "Станция" and row[13]:
            last_run = stamp, int(row[13])
            stats["run_read"] += 1
            stats["run_nonzero"] += last_run[1] != 0
        if row[1] != "Приводы":
            continue
        values = frequencies(row)
        key = classify(values)
        if drives:
            delta = seconds(drives[-1][0], stamp)
            stats["interval_"+drives[-1][1]] += 1
            if delta > 15:
                stats["late_"+drives[-1][1]] += 1
        stats["incomplete"] += None in values
        for i, value in enumerate(values):
            missing[i] += value is None
        stats[key] += 1
        # Strict subcount: recent mode and RUN, plus fresh zeros for all four.
        if (key == "Z" and row[8:12] == ["1"]*4 and last_mode and last_run
                and all(value == 0 and seconds(t, stamp) <= 10 for t, value in (last_mode, last_run))):
            stats["stop_samples"] += 1
        drives.append((stamp, key))
    if len(times) < 2 or len(drives) < 2:
        raise ValueError("Мало данных для расчёта интервалов")
    delayed = [(a,b) for (a,_),(b,_) in pairwise(drives) if seconds(a,b)>15]
    return dict(first=times[0], last=times[-1], drives=drives, stats=stats,
                missing=missing, pauses=pauses, delayed=delayed)


def compare(first, second):
    # Align the two dates by wall clock. Do not connect across either file's ends.
    old = [t for t,r in first if r[1] in STATION]
    new = [t-DAY for t,r in second if r[1] in STATION]
    if not old or not new:
        raise ValueError("Нет двух записей")
    start = max(MINIMUM, old[0], new[0])
    end = min(END-DAY, old[-1], new[-1])
    if seconds(start, end) < 60:
        raise ValueError("Мало общего времени")
    a = calculate([(t,r) for t,r in first if start <= t <= end])
    b = calculate([(t,r) for t,r in second if start+DAY <= t <= end+DAY])
    return start, end, a, b


def service_evidence(service, links, a, b):
    """Both the start of a SERVICE measurement and publication must be internal.

    Times in radio.txt have whole-second precision. Keep the one second guard
    at either end used for the independent Gateway checks. The collector and
    comparison both run on the office PC.
    """
    start, end = a.timestamp()+1, b.timestamp()-1
    findings = set()
    prev = a
    for stamp, row in service:
        if row[2] == "OK" and start < int(row[5]) <= int(row[4]) < end:
            findings.add("updated")
        if row[2] == "ERROR" and start < int(row[4]) < end:
            findings.add("timeout" if row[6] == "2" else "error")
        # The first read following b may contain an internal publication.
        # It does not establish recorder coverage or a read error during the gap.
        if stamp >= b:
            continue
        if seconds(prev, stamp)>5 or row[1] in ("UNREADABLE","EMPTY"):
            findings.add("log")
        prev = stamp
        if row[2] in ("STALE_PUBLICATION","STALE_SAMPLE"):
            findings.add("old")
        if row[2] in ("INVALID","UNREADABLE"):
            findings.add("missing")
    if seconds(prev, b)>5:
        findings.add("log")
    counts = Counter(row[1] for _, row in links)
    counts["invalid"] = sum(row[3]=="INVALID" for _, row in links)
    return findings, counts


def details(folder, result):
    # Stream Link.csv to avoid retaining a night of frame metadata.
    service = list(rows(folder, "Service.csv", (10,)))
    ts = [t for t,_ in service]
    if ts != sorted(ts):
        raise ValueError("Обратный ход часов наблюдателя")
    packets = iter(rows(folder, "Link.csv", (4,)))
    packet = next(packets, None)
    lower = packet[0] if packet else None
    for a,b in result["pauses"]:
        while packet and packet[0] <= a:
            packet = next(packets, None)
        section = []
        while packet and packet[0] < b:
            section.append(packet)
            packet = next(packets, None)
        samples = service[bisect_right(ts,a):bisect_left(ts,b)+1]
        found, counts = service_evidence(samples, section, a, b)
        covered = lower is not None and lower <= a and packet is not None
        yield a, b, found, counts if covered else None


def num(x, precision=1):
    return f"{x:.{precision}f}".replace(".",",")


def ratio(part, whole):
    return f"{part} из {whole} ({num(100*part/whole,2)} %)" if whole else "—"


def service_summary(folder, first, last):
    replies, errors, samples = set(), set(), Counter()
    interruptions = 0
    start, end = first.timestamp(), last.timestamp()
    previous = first
    for stamp, row in rows(folder, "Service.csv", (10,)):
        if not first <= stamp <= last:
            continue
        if stamp < previous:
            raise ValueError("Нарушен порядок отметок SERVICE")
        interruptions += seconds(previous,stamp) > 5
        previous = stamp
        samples[row[2]] += 1
        if row[2] == "OK" and start <= int(row[5]) <= int(row[4]) <= end:
            replies.add((row[3],row[4],row[5]))
        if row[2] == "ERROR" and start <= int(row[4]) <= end:
            errors.add((row[3],row[4]))
    if not samples:
        return "За этот интервал нет записей SERVICE."
    interruptions += seconds(previous,last) > 5
    return (f"Модем за время записи станции · разных успешных измерений SERVICE — {len(replies)}, "
            f"публикаций с ошибкой — {len(errors)}. Свежие значения при чтении на ПК — "
            f"{ratio(samples['OK'],sum(samples.values()))}. Перерывов в записи SERVICE дольше 5 с — {interruptions}.")


def adjacent_frequencies(records, pauses):
    """Closest drive block on each side, without skipping an incomplete block."""
    drives = [(t,r) for t,r in records if r[1]=="Приводы"]
    times = [t for t,_ in drives]

    def label(index, edge):
        if not 0 <= index < len(drives) or abs(seconds(times[index],edge)) > 10:
            return "нет блока"
        row = drives[index][1]
        values = confirmed_frequencies(row)
        positive = [f"№{i+1} · {num(hz)} Гц" for i,hz in enumerate(values) if hz]
        if positive:
            return ", ".join(positive)
        if values == [0]*4:
            return FOUR_ZERO
        return "нет полных данных"

    for a,b in pauses:
        yield (a,b), (label(bisect_right(times,a)-1,a),label(bisect_left(times,b),b))


def timeline(a,b,start,end):
    svg = ['<svg viewBox="0 0 1000 212" role="img" aria-label="Интервалы без новых блоков">']
    def pos(t):
        return 150+830*seconds(start,t)/seconds(start,end)
    for i in range(5):
        t = start+(end-start)*i/4
        x = pos(t)
        label = t.strftime("%H:%M:%S" if seconds(start,end)<600 else "%H:%M")
        anchor = "end" if i == 4 else "middle"
        svg.append(f'<path d="M{x} 34V201" stroke="#cad8df"/><text x="{x}" y="24" text-anchor="{anchor}">{label}</text>')
    for i,(data,off) in enumerate(((a,timedelta()),(b,DAY))):
        for j,(label,key,color) in enumerate((("Все блоки","pauses","#c14032"),("Частоты","delayed","#225baf"))):
            y=46+90*i+36*j
            short = ("ПЛК","ПЧ")[j]
            svg.append(f'<text class="wide" x="2" y="{y+14}">{25+i}.12 · {label}</text>'
                       f'<text class="compact" x="2" y="{y+18}">{25+i} · {short}</text>'
                       f'<rect x="150" y="{y}" width="830" height="19" fill="#e2ebee"/>')
            for t,u in data[key]:
                x=pos(t-off)
                width=max(2,pos(u-off)-x)
                svg.append(f'<rect x="{x}" y="{y}" width="{width}" height="19" fill="{color}"><title>{t:%H:%M:%S} – {u:%H:%M:%S} · {num(seconds(t,u))} с</title></rect>')
    return ''.join(svg)+'</svg>'


def comparison(a,b):
    def metrics(d):
        s=d["stats"]
        intervals=len(d["drives"])-1
        return [len(d["pauses"]),num(max((seconds(x,y) for x,y in d["pauses"]), default=0)),
                ratio(len(d["delayed"]),intervals),*(ratio(s["late_"+k],s["interval_"+k]) for k in "PZU"),
                ratio(s["incomplete"],intervals+1)," / ".join(map(str,d["missing"])),
                s["P"],ratio(s["run_nonzero"],s["run_read"])]
    labels=("Паузы в записи станции свыше 10 с","Самая длинная такая пауза, с",
            "Задержки частот свыше 15 с","После положительной частоты",
            "После четырёх нулей","После неполного блока без положительных Гц",
            "Неполные блоки ПЧ","Нет Гц у ПЧ 1 / 2 / 3 / 4, раз",
            "Блоки с положительной частотой","Отсчёты с командой RUN")
    return ''.join(f'<tr><th>{label}</th><td>{left}</td><td>{right}</td></tr>'
                   for label,left,right in zip(labels,metrics(a),metrics(b)))


def render(first, second):
    current = station(second, True)
    full = calculate(current)
    s = full["stats"]
    try:
        start, end, a, b = compare(station(first, False),current)
        comparison_section = f"""
<h2>Общие часы двух ночей · {start:%H:%M:%S} – {end:%H:%M:%S}</h2>
<p>Паузы в записи станции за одинаковое время — <b>{len(a['pauses'])}</b> в первую ночь и <b>{len(b['pauses'])}</b> во вторую.
Задержки обновления частот — <b>{len(a['delayed'])}</b> и <b>{len(b['delayed'])}</b> соответственно.</p>
<div class="scroll">{timeline(a,b,start,end)}</div>
<p>Красные отметки показывают паузы всех блоков свыше 10 с, синие — задержки частот свыше 15 с.
Короткие отметки расширены для видимости. Наведи курсор для точного времени.</p>
<div class="scroll"><table class="comparison"><thead><tr><th>Показатель</th><th>25 декабря</th><th>26 декабря</th></tr></thead>
<tbody>{comparison(a,b)}</tbody></table></div>
<p>Доли задержек относятся к промежуткам между соседними блоками ПЧ. Учитывается частота перед паузой.
Коды качества 1 и 2 учтены только при наличии численного значения, как в первой сводке.</p>"""
    except (OSError,ValueError,UnicodeError,csv.Error):
        comparison_section = '<h2>Общий интервал не подтверждён</h2><p>Для сравнения нужны две пригодные записи за одинаковые часы.</p>'
    try:
        events = list(details(second,full))
    except (OSError,ValueError,UnicodeError,csv.Error):
        events = [(a,b,{"unknown"},None) for a,b in full["pauses"]]
    try:
        modem = service_summary(second,full["first"],full["last"])
    except (OSError,ValueError,UnicodeError,csv.Error):
        modem = "Сведения о работе SERVICE за всю запись недоступны."
    edges = dict(adjacent_frequencies(current,full["pauses"]))
    quiet = sum(pair == (FOUR_ZERO, FOUR_ZERO) for pair in edges.values())
    descriptions = {"updated":"Новый ответ", "timeout":"Нет ответа SERVICE", "error":"Ошибка SERVICE", "old":"Просрочка",
                    "missing":"Нет чтения SERVICE", "log":"Пробел записи на ПК", "unknown":"Нет сверки"}
    event_rows = []
    for a,b,found,counts in sorted(events,key=lambda e:e[1]-e[0],reverse=True):
        desc = " · ".join(label for k,label in descriptions.items() if k in found) or "Нет новой пробы внутри"
        opc = "—" if counts is None else " / ".join(str(counts[k]) for k in ("Tx","Rx","ERR","invalid"))
        before, after = edges[a,b]
        event_rows.append(f"<tr><th>{a:%d.%m %H:%M:%S} – {b:%H:%M:%S}<br><small>{before} → {after}</small></th>"
                          f"<td>{num(seconds(a,b))}</td><td>{opc}</td><td>{desc}</td></tr>")
    longest = max((seconds(a,b) for a,b in full["pauses"]), default=0)
    stops = ratio(s["stop_samples"],len(full["drives"]))
    tail = ("После последнего блока и до 08:00 состояние неизвестно." if seconds(full["last"],END)>15 else "")
    responses = sum("updated" in event[2] for event in events)
    unknown = sum("unknown" in event[2] or "log" in event[2] for event in events)
    body = (f'<p>У всех четырёх ПЧ по 0 Гц с обеих сторон паузы — {quiet} из {len(events)}. '
            'Под временем указаны ближайшие блоки до и после паузы в пределах 10 с. '
            'Код 1 подтверждает ноль, код 2 — положительную частоту до 599 Гц.</p>'
            f'<p>Новый ответ модема внутри паузы — {responses} из {len(events)}. '
            f'Пробел в записи на ПК или отсутствие сверки — {unknown} из {len(events)}.</p>'
            '<div class="scroll"><table class="events"><thead><tr><th>Границы паузы</th><th>Секунды</th>'
            '<th>Tx / Rx / ERR / брак</th><th>Модем и запись</th></tr></thead><tbody>'
            +''.join(event_rows)+'</tbody></table></div>') if events else "<p>Таких пауз нет.</p>"
    return f"""<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Ошский · Две ночи наблюдения</title>
<style>
*{{box-sizing:border-box}}body{{background:#f2f6f8;color:#142e40;margin:0 auto;max-width:1080px;padding:clamp(16px,4vw,42px);font:16px/1.5 'Segoe UI',Arial,sans-serif;font-variant-numeric:tabular-nums}}
h1,h2{{line-height:1.18;letter-spacing:-.02em}}h1{{font-size:clamp(28px,4vw,42px);margin:4px 0 12px}}h2{{margin:34px 0 16px;font-size:23px}}p{{color:#395469;margin:10px 0 16px}}
header{{border-top:5px solid #077568;padding-top:15px;color:#065e54;font-weight:600}}
section{{display:grid;grid-template-columns:repeat(auto-fit,minmax(148px,1fr));background:#102f45;color:#e0eff1;margin:22px 0}}
section div{{padding:16px}}strong{{display:block;font-size:32px;color:white}}svg{{min-width:780px;font-size:15px;display:block}}text{{fill:#253f54}}
.scroll{{overflow-x:auto}}.compact{{display:none}}table{{width:100%;font-size:15px;border-collapse:collapse;background:white;min-width:615px}}
td,th{{padding:10px 12px;text-align:left;border-bottom:1px solid #d7e0e6}}th{{font-weight:600}}thead{{background:#d7e9eb}}tbody tr:nth-child(even){{background:#f9fbfc}}
@media screen and (max-width:660px){{
svg{{min-width:0;width:100%;font-size:28px}}.wide{{display:none}}.compact{{display:block}}
table,thead,tbody{{display:block;min-width:0}}tr{{display:grid;grid-template-columns:1fr 1fr}}
th:first-child,.events td:last-child{{grid-column:1/-1}}thead th:first-child,.events thead{{display:none}}
.events th{{background:#d7e9eb}}.events td:nth-child(2)::after{{content:" с"}}
.events td:nth-child(3)::before{{content:"Tx / Rx / ERR / брак";display:block;font-size:12px}}
.comparison tbody th{{color:#314859;background:#e5edf1}}.comparison thead th,.comparison td{{text-align:center}}
}}
@media print{{body{{padding:0}}.scroll{{overflow:visible}}svg,table{{min-width:0;width:100%}}tr{{break-inside:avoid}}}}
</style>
<header>ОШСКИЙ · 25–26 ДЕКАБРЯ 2026</header>
<h1>Когда пропадали показания</h1>
<p>Вторая запись · {full['first']:%d.%m %H:%M:%S} – {full['last']:%d.%m %H:%M:%S} по часам офисного ПК. {tail}</p>
<section><div><strong>{len(events)}</strong>Паузы в записи &gt; 10 с</div><div><strong>{num(longest)} с</strong>Самая длинная пауза</div>
<div><strong>{len(full['delayed'])}</strong>Задержки ПЧ &gt; 15 с</div><div><strong>{s['incomplete']}</strong>Неполные блоки ПЧ</div></section>
<h2>Что подтверждено за вторую запись</h2>
<p>Четыре ПЧ показывали 0 Гц при положении переключателя 0 и отсутствии RUN в <b>{stops}</b> блоках.
Учтены только показания с качеством 1 у всех ПЧ. Режим и RUN должны быть получены не более 10 с назад.</p>
<p>Ненулевой режим — {ratio(s['mode_nonzero'],s['mode_read'])}. Ненулевая маска RUN — {ratio(s['run_nonzero'],s['run_read'])}.
Блоков с частотой выше нуля — {s['P']}. По команде RUN нельзя установить вращение. Состояние внутри пауз неизвестно.</p>
<p>{modem}</p>
{comparison_section}
<h2>Все паузы второй записи свыше 10 с</h2>
<p>Самые длинные вверху. Tx и Rx — события отправки и приёма в MasterOPC, ERR — строки ошибок, брак — неверная длина или CRC. Тире означает отсутствие полного охвата журнала.</p>
{body}
<p>«Новый ответ» означает, что начало независимого измерения SERVICE и публикация попали внутрь паузы с отступом по 1 с от её краёв. Старая проба не считается ответом. Отсутствие новой пробы не доказывает отключение модема.</p>
<p>Паузы подсчитаны между сохранёнными ответами ПЛК. Пробел записи на ПК отмечается при недоступном или пустом журнале либо разрыве наблюдений более 5 с.
Отдельные счётчики могут пересекаться. По этим данным нельзя определить точную причину потери связи.</p></html>"""


def main(base, wait):
    if sys.platform != "win32":
        raise SystemExit("Нужен офисный ПК с местным временем записи")
    old, current = [base/f"Oshsky-Night-{day}" for day in (25,26)]
    target = current/REPORT
    stop = current/"STOP"
    if not current.is_dir() or not (current/"Station.csv").is_file() or target.exists():
        raise SystemExit("Проверьте папку результатов")
    ready = END+timedelta(minutes=1)
    now = datetime.now()
    if not datetime(2026,12,25,19) <= now or (now < ready and not wait):
        raise SystemExit("Для расчёта нужны завершённые записи")
    deadline = time.monotonic()+max(0,seconds(now,ready))+120
    while datetime.now()<ready:
        if stop.exists() or time.monotonic() >= deadline:
            return
        time.sleep(min(30,max(0,seconds(datetime.now(),ready))))
    if stop.exists() or any(p.is_symlink() or p.is_junction() for p in (base,old,current)):
        return
    html = render(old,current)
    if not stop.exists():
        with target.open("x",encoding="utf-8") as output:
            output.write(html)


if __name__=="__main__":
    if sys.argv[1:] not in ([],["--after-night"]):
        raise SystemExit("Допустим только --after-night")
    main(Path(__file__).resolve().parent, bool(sys.argv[1:]))
