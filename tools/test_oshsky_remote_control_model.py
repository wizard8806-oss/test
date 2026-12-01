"""Exercise operator/session, timing and mode boundaries without device writes."""
from oshsky_remote_control_model import Station, Request


def issue(station, action, drive=0, owner="operator-A"):
    request = station.prepare(owner, action, drive)
    assert isinstance(request, Request), request
    return station.confirm(owner, request.ticket)


def check():
    # Station-wide target 0 is valid for Start/Stop, never for a drive reset.
    # Reject malformed targets before indexing or changing any station state.
    for target in (-1, 5, 1.0, "1", None, True):
        for action in ("START", "STOP"):
            s = Station(mode="MANUAL", manual=[True] * 4)
            assert s.prepare("A", action, target) == "invalid"
            assert s.last_ticket == 0 and s.pending is None
            assert s.manual == [True] * 4
        s = Station(mode="MANUAL", manual=[True] * 4)
        pending = s.prepare("A", "START", 2)
        assert s.local_stop(target) == "invalid"
        assert s.manual == [True] * 4 and s.pending == pending
    for target in (0, -1, 5, 1.0, "1", None, True):
        s = Station(mode="MANUAL", manual=[True] * 4, inhibits=[True] * 4)
        pending = s.prepare("A", "START", 2)
        assert s.reset_fault(target) == "invalid"
        assert s.inhibits == [True] * 4 and s.manual == [True] * 4
        assert s.pending == pending
    s = Station(mode="AUTO", waiting_start=4)
    assert issue(s, "STOP") == "accepted"
    assert not s.auto_enabled and s.waiting_start == 0
    assert issue(s, "START") == "accepted"
    assert s.auto_enabled and not any(s.running) and s.waiting_start == 0
    for mode in ("STOP", "MANUAL"):
        s.change_mode(mode)
        assert issue(s, "START") == "mode"
    for index in range(4):
        s = Station(mode="MANUAL")
        assert issue(s, "START", index + 1) == "accepted"
        assert s.manual == [n == index for n in range(4)]
        assert issue(s, "STOP", index + 1) == "accepted"
        assert s.manual == [False] * 4
        for mode in ("AUTO", "STOP"):
            s.change_mode(mode)
            assert issue(s, "START", index + 1) == "mode"
        s.change_mode("MANUAL")
        s.inhibits[index] = True
        assert issue(s, "START", index + 1) == "protection"
        s.manual[index] = True
        assert issue(s, "STOP", index + 1) == "accepted"
    s = Station(mode="AUTO", protected=True)
    assert issue(s, "START") == "protection"
    assert issue(s, "STOP") == "accepted"
    s = Station(mode="MANUAL")
    a = s.prepare("A", "START", 1)
    assert s.prepare("B", "START", 2) == "busy"
    assert s.confirm("B", a.ticket) == "wrong-owner-or-ticket"
    assert s.pending == a
    assert s.confirm("A", a.ticket) == "accepted"
    assert s.confirm("A", a.ticket) == "wrong-owner-or-ticket"
    a = s.prepare("A", "START", 2)
    stop = s.prepare("B", "STOP", 2)
    assert isinstance(stop, Request) and stop.ticket > a.ticket
    assert s.confirm("A", a.ticket) == "wrong-owner-or-ticket"
    assert s.confirm("B", stop.ticket) == "accepted"
    assert not s.manual[1]
    a = s.prepare("A", "START", 2)
    s.now = a.expires
    assert s.confirm("A", a.ticket) == "expired"
    a = s.prepare("A", "START", 2)
    s.tick(a.expires)
    assert s.pending is None
    assert s.confirm("A", a.ticket) == "wrong-owner-or-ticket"
    a = s.prepare("A", "START", 2)
    s.disconnect()
    s.reconnect()
    assert s.confirm("A", a.ticket) == "wrong-owner-or-ticket"
    assert s.prepare("A", "START", 2) == "stale"
    s.fresh = True
    a = s.prepare("A", "START", 2)
    s.local_stop(2)
    assert s.confirm("A", a.ticket) == "wrong-owner-or-ticket"
    a = s.prepare("A", "START", 2)
    s.change_mode("STOP")
    assert s.confirm("A", a.ticket) == "wrong-owner-or-ticket"
    s.change_mode("MANUAL")
    a = s.prepare("A", "START", 2)
    s.local_stop()
    assert s.confirm("A", a.ticket) == "wrong-owner-or-ticket"
    s.running = [True, False, True, True]
    s.inhibits[1] = True
    assert s.reset_fault(1) == "running"
    a = s.prepare("A", "START", 2)
    assert s.reset_fault(2) == "reconciled"
    assert s.running == [True, False, True, True] and not s.manual[1]
    assert s.confirm("A", a.ticket) == "wrong-owner-or-ticket"
    a = s.prepare("A", "START", 2)
    last = s.last_ticket
    s.restart()
    assert s.last_ticket == last
    assert s.confirm("A", a.ticket) == "wrong-owner-or-ticket"
    s.fresh = True
    s.last_ticket = 65535
    assert s.prepare("A", "START", 2) == "exhausted"


if __name__ == "__main__":
    check()
    print("PASS offline AUTO/MANUAL, four targets, mode, guards, owner, expiry, replay, STOP, reconnect, reset, restart")
