"""Offline acceptance model for Oshsky AUTO and MANUAL remote commands.

No hardware/OPC integration. Address allocation and native lowering are separate.
"""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Request:
    ticket: int
    owner: str
    action: str
    drive: int
    epoch: int
    expires: int


@dataclass
class Station:
    mode: str = "STOP"
    epoch: int = 1
    now: int = 0
    connected: bool = True
    fresh: bool = True
    protected: bool = False
    available: list = field(default_factory=lambda: [True] * 4)
    inhibits: list = field(default_factory=lambda: [False] * 4)
    manual: list = field(default_factory=lambda: [False] * 4)
    running: list = field(default_factory=lambda: [False] * 4)
    auto_enabled: bool = True
    waiting_start: int = 0
    last_ticket: int = 0
    pending: Request | None = None
    history: list = field(default_factory=list)

    def tick(self, now):
        if now < self.now:
            raise ValueError("Monotonic model clock required")
        self.now = now
        if self.pending and now >= self.pending.expires:
            self.history.append((now, self.pending, "expired"))
            self.pending = None

    def prepare(self, owner, action, drive=0):
        if (not owner or action not in ("START", "STOP")
                or type(drive) is not int or drive not in range(5)):
            return "invalid"
        if not self.connected or not self.fresh:
            return "stale"
        stop_priority = (self.pending is not None and action == "STOP"
                         and self.pending.action == "START"
                         and (drive == 0 or drive == self.pending.drive))
        if self.pending is not None and not stop_priority:
            return "busy"
        if self.last_ticket == 65535:
            return "exhausted"
        self.last_ticket += 1
        self.pending = Request(self.last_ticket, owner, action, drive, self.epoch, self.now + 30)
        return self.pending

    def confirm(self, owner, ticket):
        request = self.pending
        if request is None or request.ticket != ticket or request.owner != owner:
            return "wrong-owner-or-ticket"
        # A matched confirmation is consumed once, including a rejected request.
        self.pending = None
        result = self._execute(request)
        self.history.append((self.now, request, result))
        return result

    def _execute(self, request):
        if request.epoch != self.epoch:
            return "restart"
        if self.now >= request.expires:
            return "expired"
        if not self.connected or not self.fresh:
            return "stale"
        if request.drive == 0:
            if self.mode != "AUTO":
                return "mode"
            if request.action == "STOP":
                self.auto_enabled = False
                self.waiting_start = 0
                return "accepted"
            if self.protected:
                return "protection"
            self.auto_enabled = True
            # The native cascade chooses the pump and applies its full delays.
            return "accepted"
        if self.mode != "MANUAL":
            return "mode"
        index = request.drive - 1
        if request.action == "STOP":
            self.manual[index] = False
            return "accepted"
        if self.protected or self.inhibits[index] or not self.available[index]:
            return "protection"
        self.manual[index] = True
        return "accepted"

    def local_stop(self, drive=0):
        if type(drive) is not int or drive not in range(5):
            return "invalid"
        if drive == 0:
            self.auto_enabled = False
            self.waiting_start = 0
            self.manual[:] = [False] * 4
        else:
            self.manual[drive - 1] = False
        # A local STOP invalidates a pending remote START in the same scan.
        if (self.pending and self.pending.action == "START"
                and (drive == 0 or self.pending.drive in (0, drive))):
            self.pending = None

    def change_mode(self, mode):
        if mode != self.mode:
            self.mode = mode
            self.pending = None
            self.waiting_start = 0
            self.manual[:] = [False] * 4

    def disconnect(self):
        self.connected = False
        self.pending = None

    def reconnect(self):
        self.connected = True
        self.fresh = False

    def restart(self):
        self.epoch += 1
        self.pending = None
        self.fresh = False
        self.waiting_start = 0
        self.manual[:] = [False] * 4

    def reset_fault(self, drive):
        if type(drive) is not int or drive not in range(1, 5):
            return "invalid"
        index = drive - 1
        if self.running[index]:
            return "running"
        self.inhibits[index] = False
        if self.pending and self.pending.action == "START" and self.pending.drive in (0, drive):
            self.pending = None
        self.manual[index] = False
        return "reconciled"
