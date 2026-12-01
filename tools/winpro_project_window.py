"""Identify an existing WinProLadder window by process, HWND and project caption."""
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
import re


@dataclass(frozen=True)
class ProjectWindow:
    pid: int
    hwnd: int
    title: str


def resolve_project_window(pid, project, hwnd=None):
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.IsWindow.argtypes = [wintypes.HWND]
    expected = Path(project).name.casefold()

    def identity(handle):
        owner = wintypes.DWORD()
        if not user32.IsWindow(handle):
            return None
        user32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        if owner.value != pid:
            return None
        kind = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(handle, kind, len(kind))
        if kind.value != "TWinProlad":
            return None
        title = ctypes.create_unicode_buffer(2048)
        user32.GetWindowTextW(handle, title, len(title))
        return ProjectWindow(pid, int(handle), title.value)

    def matches(window):
        if window is None:
            return False
        caption = re.match(r"WinProLadder \[(.*?)\]", window.title)
        return caption is not None and Path(caption.group(1)).name.casefold() == expected

    if hwnd is not None:
        known = identity(hwnd)
        if matches(known):
            return known
    observed = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    @callback_type
    def collect(handle, parameter):
        window = identity(handle)
        if window is not None:
            observed.append(window)
        return True

    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    if not user32.EnumWindows(collect, 0):
        raise ctypes.WinError(ctypes.get_last_error())
    candidates = [window for window in observed if matches(window)]
    if len(candidates) != 1:
        raise RuntimeError(
            f"Expected one WinProLadder project {expected!r} in PID {pid}; "
            f"found {len(candidates)}; observed {observed!r}"
        )
    return candidates[0]
