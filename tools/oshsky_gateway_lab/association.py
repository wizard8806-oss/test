"""Offline comparison of reply guards. No network, hardware data or wire writes.

request_id models a hypothetical end-to-end identifier returned by the source.
It is deliberately absent in the RTU examples. No arrival-time label can supply it.
"""
from dataclasses import dataclass


# Response lengths only, from the repeating 18-read V4 cycle.
SIZES = (13, 57, 45, 57, 9, 23, 7, 7, 37, 15, 7, 57, 39, 9, 17, 41, 25, 45)
FIELDS = ("auto", "followers", "manual1", "manual2", "manual3", "manual4")


def admit_length(observed, expected, history, *, leading_zero, window):
    """Additional guard *after* frame validation. No knowledge of the true source."""
    if type(window) is not int or not 0 <= window < len(SIZES):
        raise ValueError("invalid history window")
    if observed != expected:
        return False
    if not leading_zero or not window:
        return True
    return len(history) >= window and observed not in history[-window:]


def compare_cycle(window, *, leading_zero=True, sizes=SIZES):
    """Count different-position duplicates, previous-cycle duplicates and good reads."""
    if len(sizes) != len(SIZES):
        raise ValueError("expected one full V4 cycle")
    wrong_position = previous_cycle = good = 0
    blocked = []
    for i, expected in enumerate(sizes):
        history = sizes[i+1:] + sizes[:i]
        options = dict(leading_zero=leading_zero, window=window)
        wrong_position += sum(admit_length(length, expected, history, **options) for length in history)
        # A reply for this same position in the previous cycle has exactly
        # the same length as the good one. Count both outcomes explicitly.
        if admit_length(expected, expected, history, **options):
            previous_cycle += 1
            good += 1
        else:
            blocked.append(i + 1)
    return wrong_position, previous_cycle, good, tuple(blocked)


@dataclass(frozen=True)
class Receipt:
    """Symbolic receipt. FC06 echoes the value, FC16 echoes the word count."""
    field: str
    kind: str
    echo: int
    request_id: int | None = None
    intact: bool = True
    prefixed: bool = False
    exception: bool = False


@dataclass(frozen=True)
class Sample:
    field: str
    value: int
    # Whether the local checks for usable observations passed. They do not
    # prove which operation produced these bytes.
    usable: bool
    request_id: int | None = None


class SettingTrial:
    """One virtual operator action. Terminal results cannot schedule another action.

    The experiment uses invented units and clock ticks. No register mapping, output
    frames, connection, retry queue or path to the real settings exists here.
    """
    def __init__(self, field, target, kind, request_id=None):
        if field not in FIELDS or kind not in ("FC06", "FC16"):
            raise ValueError("unsupported experiment")
        self.field, self.target, self.kind = field, target, kind
        self.request_id = request_id
        self.attempts = 0
        self.state = "idle"
        self._since = self._last = 0

    def begin(self, *, clear):
        if self.state != "idle":
            return False
        if clear is not True:
            self.state = "blocked"
            return False
        self.attempts = 1
        self.state = "await_receipt"
        return True

    def observe(self, event, at_ms):
        """Advance a virtual timeline. None is silence, any disconnect is terminal."""
        if self.state not in ("await_receipt", "await_sample"):
            return self.state
        if type(at_ms) is not int or at_ms < self._last or at_ms - self._since >= 5000:
            self.state = "unknown"
        elif event is not None:
            if self.state == "await_receipt" and isinstance(event, Receipt):
                self._receipt(event, at_ms)
            elif self.state == "await_sample" and isinstance(event, Sample):
                self._sample(event)
            else:
                self.state = "unknown"
        self._last = at_ms
        return self.state

    def _receipt(self, receipt, now):
        expected = self.target if self.kind == "FC06" else 1
        if (receipt.prefixed or not receipt.intact or receipt.kind != self.kind
                or receipt.request_id != self.request_id):
            self.state = "unknown"
        elif receipt.exception:
            self.state = "exception"
        elif receipt.field != self.field or receipt.echo != expected:
            self.state = "unknown"
        else:
            self.state = "await_sample"
            self._since = now

    def _sample(self, sample):
        if (not sample.usable or sample.field != self.field
                or sample.request_id != self.request_id):
            self.state = "unknown"
        elif sample.value != self.target:
            self.state = "mismatch"
        elif self.request_id is None:
            self.state = "value_seen"
        else:
            self.state = "correlated_in_model"
