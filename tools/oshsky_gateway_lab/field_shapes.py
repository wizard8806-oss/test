"""Offline timing sensitivity on ten recorded shapes. All frame bytes are synthetic."""
import csv
from pathlib import Path

from .drain import FirstReply
from .drain_trials import request, response


def shapes():
    path = Path(__file__).resolve().parents[2] / "docs/reports/oshsky-field-shapes-20261229.csv"
    with path.open(encoding="utf-8", newline="") as src:
        for row in csv.DictReader(src):
            event = row.pop("event_office")
            yield event, {key: int(value) for key, value in row.items()}


def simulate(row, *, budget, kind):
    """The trial cancellation boundary is separate from the 500 ms hold after a frame.

    Only the first two observed batch lengths are replayed. Unknown byte content
    is never reconstructed. Same-length stale is a negative control, not data.
    """
    if kind not in ("new", "crc", "stale"):
        raise ValueError("kind")
    size = row["expected_bytes"]
    gap = row["between_batches_ms"]
    if row["first_bytes"] != 1:
        if gap <= budget:
            raise ValueError("outside the recorded short-batch experiment")
        return "incomplete"
    if not row["zero_confirmed"] or row["second_bytes"] != size:
        raise ValueError("unknown layout")
    if gap > budget:
        return "expired"
    frame = response(size, 1000 if kind == "stale" else 3000)
    if kind == "crc":
        frame = frame[:-1] + bytes([frame[-1] ^ 1])
    # Timing baseline deliberately omits ambiguity veto: measure what it misses.
    receiver = FirstReply(request(size), 0, possible_old=())
    receiver.advance(0, bytes(1))
    receiver.advance(gap, frame)
    if receiver.state == "holding":
        receiver.advance(receiver.deadline+1)
    if receiver.result is None:
        return receiver.state
    return "fresh" if receiver.result == response(size, 3000) else "old"


def counts():
    rows = [r for _, r in shapes()]
    for budget in (50, 100, 125, 200, 500):
        values = [simulate(r, budget=budget, kind="new") for r in rows]
        bad = sum(simulate(r, budget=budget, kind="crc") in ("fresh", "old") for r in rows)
        old = sum(simulate(r, budget=budget, kind="stale") == "old" for r in rows)
        yield budget, values.count("fresh"), values.count("expired"), values.count("incomplete"), bad, old


if __name__ == "__main__":
    print("wait_ms fresh expired short accepted_bad_crc accepted_stale")
    for outcome in counts():
        print(*outcome)
