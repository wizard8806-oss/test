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

from _runtime import fpc, fpc_units
from build_oshsky_phone_sql import QUERIES, SQL, pascal

DB = "oshsky_phone_test_only"
START = 1797768000123  # Exact episode time, deliberately off the minute boundary.
LEFT = START - 900_000
IMAGE = "mysql:8.0.40"


class PascalQueries(unittest.TestCase):
    def test_exact_read_queries(self):
        """Catch truncation, quoting, argument reordering and 32-bit date overflow."""
        inputs = [(4, 1, START, 53, LEFT, START + 60000), (51, 0, -1), (3, START)]
        calls, expected = [], []
        for (name, (func, _)), args in zip(QUERIES.items(), inputs, strict=True):
            calls.append(f"WriteLn({func}({', '.join(map(str, args))}));")
            sql = (SQL / name).read_text(encoding="utf-8").strip().removesuffix(";")
            for arg in args:
                sql = sql.replace("?", str(arg), 1)
            expected.append(" ".join(line.strip() for line in sql.splitlines()))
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
        ack = f"INSERT INTO {DB}.alarm_step VALUES (54,{START + 240000},'ACK',{START + 242000})"
        before = self.feed(3, 1)
        self.assertEqual(before[0][6], "NULL")
        for query in [
            ack,
            f"UPDATE {DB}.alarm_step SET at_ms=at_ms+1",
            f"DELETE FROM {DB}.alarm_step",
            f"INSERT INTO {DB}.alarm VALUES (55,1,'FAULT',3,{START})",
            f"UPDATE {DB}.reading SET hz=0",
            f"DELETE FROM {DB}.reading",
            "SELECT User FROM mysql.user",
        ]:
            self.sql("viewer", query + ";", error=1142)
        self.sql("writer", f"DELETE FROM {DB}.alarm;", error=1142)
        self.assertEqual(self.feed(3, 1), before)
        self.sql("writer", ack + ";")
        after = self.feed(3, 1)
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
