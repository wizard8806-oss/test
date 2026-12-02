"""Activate a verified native window without attaching GUI input queues.

An enabled visible window may reject SetForegroundWindow while the desktop is
active. A single real click in its own verified inert activation area establishes
focus. Never click another process or a modal window covering the target.
"""
import ctypes as c
from ctypes import wintypes as w
import time


def focus_window(pid, hwnd):
    u = c.WinDLL("user32", use_last_error=True)
    u.IsWindow.argtypes = [w.HWND]
    u.IsWindowEnabled.argtypes = [w.HWND]
    u.GetForegroundWindow.restype = w.HWND
    u.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
    u.GetWindowRect.argtypes = [w.HWND, c.POINTER(w.RECT)]
    u.WindowFromPoint.argtypes = [w.POINT]
    u.WindowFromPoint.restype = w.HWND
    u.GetAncestor.argtypes = [w.HWND, w.UINT]
    u.GetAncestor.restype = w.HWND
    u.SetForegroundWindow.argtypes = [w.HWND]
    u.ShowWindow.argtypes = [w.HWND, c.c_int]
    u.IsIconic.argtypes = [w.HWND]
    u.SetWindowPos.argtypes = [w.HWND, w.HWND, c.c_int, c.c_int, c.c_int, c.c_int, w.UINT]

    actual = w.DWORD()
    if not u.IsWindow(hwnd):
        raise RuntimeError(f"Window {hwnd} is no longer valid")
    u.GetWindowThreadProcessId(hwnd, c.byref(actual))
    if actual.value != pid:
        raise RuntimeError(f"Window {hwnd} belongs to PID {actual.value}, expected {pid}")
    if u.GetForegroundWindow() == hwnd:
        return
    if not u.IsWindowEnabled(hwnd):
        raise RuntimeError(f"Window {hwnd} is disabled; inspect its modal dialog in PID {pid}")
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, 9)
    u.SetForegroundWindow(hwnd)
    time.sleep(.15)
    if u.GetForegroundWindow() == hwnd:
        return
    # Bring this exact window forward without relying on a foreground grant.
    u.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x13)
    rect = w.RECT()
    if not u.GetWindowRect(hwnd, c.byref(rect)):
        raise RuntimeError("Cannot read target window rectangle")
    width = rect.right-rect.left
    height = rect.bottom-rect.top
    if width < 120 or height < 50:
        raise RuntimeError("Target has no verified safe title area")
    kind = c.create_unicode_buffer(128)
    title = c.create_unicode_buffer(256)
    u.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, c.c_int]
    u.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, c.c_int]
    u.GetClassNameW(hwnd, kind, len(kind))
    u.GetWindowTextW(hwnd, title, len(title))
    if kind.value == "ZenGL":
        # These applications draw interactive controls in their title region.
        # Editor's project title opens Rename; Client's top strip changes pages.
        # Use only blank toolbar/header areas verified in the native apps.
        if title.value == "Simple-Editor 2" and width >= 1000:
            point = w.POINT(rect.left+910, rect.top+62)
        elif (title.value.startswith("Simple-Scada")
              and "client" in title.value.lower() and width >= 1000):
            # Client status bar opens Messages even in its blank middle.
            # The reviewed empty header area is left of the graph icon.
            point = w.POINT(rect.right-80, rect.top+20)
        else:
            raise RuntimeError("No reviewed inert activation area for this ZenGL window")
    else:
        point = w.POINT(rect.left+width//2, rect.top+15)
    hit = u.WindowFromPoint(point)
    promoted = False
    try:
        if not hit or u.GetAncestor(hit, 2) != hwnd:
            # Foreground locking can keep a normal background window below the
            # active window even after HWND_TOP. Promote only our exact verified
            # target for the activation click, then restore its original style.
            u.GetWindowLongW.argtypes = [w.HWND, c.c_int]
            u.GetWindowLongW.restype = c.c_long
            if not u.GetWindowLongW(hwnd, -20) & 8:
                if not u.SetWindowPos(hwnd, w.HWND(-1), 0, 0, 0, 0, 0x13):
                    raise c.WinError(c.get_last_error())
                promoted = True
                time.sleep(.12)
                hit = u.WindowFromPoint(point)
        if not hit or u.GetAncestor(hit, 2) != hwnd:
            raise RuntimeError("Target activation area is covered; no click was sent")
        owner = w.DWORD()
        u.GetWindowThreadProcessId(hit, c.byref(owner))
        if owner.value != pid:
            raise RuntimeError("Activation hit belongs to another process; no click was sent")
        u.SetCursorPos(point.x, point.y)
        u.mouse_event(2, 0, 0, 0, 0)
        time.sleep(.12)
        u.mouse_event(4, 0, 0, 0, 0)
        time.sleep(.3)
        if u.GetForegroundWindow() != hwnd:
            raise RuntimeError(f"Verified activation click did not activate PID {pid}/HWND {hwnd}")
    finally:
        if promoted and u.IsWindow(hwnd):
            if not u.SetWindowPos(hwnd, w.HWND(-2), 0, 0, 0, 0, 0x13):
                raise c.WinError(c.get_last_error())
