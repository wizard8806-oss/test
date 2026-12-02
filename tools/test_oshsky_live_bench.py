"""Offline tests of the explicitly actuating bench bytecode; no real serial I/O."""
from build_oshsky_live_bench import JOBS, networks, validate
from validate_drive_reset_r15 import Machine


class Bench(Machine):
    def __init__(self, fault=0, source=2, persistent=False):
        super().__init__()
        self.fault, self.source, self.persistent = fault, source, persistent
        self.fail_token = None
        self.bits["M", 1936] = True
        self.regs["R", 2200] = 12345
        self.trace = []

    def mbus(self, sr, wr, en, abort):
        job = self.jobs.setdefault(sr, dict(active=False, error=False, done=False))
        if abort and job["active"]:
            job.update(active=False, error=True, done=True)
            self.put(wr, 0x0a00)
        if en and not self.edges.get(sr, False):
            assert not job["active"]
            table = [self.get(sr+2*i) for i in range(10)]
            assert table[:3] == [0xa550, 0x0701, 1]
            assert table[5] == 12 and table[7] == 4 and table[9] == 0
            token = self.regs["R", 3501]
            operation, count, local, remote, value = JOBS[token]
            assert table[3:5] == [operation, count] and table[6] == local and table[8] == remote
            value = self.regs.get(("R", 3570), 0)
            if operation == 3:
                assert (remote == 3 and value in (1, 6, 7)) or (remote == 61441 and value in (0, 1, 2))
            self.trace.append((token, operation, remote-1, value))
            job.update(active=True, error=False, done=False, remaining=2, wr=wr,
                       operation=operation, local=local, count=count, remote=remote,
                       value=value, token=token)
        self.edges[sr] = en
        return job

    def advance(self):
        for job in self.jobs.values():
            if not job["active"]:
                continue
            job["remaining"] -= 1
            if job["remaining"] > 0:
                continue
            bad = job["token"] == self.fail_token
            job.update(active=False, error=bad, done=True)
            self.put(job["wr"], 0x0b00 if bad else 0)
            self.put(job["wr"]+2, 0x0106 if job["operation"] == 3 else 0x0103)
            if bad:
                continue
            if job["operation"] == 3:
                if job["remote"] == 61441:
                    self.source = job["value"]
                elif job["value"] == 1:
                    self.fault = 9
                elif job["value"] == 7 and not self.persistent:
                    self.fault = 0
            else:
                data = [self.source] if job["count"] == 1 else [3, self.fault, 0, 0, 0, 0, 0]
                for i, value in enumerate(data):
                    self.regs["R", job["local"]+i] = value


def tick(cpu, boot=False):
    cpu.advance()
    cpu.bits["M", 1924] = boot
    for _, body in networks():
        cpu.execute(body)
    assert not any(kind == "D" for kind, _ in cpu.regs)
    assert not any(kind == "Y" for kind, _ in cpu.bits)
    assert cpu.regs["R", 2200] == 12345


def request(cpu, token, accepted=True):
    cpu.regs["R", 3772] = token
    for _ in range(250):
        tick(cpu)
        if cpu.regs["R", 3500] == 0:
            if not accepted or cpu.regs["R", 3502] >= token:
                return
    raise AssertionError((token, cpu.regs))


def check():
    for _, body in networks():
        validate(body)
    cpu = Bench()
    cpu.regs["R", 3772] = 70
    tick(cpu, True)
    assert not cpu.trace
    request(cpu, 999, False)
    assert not cpu.trace
    request(cpu, 10)
    request(cpu, 20)
    request(cpu, 66)
    request(cpu, 70)
    assert [v[0] for v in cpu.trace][-4:] == [70, 80, 90, 100]
    assert cpu.regs["R", 3517] == 1 and cpu.regs["R", 3612] == 9
    before = list(cpu.trace)
    request(cpu, 70, False)
    assert cpu.trace == before
    request(cpu, 110)
    assert [v[0] for v in cpu.trace][-2:] == [110, 120]
    assert cpu.regs["R", 3612] == 0 and cpu.regs["R", 3517] == 1

    cpu = Bench(fault=9, source=0, persistent=True)
    tick(cpu, True)
    for token in (10, 20, 30, 40):
        request(cpu, token)
    assert cpu.regs["R", 3612] == 9
    request(cpu, 70, False)
    assert all(v[0] != 70 for v in cpu.trace)

    # The user-authorized single RUN may be tested with existing Err09,
    # after a fresh stopped read and an acknowledged communications source.
    cpu = Bench(fault=9, source=0, persistent=True)
    tick(cpu, True)
    for token in (10, 20, 60, 70, 110, 130):
        request(cpu, token)
    assert [v[0] for v in cpu.trace if v[0] == 70] == [70]
    assert cpu.source == 0 and cpu.regs["R", 3517] == 1
    assert cpu.regs["R", 3612] == 9
    cpu = Bench(fault=8)
    tick(cpu, True)
    for token in (10, 20):
        request(cpu, token)
    request(cpu, 70, False)
    assert all(v[0] != 70 for v in cpu.trace)

    cpu = Bench(source=0)
    tick(cpu, True)
    for token in (10, 20, 60):
        request(cpu, token)
    assert cpu.source == 2 and cpu.regs["R", 3561] == 0
    request(cpu, 70)
    request(cpu, 110)
    request(cpu, 130)
    assert cpu.source == 0 and cpu.regs["R", 3517] == 1

    # Either stale input independently denies RUN.
    for status_age, source_age in ((16, 0), (0, 61)):
        cpu = Bench()
        tick(cpu, True)
        for token in (10, 20):
            request(cpu, token)
        cpu.regs["R", 2840] = 100
        cpu.regs["R", 3518] = 100-status_age
        cpu.regs["R", 3563] = 100-source_age
        request(cpu, 70, False)
        assert all(v[0] != 70 for v in cpu.trace)

    # An uncertain RUN response still leads to one STOP, never a RUN retry.
    for failing in (70, 80):
        cpu = Bench()
        tick(cpu, True)
        for token in (10, 20):
            request(cpu, token)
        cpu.fail_token = failing
        request(cpu, 70)
        assert [v[0] for v in cpu.trace][-4:] == [70, 80, 90, 100]
        assert sum(v[0] == 70 for v in cpu.trace) == 1
        assert cpu.regs["R", 3517] == 1
    # A missing STOP acknowledgment cannot authorize RESET.
    cpu = Bench()
    tick(cpu, True)
    for token in (10, 20):
        request(cpu, token)
    cpu.fail_token = 90
    request(cpu, 70)
    request(cpu, 110, False)
    assert cpu.regs["R", 3517] == 0
    assert all(v[0] != 110 for v in cpu.trace)

    # A later failed source read must invalidate an older good source sample.
    cpu = Bench()
    tick(cpu, True)
    request(cpu, 10)
    request(cpu, 20)
    cpu.fail_token = 65
    request(cpu, 60)
    request(cpu, 70, False)
    assert all(v[0] != 70 for v in cpu.trace), "Stale source permitted RUN"


if __name__ == "__main__":
    check()
    print("PASS offline LIVE_BENCH: fixed writes, one RUN/STOP chain, real-read guards, reset, restoration, no Y/D")
