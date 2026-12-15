"""Check a repository fixture. The private 107-script review stays in Windows."""
import unittest
from pathlib import Path

from prepare_oshsky_scada_hint import HINT, OLD, change_hint, parse_scripts, prepare

FIXTURE = Path(__file__).resolve().parents[1] / "source/scada-native-08/Scripts.ssc"


class HintTests(unittest.TestCase):
    def test_only_one_literal(self):
        raw = FIXTURE.read_bytes()
        result = change_hint(raw, 7)
        self.assertEqual(len(raw)-len(result), 2*(len(OLD)-len(HINT)))
        self.assertNotIn(OLD.encode("utf-16-le"), result)
        self.assertEqual(result.count(HINT.encode("utf-16-le")), 1)
        self.assertEqual([a[1] for a, b in zip(parse_scripts(raw), parse_scripts(result))
                          if a != b], ["StationDiagnostics"])
        with self.assertRaisesRegex(ValueError, "original hint"):
            change_hint(result, 7)

    def test_wrong_source_and_changed_context(self):
        raw = FIXTURE.read_bytes()
        with self.assertRaisesRegex(ValueError, "counter review"):
            prepare(raw)
        with self.assertRaisesRegex(ValueError, "inventory"):
            change_hint(raw, 107)
        changed = raw.replace("if SpControlText = ''".encode("utf-16-le"),
                              "if SpControlText > ''".encode("utf-16-le"))
        with self.assertRaisesRegex(ValueError, "status handling"):
            change_hint(changed, 7)


def exercise_pascal():
    from validate_setpoint_control_01 import HARNESS, run_logic

    rows = parse_scripts(change_hint(FIXTURE.read_bytes(), 7))
    module = next("\n".join(row[3]) for row in rows if row[1] == "StationDiagnostics")
    checks = f"""
 Check(Trim(ProcessMainScope.Text)='{HINT.strip()}','idle hint has no empty suffix');
 Check(WriteCount=0,'rendering never writes');
 Tick(20,2);
 Check(Pos('Изменение недоступно',ProcessMainScope.Text)>0,'blocked state shows reason');
 Check(not ProcessSpApply.Enabled,'blocked state stays disabled');
 Prime;
"""
    marker = " for I:=3 to 100 do Tick(I,I);"
    if HARNESS.count(marker) != 1:
        raise ValueError("Unexpected Pascal harness")
    return run_logic(HARNESS.replace(marker, checks + marker), module_source=module)


if __name__ == "__main__":
    unittest.main()
