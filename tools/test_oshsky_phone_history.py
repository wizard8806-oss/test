"""Opt-in MySQL 8.0.40 integration tests for the disposable TEST_ONLY archive.

Run with OSHSKY_MYSQL_TEST=1 after pulling mysql:8.0.40. Uses only a new
container, its Unix socket and synthetic data. No production connection option.
"""
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import time
import unittest

from _runtime import fpc, fpc_units, PWSH
from audit_oshsky_phone_queue import compare
from build_oshsky_phone_sql import QUERIES, SQL, pascal

DB = "oshsky_phone_test_only"
START = 1797768000123  # Exact episode time, deliberately off the minute boundary.
LEFT = START - 900_000
IMAGE = "mysql:8.0.40"


class LogComparison(unittest.TestCase):
    def test_locate_gaps_across_stages(self):
        with tempfile.TemporaryDirectory() as root:
            source, accepted, sql = (Path(root) / name for name in ("a.csv", "b.csv", "c.csv"))
            header = "run_id,seq,observed_ms"
            lines = [f"1,{i},{START+i}" for i in range(6)]
            source.write_text("\n".join([header, *lines[1:5]]), encoding="utf-8-sig")
            accepted.write_text("\n".join([header, *lines[2:5], lines[4]]), encoding="utf-8")
            sql.write_text("\n".join([header + ",drive", lines[3]+",4", lines[3]+",4",
                *(f"1,4,{START},{n}" for n in range(1, 5))]), encoding="utf-8")
            result = compare(source, accepted, sql, 1, 0, 4)
            self.assertFalse(result["ok"])
            self.assertEqual(result["issues"], dict(missing_source=[0], missing_at_adapter=[1],
                              missing_in_sql=[2], wrong_drives=[3], time_mismatch=[4]))
            self.assertEqual(result["redeliveries"], 1)
            with self.assertRaises(ValueError):
                compare(source, accepted, sql, 2, 0, 4)


class PascalQueries(unittest.TestCase):
    def test_exact_read_queries(self):
        """Catch truncation, quoting, argument reordering and 32-bit date overflow."""
        inputs = {
            "viewer-event-clock.sql": (51, 4, START - 1000, 60000),
            "feed.sql": (4, 1, START, 53, LEFT, START + 60000),
            "minutes.sql": (51, 0, -1),
            "readings.sql": (3, START),
            "curve.sql": (4, LEFT),
        }
        self.assertEqual(inputs.keys(), QUERIES.keys())
        calls, expected = [], []
        for name, (func, params) in QUERIES.items():
            args = inputs[name]
            self.assertEqual(len(args), len(params), name)
            calls.append(f"WriteLn({func}({', '.join(map(str, args))}));")
            sql = (SQL / name).read_text(encoding="utf-8").strip().removesuffix(";")
            # A single-line comment would swallow the generated one-line query.
            sql = " ".join(line.strip() for line in sql.splitlines() if not line.lstrip().startswith("--"))
            self.assertEqual(sql.count("?"), len(args), name)
            for arg in args:
                sql = sql.replace("?", str(arg), 1)
            expected.append(sql)
        program = "program PhoneQuery; uses SysUtils;\n" + pascal() + "\nbegin\n" + "\n".join(calls) + "\nend."
        compiler = fpc()
        with tempfile.TemporaryDirectory(prefix="oshsky-phone-") as directory:
            src = Path(directory) / "PhoneQuery.pas"
            src.write_text(program, encoding="utf-8")
            subprocess.run([str(compiler), "-Mdelphi", "-Cr", "-Co",
                            *(f"-Fu{u}" for u in fpc_units(compiler)), str(src)],
                           cwd=directory, check=True, timeout=30)
            exe = src.with_suffix(".exe" if os.name == "nt" else "")
            actual = subprocess.check_output([str(exe)], text=True, timeout=10)
        self.assertEqual([line.rstrip() for line in actual.splitlines()], expected)


