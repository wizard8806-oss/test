"""Windows PDH timeline; output must be a new private CSV. Stop with sibling .stop."""
import csv
import ctypes as c
import datetime
import os
from pathlib import Path
import sys
import time

k = c.windll.kernel32
ps = c.windll.psapi
k.OpenProcess.restype = c.c_void_p
groups = {"vmware-vmx":"vm", "vmplayer":"vm", "chrome":"browser", "msedge":"browser",
          "firefox":"browser", "python":"python", "powershell":"shell", "pwsh":"shell"}


class Memory(c.Structure):
    _fields_ = [("size", c.c_uint), ("faults", c.c_uint)] + [
        (key, c.c_size_t) for key in "peak ws a b d e f g private".split()]


def processes():
    ids = (c.c_uint * 8192)()
    size = c.c_uint()
    if not ps.EnumProcesses(ids, c.sizeof(ids), c.byref(size)) or size.value >= c.sizeof(ids):
        raise OSError("Incomplete PID list")
    for pid in ids[:size.value // 4]:
        h = c.c_void_p(k.OpenProcess(0x1000, False, pid))
        if not h:
            continue
        try:
            name = c.create_unicode_buffer(1024)
            length = c.c_uint(len(name))
            if not k.QueryFullProcessImageNameW(h, 0, name, c.byref(length)):
                continue
            group = "observer" if pid == os.getpid() else groups.get(Path(name.value).stem.lower())
            if not group:
                continue
            mem = Memory()
            mem.size = c.sizeof(mem)
            times = [c.c_ulonglong() for _ in range(4)]
            if ps.GetProcessMemoryInfo(h, c.byref(mem), mem.size) and k.GetProcessTimes(h, *(c.byref(t) for t in times)):
                yield group, pid, times[0].value, mem.private, mem.ws, times[2].value + times[3].value
        finally:
            k.CloseHandle(h)


def monitor(path):
    api = c.windll.pdh
    query = c.c_void_p()
    if api.PdhOpenQueryW(None, 0, c.byref(query)):
        raise OSError("PDH")
    counters = {}

    class Value(c.Structure):
        _fields_ = [("status", c.c_ulong), ("number", c.c_double)]

    def add(key, counter):
        handle = c.c_void_p()
        if api.PdhAddEnglishCounterW(query, counter, 0, c.byref(handle)):
            raise OSError(key)
        counters[key] = handle

    for key, name in zip(["freeMB","commit","limit","pagesin","pageReads"],
                         ["Available MBytes","Committed Bytes","Commit Limit","Pages Input/sec","Page Reads/sec"]):
        add(key, "\\Memory\\" + name)
    add("cpu", r"\Processor(_Total)\% Processor Time")
    add("pagefile", r"\Paging File(_Total)\% Usage")
    for drive in "CE":
        for key, name in zip(["read_s","write_s","queue","bytes"],
                             ["Avg. Disk sec/Read","Avg. Disk sec/Write","Current Disk Queue Length","Disk Bytes/sec"]):
            add(drive + key, "\\LogicalDisk(" + drive + ":)\\" + name)
    with path.open("x", newline="") as f, path.with_suffix(".pid.csv").open("x",newline="") as g:
        w, p = csv.writer(f), csv.writer(g)
        w.writerow(["local","monotonic","dt",*counters])
        p.writerow(["local","group","pid","start100ns","private","workingSet","cpu100ns"])
        prev = None
        next_pid = 0
        while not path.with_suffix(".stop").exists():
            if api.PdhCollectQueryData(query):
                raise OSError("PDH sample")
            now = time.monotonic()
            stamp = datetime.datetime.now().astimezone().isoformat(timespec="milliseconds")
            row = [stamp,round(now,3),"" if prev is None else round(now-prev,3)]
            prev = now
            for handle in counters.values():
                v = Value()
                err = api.PdhGetFormattedCounterValue(handle,0x200,None,c.byref(v))
                row.append("" if err or v.status > 1 else round(v.number,6))
            w.writerow(row)
            if now >= next_pid:
                p.writerows([stamp,*record] for record in processes())
                f.flush()
                g.flush()
                next_pid = now + 15
            time.sleep(max(0,now + 1 - time.monotonic()))
    api.PdhCloseQuery(query)


if __name__ == "__main__":
    monitor(Path(sys.argv[1]))
