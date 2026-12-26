"""Two-night comparison on synthetic, local-only observations."""
import csv
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import compare_oshsky_nights as report
from oshsky_night_log import FIELDS, radio_sample
from test_oshsky_night_log import modem


T = datetime(2026,12,26,0,30)


def point(delta, hz="0,0", *, mode=None, run=0, quality="1"):
    row = [""]*23
    at = T+timedelta(seconds=delta)
    row[0] = at.isoformat(" ",timespec="milliseconds")
    if mode is not None:
        row[1],row[13],row[22] = "Станция",str(run),str(mode)
    else:
        row[1] = "Приводы"
        row[4:8] = ["0,0",hz,"0,0","0,0"]
        row[8:12] = ["1",quality,"1","1"]
    return at,row


def save(path, header, data):
    with path.open("w",newline="",encoding="utf-8-sig") as f:
        out = csv.writer(f,delimiter=";")
        out.writerow(header)
        out.writerows(data)


def example(base):
    old, current = [base/f"Oshsky-Night-{d}" for d in (25,26)]
    for folder in (old,current):
        folder.mkdir()
    past = []
    for i in range(0,181,6):
        t,row = point(i, "26,7", quality="2") if i in (30,108) else point(i)
        if i in (36,42,114,120,126):
            continue
        row[0] = (t-report.DAY).isoformat(" ",timespec="milliseconds")
        past.append(row[:-1])
    save(old/"Station.csv", FIELDS, past)
    lines = []
    for i in range(0,181,6):
        if i in (18,24,30,36):
            continue
        lines.extend([point(i,mode=0)[1],point(i+1,quality="0" if i==54 else "1")[1]])
    save(current/"Station.csv", (*FIELDS,"Режим ПЛК"),lines)
    snapshots = []
    for sec in range(0,181,2):
        now=T+timedelta(seconds=sec)
        epoch=int(now.timestamp())
        snapshots.append([str(now),"READ",*radio_sample(modem(epoch),epoch)])
    save(current/"Service.csv",("Время ПК",)+("",)*9,snapshots)
    events = [[str(T+timedelta(seconds=i)),kind,"",""] for i,kind in
              [(0,"Tx"),(18,"Tx"),(19,"ERR"),(21,"ERR"),(55,"Rx")]]
    save(current/"Link.csv",("Время ПК","Событие","Байт","CRC"),events)
    return old,current