@unittest.skipUnless(os.getenv("OSHSKY_MYSQL_TEST") == "1", "requires a disposable MySQL container")
class PhoneHistory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.keys = {user: secrets.token_hex(20) for user in ("root", "writer", "viewer")}
        cls.container = subprocess.check_output(
            ["docker", "run", "-d", "--rm", "--pull=never", "--network=none",
             "-e", "MYSQL_ROOT_PASSWORD", IMAGE, "--skip-networking", "--mysqlx=OFF",
             "--performance-schema=OFF", "--innodb-buffer-pool-size=32M"],
            env=dict(os.environ, MYSQL_ROOT_PASSWORD=cls.keys["root"]), text=True
        ).strip()
        cls.addClassCleanup(subprocess.run, ["docker", "stop", cls.container],
                            stdout=subprocess.DEVNULL, check=True, timeout=60)
        cls.wait_for_server()
        cls.sql("root", (SQL / "schema.sql").read_text(encoding="utf-8"))
        for user, role in (("writer", "oshsky_lab_publish"), ("viewer", "oshsky_lab_view")):
            cls.sql("root", f"""
                CREATE USER '{user}'@'localhost' IDENTIFIED BY '{cls.keys[user]}';
                GRANT '{role}' TO '{user}'@'localhost';
                SET DEFAULT ROLE '{role}' TO '{user}'@'localhost';
            """)
        cls.sql("writer", f"""
            INSERT INTO {DB}.alarm VALUES
              (50,0,'PRESSURE',NULL,{START - 200000}),
              (51,4,'FAULT',9,{START}), (52,4,'NO_REPLY',NULL,{START + 180000}),
              (53,4,'FAULT',9,{START + 240000}), (54,3,'FAULT',9,{START + 240000});
            INSERT INTO {DB}.alarm_step VALUES
              (51,{START},'CLEAR',{START + 120000}),
              (51,{START},'ACK',{START + 130000}),
              (52,{START + 180000},'CLEAR',{START + 220000}),
              (53,{START + 240000},'ACK',{START + 241000});
        """)
        rows = []
        for sec in range(1801):
            # A break spanning two consecutive minutes, then an empty minute.
            if 1193 <= sec < 1207 or 1320 <= sec < 1380:
                continue
            for drive in range(1, 5):
                hz = "42.5" if drive == 4 and sec < 900 else "0"
                amps = "1.2" if hz == "42.5" else "0"
                if drive == 4 and 1080 <= sec < 1120:
                    hz = amps = "NULL"
                pressure = "NULL" if sec == 700 else "3.82"
                run, seq = (1, sec) if sec < 1501 else (2, sec - 1501)
                rows.append(f"({run},{seq},{drive},{LEFT + sec * 1000},{hz},{amps},{pressure},4.3)")
        cls.sql("writer", f"INSERT INTO {DB}.reading VALUES " + ",".join(rows) + ";")

    @classmethod
    def sql(cls, user, query, *, error=None):
        proc = subprocess.run(
            ["docker", "exec", "-i", "-e", "MYSQL_PWD", cls.container, "mysql",
             "--protocol=SOCKET", "-u", user, "--batch", "--raw", "--skip-column-names"],
            input=query, text=True, capture_output=True, timeout=25,
            env=dict(os.environ, MYSQL_PWD=cls.keys[user])
        )
        if error:
            if not proc.returncode or f"ERROR {error} " not in proc.stderr:
                raise AssertionError(f"Expected SQL error {error}, got {proc.stderr}")
            return
        if proc.returncode:
            raise RuntimeError(proc.stderr)
        return [line.split("\t") for line in proc.stdout.splitlines()]

    @classmethod
    def wait_for_server(cls):
        for _ in range(90):
            # Ignore the temporary server used by the image's entrypoint.
            comm = subprocess.check_output(["docker", "exec", cls.container, "cat", "/proc/1/comm"],
                                           text=True).strip()
            if comm == "mysqld":
                try:
                    result = cls.sql("root", "SELECT VERSION(), @@skip_networking;")
                except RuntimeError:
                    pass
                else:
                    if result != [["8.0.40", "1"]]:
                        raise AssertionError(result)
                    return
            time.sleep(1)
        raise RuntimeError("The isolated MySQL server did not start")

    def read(self, name, *args):
        stmt = (SQL / name).read_text(encoding="utf-8").strip().removesuffix(";")
        self.assertEqual(stmt.count("?"), len(args))
        params = ", ".join(f"@p{i}" for i in range(len(args)))
        bind = " ".join(f"SET @p{i}={int(v)};" for i, v in enumerate(args))
        escaped = stmt.replace("'", "''")
        return self.sql("viewer", f"{bind} PREPARE q FROM '{escaped}'; "
                        f"EXECUTE q USING {params};")

    def feed(self, drive=0, state=0, before_ms=0, before_id=0, since=0, until=0):
        return self.read("feed.sql", drive, state, before_ms, before_id, since, until)

    def test_episodes(self):
        all_events = self.feed()
        self.assertEqual([e[0] for e in all_events], ["54", "53", "52", "51", "50"])
        self.assertEqual(self.feed(4, 1), [all_events[1]])
        self.assertEqual(self.feed(4, 2), all_events[2:4])
        self.assertEqual(self.feed(0, 0, START + 240000, 54), all_events[1:])
        self.assertEqual(self.feed(since=START, until=START + 240000), all_events[2:4])
        self.assertEqual(all_events[1][5:], ["NULL", str(START + 241000), "NULL", "0", "1"])
        self.assertEqual(all_events[2][2:4], ["NO_REPLY", "NULL"])
        self.assertEqual(all_events[2][6:], ["NULL", "40000", "1", "0"])
        self.assertEqual(all_events[3][5:], [str(START + 120000), str(START + 130000), "120000", "1", "1"])

    def test_only_a_publishes(self):
        # Exercise the archive role. Simple-SCADA's own message bar needs a separate Web test.
        before = self.feed()
        pending = [e for e in before if e[6] == "NULL"]
        self.assertEqual([e[0] for e in pending], ["54", "52", "50"])  # Includes a cleared event.
        steps = [f"({e[0]},{e[4]},'ACK',{START + 242000})" for e in pending]
        insert = f"INSERT INTO {DB}.alarm_step VALUES "
        ack = insert + steps[0]
        for query in [
            ack,
            insert + ",".join(steps),
            f"UPDATE {DB}.alarm_step SET at_ms=at_ms+1",
            f"DELETE FROM {DB}.alarm_step",
            f"INSERT INTO {DB}.alarm VALUES (55,1,'FAULT',3,{START})",
            f"INSERT INTO {DB}.reading VALUES (3,1,4,{START},35,11,3.8,4.2)",
            f"UPDATE {DB}.reading SET hz=0",
            f"DELETE FROM {DB}.reading",
            "SELECT User FROM mysql.user",
        ]:
            self.sql("viewer", query + ";", error=1142)
        self.sql("writer", f"DELETE FROM {DB}.alarm;", error=1142)
        self.assertEqual(self.feed(), before)
        self.sql("writer", ack + ";")
        after = self.feed()
        self.assertEqual(after[1:], before[1:])
        self.assertEqual(after[0][:6], before[0][:6])
        self.assertEqual(after[0][6:], [str(START + 242000), "NULL", "0", "1"])

    def test_bad_writes(self):
        self.sql("writer", f"INSERT INTO {DB}.alarm VALUES (55,4,'NO_REPLY',9,{START});", error=3819)
        self.sql("writer", f"INSERT INTO {DB}.alarm VALUES (55,0,'FAULT',9,{START});", error=3819)
        self.sql("writer", f"INSERT INTO {DB}.alarm_step VALUES (51,{START},'ACK',{START});", error=1062)
        self.sql("writer", f"INSERT INTO {DB}.alarm_step VALUES (54,{START},'ACK',{START});", error=1452)
        self.sql("writer", f"INSERT INTO {DB}.alarm_step VALUES (54,{START + 240000},'ACK',{START});",
                 error=3819)
        self.sql("writer", f"INSERT INTO {DB}.reading VALUES (1,0,1,{LEFT},0,0,0,0);", error=1062)

    def test_actual_zero_and_missing_data(self):
        chart = self.read("minutes.sql", 51, 0, 0)
        self.assertEqual([int(b[2]) for b in chart], list(range(30)))
        self.assertEqual(chart[0][:4], ["51", "4", "0", str(LEFT)])
        self.assertEqual(chart[-1][4:6], [str(LEFT + 1800000), "60"])
        self.assertEqual(chart[14][8:12], ["OK", "42.500", "42.500", "1.200"])
        self.assertEqual(chart[15][3], str(START))
        self.assertEqual(chart[15][8:12], ["OK", "0.000", "0.000", "0.000"])
        self.assertEqual(chart[18][9:14], ["NULL", "NULL", "NULL", "3.820", "3.820"])
        self.assertEqual(chart[18][-4:], ["0", "0", "1", "1"])
        self.assertEqual(chart[15][-4:], ["1", "1", "1", "1"])
        self.assertEqual(chart[11][10:16], ["42.500", "1.200", "NULL", "NULL", "4.300", "4.300"])
        self.assertEqual(self.read("minutes.sql", 51, 3, 0)[18][10], "0.000")
        self.assertEqual(chart[20][8:11], ["GAP", "NULL", "NULL"])
        self.assertEqual(chart[22][8:11], ["EMPTY", "NULL", "NULL"])
        self.assertEqual(chart[23][8:11], ["OK", "0.000", "0.000"])
        self.assertEqual(chart[25][8:11], ["RESTART", "NULL", "NULL"])
        self.assertEqual(self.read("minutes.sql", 51, 0, 1)[14][3], str(START))
        self.assertEqual(self.read("minutes.sql", 999, 0, 0), [])
        self.assertEqual(self.read("minutes.sql", 51, 5, 0), [])

    def test_drill_down(self):
        raw = self.read("readings.sql", 4, START + 180000)
        self.assertEqual(len(raw), 60)
        self.assertEqual(raw[39][4:6], ["NULL", "NULL"])
        self.assertEqual(raw[39][-4:], ["0", "0", "1", "1"])
        self.assertEqual(raw[40][0], str(START + 220000))
        self.assertEqual(raw[40][4:6], ["0.000", "0.000"])
        self.assertEqual(raw[40][-4:], ["1", "1", "1", "1"])
        self.assertEqual(self.read("readings.sql", 4, LEFT + 1320000), [])

    def test_rolling_window(self):
        chart = self.read("minutes.sql", 0, 4, 0)
        self.assertEqual(len(chart), 30)
        self.assertEqual(int(chart[-1][4]) - int(chart[0][3]), 1800000)
        self.assertEqual(self.read("minutes.sql", 0, 0, 0), [])
        self.assertEqual(self.read("minutes.sql", 50, 0, 0), [])

    def test_event_clock_keeps_source_and_cursor_when_comparing_drives(self):
        cursor = START - 1000
        for drive, hz in [(4, "42.500"), (1, "0.000"), (4, "42.500")]:
            with self.subTest(drive=drive):
                rows = self.read("viewer-event-clock.sql", 51, drive, cursor, 60000)
                self.assertEqual(len(rows), 121)
                matches = [r for r in rows if r[-3] == "1"]
                self.assertEqual(len(matches), 1)
                point = matches[0]
                self.assertEqual(point[:5], ["51", "4", "FAULT", "9", str(START)])
                self.assertEqual(point[7:12], [str(drive), "1", "899", str(cursor), hz])
                self.assertEqual(point[-4:], [str(cursor), "1", "1", "1"])

        # No sample at this second. A nearby reading is useful only as context.
        gap = START + 300000
        rows = self.read("viewer-event-clock.sql", 51, 4, gap, 900000)
        self.assertTrue(all(r[-4:-1] == [str(gap), "0", "0"] for r in rows))
        self.assertEqual([r[10] for r in rows if r[-1] == "1"], [str(gap + 7000)])

    def test_curve(self):
        start = int(self.read("minutes.sql", 51, 0, 0)[0][3])
        points = self.read("curve.sql", 4, start)
        self.assertEqual(len(points), 1726)
        self.assertEqual([p[-1] for p in points if p[-1] != "CONTINUE"],
                         ["FIRST", "TIME", "TIME", "RESTART"])
        self.assertEqual(points[1080][8:12], ["0", "0", "1", "1"])
        self.assertEqual(points[1120][4:6], ["0.000", "0.000"])
        self.assertEqual(points[-1][0], str(start + 1799000))
        # Two lost sequence numbers within a few seconds are still a gap.
        self.sql("writer", f"INSERT INTO {DB}.reading VALUES "
                 "(91,1,4,1690000000000,35,11,3.8,4.3),(91,4,4,1690000003000,0,0,3.8,4.3);")
        self.assertEqual(self.read("curve.sql", 4, 1690000000000)[1][-1], "SEQ")

    def test_short_pauses_with_continuous_numbers(self):
        # A one-second lab feed can catch up in a burst without replacing missed samples.
        start = LEFT + 120 * 60000
        seconds = list(range(180))
        seconds[10:23] = [23] * 13
        seconds[70:79] = [79] * 9
        rows = [f"(92,{i},4,{start + sec * 1000},0,0,3.8,4.3)" for i, sec in enumerate(seconds)]
        self.sql("writer", f"INSERT INTO {DB}.reading VALUES " + ",".join(rows) + ";")
        points = self.read("curve.sql", 4, start)
        self.assertEqual([int(p[3]) for p in points if p[-1] == "TIME"], [10, 70])
        self.assertEqual(points[11][-1], "CLOCK")
        self.assertEqual(points[24][-1], "CONTINUE")
        bins = self.read("minutes.sql", 51, 4, 120)
        self.assertEqual([b[8] for b in bins[:4]], ["PARTIAL", "PARTIAL", "OK", "EMPTY"])
        self.assertEqual(bins[0][5], "60")
        self.assertEqual(bins[0][9:11], ["0.000", "0.000"])
        self.assertEqual(bins[0][-4:], ["1", "1", "1", "1"])

    def test_queued_readings(self):
        tools = Path(__file__).parent.resolve()
        with tempfile.TemporaryDirectory(prefix="phone-replay-") as root:
            inbox = Path(root) / "in"
            receipts = Path(root) / "verified"
            inbox.mkdir()
            receipts.mkdir()
            source, accepted, sql = (Path(root) / name for name in ("a.csv", "received.csv", "db.csv"))
            header = "run_id,seq,observed_ms"
            source.write_text(header + "\n" + "".join(f"17,{i},{1700000000000+i*1000}\n"
                              for i in range(1, 1875)), encoding="ascii")
            accepted.write_text(header + "\n", encoding="ascii")
            compiler = fpc()
            fixture = Path(root) / "fixture.pas"
            code = (tools / "lab_queue_fixture.pas").read_text(encoding="utf-8")
            fixture.write_text(code.replace("@@QUEUE@@", (SQL / "LabQueue.pas").read_text()), encoding="utf-8")
            subprocess.run([str(compiler), "-Mdelphi", "-Cr", "-Co",
                            *(f"-Fu{u}" for u in fpc_units(compiler)), str(fixture)],
                           cwd=root, check=True, timeout=30)
            subprocess.run([str(fixture.with_suffix(".exe" if os.name == "nt" else ""))],
                           cwd=inbox, check=True, timeout=60)

            def batch(phase):
                result = subprocess.check_output([
                    PWSH, "-NoProfile", "-NonInteractive", "-File", str(tools / "test_oshsky_queue.ps1"),
                    str(SQL / "ArchiveBatch.ps1"), self.container, str(inbox), str(receipts), phase
                ], text=True, timeout=180, env=dict(os.environ, TEST_VIEW=self.keys["viewer"],
                    TEST_INSERT=self.keys["writer"], HOME=root, XDG_CACHE_HOME=root, XDG_DATA_HOME=root, XDG_CONFIG_HOME=root))
                if phase != "replay":
                    self.assertIn("expected=" + phase, result)
                return result

            def counts():
                return self.sql("viewer", f"SELECT COUNT(*),COUNT(DISTINCT seq) FROM {DB}.reading WHERE run_id=17;")

            self.assertEqual(len(list(inbox.iterdir())), 1874)
            incomplete = inbox / "oshq_17_1875.txt"
            incomplete.write_text("Q1|17_1875|1700001875000|", encoding="ascii")
            batch("outage")
            self.assertEqual(counts(), [["0", "0"]])
            batch("lost")
            self.assertEqual(counts(), [["2000", "500"]])
            self.assertEqual(len(list(receipts.iterdir())), 0)
            self.assertIn("verified=1874 deferred=1", batch("replay"))
            self.assertEqual(counts(), [["7496", "1874"]])
            self.assertEqual(len(list(receipts.iterdir())), 1874)
            db_rows = self.sql("viewer", f"SELECT run_id,seq,observed_ms,drive FROM {DB}.reading WHERE run_id=17;")
            sql.write_text(header + ",drive\n" + "\n".join(",".join(r) for r in db_rows), encoding="ascii")
            check = compare(source, accepted, sql, 17, 1, 1874)
            self.assertTrue(check["ok"], check["issues"])
            self.assertEqual(check["redeliveries"], 1000)
            self.assertEqual(list(inbox.iterdir()), [incomplete])
            self.assertEqual(self.sql("viewer", f"SELECT COUNT(*),COUNT(hz),COUNT(pressure_bar) "
                f"FROM {DB}.reading WHERE run_id=17 GROUP BY drive ORDER BY drive;"),
                [["1874", "1874", "1873"]] * 3 + [["1874", "1859", "1873"]])
            original = receipts / "oshq_17_1.txt"
            copy = inbox / original.name
            copy.write_bytes(original.read_bytes())
            self.assertIn("verified=1 deferred=1", batch("replay"))
            copy.write_bytes(original.read_bytes().replace(b"3800", b"3900"))
            batch("conflict")
            self.assertTrue(copy.exists())
            self.assertEqual(counts(), [["7496", "1874"]])
            copy.unlink()
            partial = inbox / "oshq_18_1.txt"
            partial.write_bytes(original.read_bytes().replace(b"17_1", b"18_1"))
            self.sql("writer", f"INSERT INTO {DB}.reading VALUES (18,1,1,1700000001000,48,18,3.8,4.3);")
            batch("partial")
            self.assertTrue(partial.exists())

    def test_restart(self):
        def snapshot():
            return self.feed(), self.read("minutes.sql", 51, 0, 0), self.read("readings.sql", 4, START)
        before = snapshot()
        subprocess.run(["docker", "restart", self.container], check=True,
                       stdout=subprocess.DEVNULL, timeout=60)
        self.wait_for_server()
        self.assertEqual(snapshot(), before)
        self.sql("viewer", f"DELETE FROM {DB}.alarm;", error=1142)


if __name__ == "__main__":
    unittest.main(verbosity=2)
