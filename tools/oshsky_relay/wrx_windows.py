"""Windows-only guard for the fresh, pinned WRX copy. No COM I/O or UI input."""
import ctypes as c
from ctypes import wintypes as w
import os
import subprocess
import time
import uuid
import winreg

from relay import Error, check


def api(dll, name, result, *args):
    fn = getattr(dll, name)
    fn.restype, fn.argtypes = result, args
    return fn


P, H, D, B, W, SIZE = c.c_void_p, w.HANDLE, w.DWORD, w.BOOL, w.LPCWSTR, c.c_size_t
kernel = c.WinDLL("kernel32", use_last_error=True)
user = c.WinDLL("user32", use_last_error=True)
cfg = c.WinDLL("cfgmgr32", use_last_error=True, winmode=0x800)  # system32
create_job = api(kernel, "CreateJobObjectW", H, P, W)
set_info = api(kernel, "SetInformationJobObject", B, H, D, P, D)
query = api(kernel, "QueryInformationJobObject", B, H, D, P, D, P)
terminate = api(kernel, "TerminateJobObject", B, H, w.UINT)
close = api(kernel, "CloseHandle", B, H)
init_attrs = api(kernel, "InitializeProcThreadAttributeList", B, P, D, D, P)
set_attr = api(kernel, "UpdateProcThreadAttribute", B, P, D, SIZE, P, SIZE, P, P)
delete_attrs = api(kernel, "DeleteProcThreadAttributeList", None, P)
create_process = api(kernel, "CreateProcessW", B, W, w.LPWSTR, P, P, B, D, P, W, P, P)
locate = api(cfg, "CM_Locate_DevNodeW", D, P, W, D)
dev_status = api(cfg, "CM_Get_DevNode_Status", D, P, P, D, D)
dev_property = api(cfg, "CM_Get_DevNode_PropertyW", D, D, P, P, P, P, D)
callback = c.WINFUNCTYPE(B, w.HWND, w.LPARAM)
enum_windows = api(user, "EnumWindows", B, callback, w.LPARAM)
enum_children = api(user, "EnumChildWindows", B, w.HWND, callback, w.LPARAM)
pid_of = api(user, "GetWindowThreadProcessId", D, w.HWND, P)
visible = api(user, "IsWindowVisible", B, w.HWND)
parent = api(user, "GetParent", w.HWND, w.HWND)
bounds = api(user, "GetWindowRect", B, w.HWND, P)
style = api(user, "GetWindowLongW", w.LONG, w.HWND, c.c_int)
class_name = api(user, "GetClassNameW", c.c_int, w.HWND, w.LPWSTR, c.c_int)
send = api(user, "SendMessageTimeoutW", w.LPARAM, w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT, P)


class BasicLimits(c.Structure):
    _fields_ = [("user", c.c_int64), ("job", c.c_int64), ("flags", D), ("minimum", SIZE),
                ("maximum", SIZE), ("active", D), ("affinity", SIZE), ("priority", D), ("sched", D)]


class Limits(c.Structure):
    _fields_ = [("base", BasicLimits), ("io", c.c_uint64 * 6), ("memory", SIZE * 4)]


class StartInfo(c.Structure):
    _fields_ = [("cb", D), ("strings", P * 3), ("values", D * 8), ("show", w.WORD),
                ("count", w.WORD), ("reserved", P), ("streams", H * 3), ("attrs", P)]


class Process(c.Structure):
    _fields_ = [("process", H), ("thread", H), ("pid", D), ("tid", D)]


class Members(c.Structure):
    _fields_ = [("total", D), ("count", D), ("pids", SIZE * 16)]


def usb_arrival(instance, port):
    """Match one present, working USB serial node and recheck its attachment epoch."""
    node, flags, issue = D(), D(), D()
    check(locate(c.byref(node), instance, 0) == 0
          and dev_status(c.byref(flags), c.byref(issue), node, 0) == 0
          and flags.value & 8 and not flags.value & 0x400 and issue.value == 0,
          "USB недоступен")
    key = "SYSTEM\\CurrentControlSet\\Enum\\" + instance
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as device:
        check(winreg.QueryValueEx(device, "Service")[0].lower() == "usbser", "Не тот драйвер")
        with winreg.OpenKey(device, "Device Parameters") as params:
            check(winreg.QueryValueEx(params, "PortName")[0] == port, "Сменился порт")
    # DEVPKEY_Device_LastArrivalDate (FILETIME), including a reconnect on the same port.
    prop = c.create_string_buffer(uuid.UUID("83da6326-97a6-4088-9453-a1923f573b29").bytes_le
                                  + (102).to_bytes(4, "little"))
    kind, size, arrival = D(), D(8), c.c_uint64()
    check(dev_property(node, prop, c.byref(kind), c.byref(arrival), c.byref(size), 0) == 0
          and kind.value == 16 and size.value == 8 and arrival.value, "Нет отметки подключения")
    return arrival.value