class Compare(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.old,self.new = example(self.base)

    def test_real_zero_missing_positive_and_strict_thresholds(self):
        data = [point(0,mode=0),point(1),point(11,mode=0),point(16,"25,0",quality="2"),
                point(31.001,"0,0",quality="0"),point(37,"")]
        result=report.calculate(data)
        s=result["stats"]
        self.assertEqual((s["Z"],s["P"],s["U"]),(1,1,2))
        self.assertEqual((s["late_Z"],s["late_P"],s["late_U"]),(0,1,0))
        self.assertEqual((s["stop_samples"],len(result["pauses"])),(1,1))
        self.assertEqual(result["missing"],[0,2,0,0])

    def test_unconfirmed_and_run_never_count_as_stop(self):
        data = [point(0),point(1,mode=0,run=2),point(2),point(5,mode=12),point(8),
                point(9,mode=0),point(15,quality="2"),point(26)]
        s = report.calculate(data)["stats"]
        self.assertEqual(s["Z"],5)
        self.assertEqual(s["stop_samples"],0)
        self.assertEqual(s["mode_nonzero"],1)
        self.assertEqual(s["run_nonzero"],1)

    def test_align_by_clock_and_cut_off_the_evening(self):
        old = report.station(self.old,False)
        data = [point(-3600,"25")]+report.station(self.new, True)
        start,end,a,b = report.compare(old,data)
        self.assertEqual((start,end),(T-report.DAY,T-report.DAY+timedelta(minutes=3)))
        self.assertEqual((len(a["delayed"]),len(b["delayed"])),(2,1))
        self.assertEqual(b["stats"]["P"],0)
        self.assertEqual(len(b["pauses"]),1)
        gap, = report.details(self.new,b)
        self.assertEqual(gap[2],{"updated"})
        self.assertEqual(gap[3]["ERR"],2)
        with self.assertRaises(ValueError):
            report.compare(old,[point(2000),point(2060)])

    def test_only_internal_independent_measurements_and_no_stale_reuse(self):
        service=[]
        for i in range(2,18,2):
            stamp=T+timedelta(seconds=i)
            row=["","READ","OK","1",str(int(T.timestamp()+5)),str(int(T.timestamp())-1),"0"]
            service.append((stamp,row))
        def found():
            return report.service_evidence(service,[],T,T+timedelta(seconds=18))[0]
        self.assertEqual(found(),set())
        service[4][1][2]="ERROR"
        self.assertEqual(found(),{"error"})
        service[1][1][1]="UNREADABLE"
        self.assertEqual(found(),{"error","log"})
        service[6][1][5]=str(int(T.timestamp()+3))
        self.assertEqual(found(),{"error","log","updated"})

    def test_two_sides_do_not_extend_state_through_pause(self):
        data = [point(0),point(1,quality="2"),point(30,"26,7",quality="2"),point(60)]
        gaps = [(T+timedelta(seconds=x),T+timedelta(seconds=y))
                for x,y in ((3,20),(30,46),(30,50))]
        edges = dict(report.adjacent_frequencies(data,gaps))
        self.assertEqual(edges[gaps[0]],("нет полных данных","№2 · 26,7 Гц"))
        self.assertEqual(edges[gaps[1]],("№2 · 26,7 Гц","нет блока"))
        self.assertEqual(edges[gaps[2]],("№2 · 26,7 Гц","4 × 0 Гц"))

    def test_quality_must_match_frequency_at_both_edges(self):
        for q,hz,expected in (("0","0",None),("1","0",0),("1","27,6",None),
                              ("2","0",None),("2","27,6",27.6),("2","599",599),
                              ("2","599,1",None),("2","",None)):
            row = point(0,hz,quality=q)[1]
            self.assertEqual(report.confirmed_frequencies(row),[0,expected,0,0])
        self.assertIn("4 × 0 Гц → 4 × 0 Гц",report.render(self.old,self.new))

    def test_first_read_after_gap_has_publication_strictly_inside(self):
        end = T+timedelta(seconds=12)
        last = int(end.timestamp())
        data = [(end+timedelta(seconds=1),["","UNREADABLE","OK","3",str(last-2),str(last-4)])]
        def found():
            return report.service_evidence(data,[],T,end)[0]
        self.assertEqual(found(),{"log","updated"})
        data[0][1][4] = str(last-1)
        self.assertEqual(found(),{"log"})

    def test_service_coverage_without_any_gaps_in_station(self):
        data = []
        for sec,stamp,code in [(1,-1,0),(2,1,0),(4,1,0),(6,4,2),(12,4,2)]:
            epoch = int(T.timestamp())
            data.append([str(T+timedelta(seconds=sec)),"READ",
                         *radio_sample(modem(epoch+stamp,state=code),epoch+sec)])
        save(self.new/"Service.csv",("Время ПК",)+("",)*9,data)
        text = report.service_summary(self.new,T,T+timedelta(seconds=15))
        for part in ("измерений SERVICE — 1","публикаций с ошибкой — 1","3 из 5","дольше 5 с — 1"):
            self.assertIn(part,text)
        save(self.new/"Station.csv",(*FIELDS,"Режим ПЛК"),[point(s)[1] for s in (0,5,10,15)])
        page = report.render(self.old,self.new)
        self.assertIn("Таких пауз нет",page)
        self.assertIn(text,page)

    def test_partial_last_row_missing_files_and_no_html_injection(self):
        with (self.new/"Station.csv").open("ab") as out:
            out.write(b"<script>untrusted")
        (self.old/"Station.csv").unlink()
        (self.new/"Service.csv").unlink()
        text=report.render(self.old,self.new)
        self.assertIn("Нет сверки",text)
        self.assertIn("Общий интервал не подтверждён",text)
        self.assertNotIn("<script",text)
        self.assertNotIn("untrusted",text)

    @patch("compare_oshsky_nights.sys.platform","win32")
    @patch("compare_oshsky_nights.datetime",wraps=datetime)
    def test_after_deadline_single_local_output_and_stop(self,clock):
        clock.now.return_value=report.END
        target=self.new/report.REPORT
        def tick(delay):
            clock.now.return_value+=timedelta(seconds=delay)
        with patch.object(report.time,"sleep",tick):
            with self.assertRaises(SystemExit):
                report.main(self.base,False)
            report.main(self.base,True)
        self.assertEqual(clock.now.return_value,report.END+timedelta(minutes=1))
        text=target.read_text("utf-8")
        for needle in ("<svg","Новый ответ","1 / 0 / 2 / 0","26 декабря"):
            self.assertIn(needle,text)
        with self.assertRaises(SystemExit):
            report.main(self.base,True)
        target.unlink()
        (self.new/"STOP").touch()
        report.main(self.base,False)
        self.assertFalse(target.exists())


if __name__=="__main__":
    unittest.main()
