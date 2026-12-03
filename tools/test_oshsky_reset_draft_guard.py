"""Exercise the actual Pascal discard condition across delayed OPC replies."""
import ast
from pathlib import Path
import re
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "assets/scada/oshsky-ux-r4/OshskySelectiveReset.pas"


def discarded(**changes):
    source = SOURCE.read_text(encoding="utf-8")
    expression = re.search(
        r"if (\(ResetDraftDrive>0\) and \(\(\(Source<>2\).*?) then ResetForget;",
        source, re.S,
    ).group(1)
    expression = expression.replace("<>", "!=")
    expression = re.sub(r"(?<![<>=!])=(?!=)", "==", expression)
    tree = ast.parse(expression.replace("\n", " ").strip(), mode="eval")
    allowed = (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.Compare,
               ast.Name, ast.Load, ast.Constant, ast.Gt, ast.Lt, ast.NotEq, ast.Eq)
    assert all(isinstance(node, allowed) for node in ast.walk(tree))
    state = dict(ResetDraftDrive=1, Source=2, Drive=1, Phase=6,
                 Ticket=5, ResetBaseTicket=5, ResetLocalTicket=0)
    state.update(changes)
    return eval(compile(tree, str(SOURCE), "eval"), {"__builtins__": {}}, state)


class ResetDraftGuardTests(unittest.TestCase):
    def test_previous_terminal_snapshot_does_not_cancel_new_selection(self):
        self.assertFalse(discarded())

    def test_new_rejection_still_cancels_selection(self):
        self.assertTrue(discarded(Ticket=6))

    def test_new_pending_ticket_can_still_be_confirmed(self):
        self.assertFalse(discarded(Phase=1, Ticket=6, ResetLocalTicket=6))

    def test_other_source_and_changed_owned_ticket_still_cancel(self):
        self.assertTrue(discarded(Source=1, Phase=1))
        self.assertTrue(discarded(Phase=1, Ticket=7, ResetLocalTicket=6))


if __name__ == "__main__":
    unittest.main()