def windows(pids, top=None):
    found = []

    @callback
    def take(hwnd, _):
        pid = D()
        if pid_of(hwnd, c.byref(pid)) and pid.value in pids and visible(hwnd):
            found.append(hwnd)
        return True

    if top is None:
        enum_windows(take, 0)
    else:
        enum_children(top, take, 0)
    return found


def field_text(hwnd, capacity):
    # Only the IMEI label and its single read-only edit control. No clipboard or screenshots.
    length, used = SIZE(), SIZE()
    buf = c.create_unicode_buffer(capacity)
    check(send(hwnd, 14, 0, 0, 0x22, 80, c.byref(length)) and length.value < capacity,
          "Поле недоступно")
    check(send(hwnd, 13, capacity, c.addressof(buf), 0x22, 80, c.byref(used))
          and used.value == length.value == len(buf.value), "Поле изменилось")
    return buf.value


def imei_field(pids):
    labels, edits = [], []
    for top in windows(pids):
        for hwnd in windows(pids, top):
            name, rect = c.create_unicode_buffer(64), w.RECT()
            if not class_name(hwnd, name, len(name)) or not bounds(hwnd, c.byref(rect)):
                continue
            kind = name.value.lower()
            if kind == "edit":
                flags = style(hwnd, -16)
                if flags & 0x20:  # ES_PASSWORD: no access, no prompts, no input.
                    raise PermissionError()
                if flags & 0x800:  # ES_READONLY
                    edits.append((parent(hwnd), rect, hwnd))
            elif kind == "static":
                length = SIZE()
                if (send(hwnd, 14, 0, 0, 0x22, 80, c.byref(length)) and length.value == 5
                        and field_text(hwnd, 7) == "IMEI:"):
                    labels.append((parent(hwnd), rect))
    if not labels:
        return None
    check(len(labels) == 1, "Неоднозначная метка")
    container, label = labels[0]
    fields = [(rect.left, hwnd) for owner, rect, hwnd in edits if owner == container
              and rect.left >= label.right and rect.top < label.bottom and label.top < rect.bottom]
    if not fields:
        return None
    fields.sort()
    # No fallback to a distant value in the next grid column if the field is missing.
    check(fields[0][0] - label.right <= max(16, label.bottom - label.top)
          and (len(fields) == 1 or fields[0][0] < fields[1][0]), "Неоднозначное поле")
    hwnd = fields[0][1]
    return hwnd, field_text(hwnd, 32)


class Session:
    """A private, non-inheritable Windows Job, assigned at process creation."""

    def __init__(self, folder, instance, port):
        self.folder, self.instance, self.port = folder, instance, port
        self.arrival = usb_arrival(instance, port)
        self.job = None
        self.stopped = self.started = False

    def __enter__(self):
        limits = Limits()
        limits.base.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        self.job = create_job(None, None)
        if not self.job or not set_info(self.job, 9, c.byref(limits), c.sizeof(limits)):
            if self.job:
                close(self.job)
            raise OSError()
        return self

    def __exit__(self, *_):
        close(self.job)

    def same_usb(self):
        try:
            return self.arrival == usb_arrival(self.instance, self.port)
        except (OSError, ValueError, Error):
            return False

    def start(self):
        check(not self.started and not self.stopped, "Повтор исключён")
        self.started = True
        check(not any(k.upper() in {"JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS"}
                      for k in os.environ), "Нестандартные опции Java")
        exe = self.folder / "ConfigurationTool.exe"
        args = c.create_unicode_buffer(subprocess.list2cmdline(
            [str(exe), "-data", str(self.folder / "workspace")]))
        # The process cannot run outside this Job, even if the helper exits during startup.
        size = SIZE()
        init_attrs(None, 1, 0, c.byref(size))
        check(0 < size.value < 65536, "Нет поддержки Job List")
        attrs = c.create_string_buffer(size.value)
        check(init_attrs(attrs, 1, 0, c.byref(size)), "Не создан Job List")
        try:
            slot, info, proc = H(self.job), StartInfo(), Process()
            info.cb, info.attrs = c.sizeof(info), c.addressof(attrs)
            check(set_attr(attrs, 0, 0x2000D, c.byref(slot), c.sizeof(slot), None, None)
                  and self.same_usb() and not self.stopped, "Условия запуска изменились")
            check(create_process(str(exe), args, None, None, False, 0x80000, None,
                                 str(self.folder), c.byref(info), c.byref(proc)), "WRX не запущена")
            close(proc.thread)
            close(proc.process)
            if self.stopped:  # A deadline raced with process creation.
                self.stop()
        finally:
            delete_attrs(attrs)

    def members(self):
        members = Members()
        check(query(self.job, 3, c.byref(members), c.sizeof(members), None)
              and members.total == members.count <= len(members.pids), "Неизвестное состояние WRX")
        return set(members.pids[:members.count])

    def sample(self):
        pids = self.members()
        check(pids, "Окно закрыто")
        return imei_field(pids)

    def stop(self):
        self.stopped = True
        terminate(self.job, 0)  # Only this one disposable WRX and its descendants.

    def empty(self):
        end = time.monotonic() + 2
        while self.members():
            if time.monotonic() >= end:
                return False
            time.sleep(.05)
        return True
