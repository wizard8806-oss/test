"""One-shot operator start for an already prepared, isolated display test.

No serial driver, network access or standalone test. The bench runner supplies
the final passive interlock check and its existing guarded, bounded responder.
"""
import csv
from datetime import datetime, timezone
import re
import struct
import sys
from time import monotonic

WAIT_MS = 120_000
_CANCEL = 2  # IDCANCEL also handles Esc.
_START = 101


class Cancelled(RuntimeError):
    """Nothing was started. Do not retry automatically."""


def _dialog_template(protection=False):
    """Standard Unicode DLGTEMPLATE, with Cancel as the only default button."""
    def wide(value):
        return (value + "\0").encode("utf-16le")

    caption = "Ошский · Проверка связи ПЧ" if protection else "Ошский · Проверка дисплея"
    label = "Старт проверки" if protection else "Старт экрана"
    focus = ("Программатор на Port 0. На Port 3 только MOXA." if protection
             else "Откройте «Станцию». Смотрите четыре пары Гц и А.")
    # Static text, default Cancel and a separate non-default push button.
    items = [
        (0x82, 0, 0xffff, 12, 10, 264, 48,
         focus + "\r\n"
         "Только стенд в СТОП, без реального ПЧ и нагрузки.\r\n"
         "Через 2 минуты окно закроется без запуска."),
        (0x80, 0x10001, _CANCEL, 12, 61, 80, 20, "Отмена"),
        (0x80, 0, _START, 170, 61, 106, 20, label),
    ]
    # Centered, caption and system menu, modal frame, font, topmost.
    data = struct.pack("<IIHhhhhHH", 0x80C808C0, 8, len(items), 0, 0, 288, 92, 0, 0)
    data += wide(caption) + struct.pack("<H", 10) + wide("Segoe UI")
    for cls, flags, ident, x, y, w, h, title in items:
        data += bytes(-len(data) % 4)  # Each DLGITEMTEMPLATE begins on a DWORD.
        data += struct.pack("<IIhhhhHHH", 0x50000000 | flags, 0, x, y, w, h, ident, 0xffff, cls)
        data += wide(title) + b"\0\0"
    return data


def _windows_prompt(protection=False):
    """Modal Windows UI, including for installations without Tcl/Tk."""
    import ctypes as c
    from ctypes.wintypes import HWND, UINT, LPARAM, WPARAM

    u = c.WinDLL("user32")
    proc = c.WINFUNCTYPE(c.c_ssize_t, HWND, UINT, WPARAM, LPARAM)
    dialog = u.DialogBoxIndirectParamW
    dialog.argtypes = (c.c_void_p, c.c_void_p, HWND, proc, LPARAM)
    dialog.restype = c.c_ssize_t
    u.SetTimer.argtypes = (HWND, c.c_size_t, UINT, c.c_void_p)
    u.SetTimer.restype = c.c_size_t
    u.GetDlgItem.argtypes = (HWND, c.c_int)
    u.GetDlgItem.restype = HWND
    u.GetKeyState.restype = c.c_short
    u.EndDialog.argtypes = (HWND, c.c_ssize_t)
    clicked = deadline = None

    @proc
    def handle(hwnd, message, command, sender):
        nonlocal clicked, deadline
        try:
            if message == 0x110:  # WM_INITDIALOG
                deadline = monotonic() + WAIT_MS / 1000
                if u.SetTimer(hwnd, 1, WAIT_MS, None):
                    return 1
            elif message == 0x111:  # WM_COMMAND, BN_CLICKED has high word zero
                if (command == _START and sender and sender == u.GetDlgItem(hwnd, _START)
                        and u.GetKeyState(13) >= 0 and u.GetKeyState(32) >= 0):
                    now = monotonic()
                    if deadline is not None and now < deadline:
                        clicked = now
                        return u.EndDialog(hwnd, _START)
                if command not in (1, _CANCEL, _START):
                    return 0
            elif message not in (0x10, 0x113):  # WM_CLOSE, WM_TIMER
                return 0
        except Exception:
            # Never propagate a Python exception across the native callback.
            clicked = None
        return u.EndDialog(hwnd, _CANCEL)

    data = c.create_string_buffer(_dialog_template(protection))
    result = dialog(None, data, None, handle, 0)
    if result != _START or clicked is None:
        raise Cancelled("Окно недоступно, закрыто или время ожидания вышло.")
    return clicked


