"""One-shot operator start for an already prepared, isolated display test.

No serial driver, network access or standalone test. The bench runner supplies
the final passive interlock check and its existing guarded, bounded responder.
"""
import csv
from datetime import datetime, timezone
import re
from time import monotonic


class Cancelled(RuntimeError):
    """Nothing was started. Do not retry automatically."""


def _prompt():
    import tkinter as tk

    root = tk.Tk()
    clicked = None
    deadline = monotonic() + 120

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
        root.after(120000, root.quit)
        root.mainloop()
    finally:
        root.destroy()
    if clicked is None or clicked >= deadline:
        raise Cancelled("Окно закрыто или время ожидания вышло.")
    return clicked


def start_when_ready(check_idle, run_once):
    """Call in the foreground after preparation, before opening the adapter."""
    clicked = _prompt()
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
            else:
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