def _prompt():
    if sys.platform == "win32":
        return _windows_prompt()

    import tkinter as tk

    root = tk.Tk()
    clicked = None
    deadline = monotonic() + WAIT_MS / 1000

    def start():
        nonlocal clicked
        clicked = monotonic()
        root.quit()

    try:
        root.title("Ошский  ·  Проверка дисплея")
        root.resizable(False, False)
        root.configure(bg="#f1f6f9", padx=24, pady=20)
        root.attributes("-topmost", True)
        root.protocol("WM_DELETE_WINDOW", root.quit)
        root.bind("<Escape>", lambda _: root.quit())
        tk.Label(root, text="Стенд готов. Обмен ещё не начался", font=("Arial", 14, "bold"),
                 fg="#123548", bg="#f1f6f9").pack(anchor="w")
        tk.Label(root, text="Откройте «Станцию». Наблюдайте четыре пары Гц и А.\n"
                 "Только изолированный стенд в СТОП, без ПЧ и нагрузки.\n"
                 "Через 2 минуты окно закроется без запуска.",
                 font=("Arial", 11), justify="left", fg="#25485d", bg="#f1f6f9").pack(
                     anchor="w", pady=(12, 18))
        cancel = tk.Button(root, text="Отмена", command=root.quit, width=12, pady=6)
        cancel.pack(side="left")
        cancel.focus_set()
        tk.Button(root, text="Старт экрана", command=start, bg="#006b64", fg="white",
                  font=("Arial", 11, "bold"), width=18, pady=5, takefocus=False).pack(side="right")
        root.after(WAIT_MS, root.quit)
        root.mainloop()
    finally:
        root.destroy()
    if clicked is None or clicked >= deadline:
        raise Cancelled("Окно закрыто или время ожидания вышло.")
    return clicked


def start_when_ready(check_idle, run_once, *, protection=False):
    """Call in the foreground after preparation, before opening the adapter."""
    if protection and sys.platform != "win32":
        raise Cancelled("Для этой проверки требуется Windows.")
    clicked = _windows_prompt(True) if protection else _prompt()
    if check_idle() is not True:
        raise Cancelled("Свободное и безопасное состояние стенда не подтверждено.")
    if monotonic() - clicked >= 5:
        raise Cancelled("Повторная проверка заняла слишком долго. Запуск отменён.")
    return run_once()


class PanelLog:
    """Mirror the first sent row and exact stop condition into a separate file.

    Use two fresh, exclusive text files. Pass this object to the unchanged
    simulator as its CSV sink. Keep it inside the port's context manager so
    the outer handler cannot hide the reason before it is recorded.
    """
    def __init__(self, log, events):
        self.log = log
        self.events = events
        self.first = True
        self.stopped = False
        self.last_sent = None

    def _record(self, kind, detail=""):
        now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        csv.writer(self.events).writerow((now, kind, detail, self.last_sent or ""))
        self.events.flush()

    def write(self, line):
        # csv.writer calls write once per row. Keep the existing CSV intact.
        row = next(csv.reader([line]))
        if row[0] != "utc":
            if row[5] == "sent":
                self.last_sent = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
                if self.first:
                    self.first = False
                    self._record("first_reply")
            elif row[5] != "silent":
                self._record("stop", row[5])
                self.stopped = True
        return self.log.write(line)

    def flush(self):
        self.log.flush()

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        if not self.stopped:
            if error is None:
                self._record("finished")
            else:
                # Wrapper errors may include a path or device id. Never copy
                # arbitrary exception text. The simulator's CSV is authoritative.
                message = str(error)
                known = ("request CRC mismatch", "outside the r1m/r1q read table",
                         "request assembly timeout", "traffic before response",
                         "reply deadline exceeded", "Incomplete reply")
                detail = (message if message in known or re.fullmatch(r"request length [0-8]/8", message)
                          else kind.__name__)
                self._record("stop", detail)
