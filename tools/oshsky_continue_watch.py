"""One fixed overnight continuation. Start each reader in its own visible console."""
from datetime import datetime
import hashlib
import os
from pathlib import Path
import sys


class Night:
    start = datetime(2026, 12, 29, 22)
    end = datetime(2026, 12, 30, 8)
    directory = "Oshsky-AfterRAM-29N"
    day = "Oshsky-Pair-Pump2-29N"
    tcp = "Oshsky-Pair-TCP-29N"
    shadow = "Oshsky-FC03-29N"


ROOT = Path(__file__).resolve().parent
MODULES = {
    "oshsky_resume_watch.py": "aa34da66ca07fd4214983019a251aabbf25147b57cfcd53961936bde70fddcc0",
    "oshsky_pair_tcp_watch.py": "82e28a816357e7584b176531b962d50ced096f3c3bdcbff214a81ca6c0810a29",
    "oshsky_night_log.py": "414cc6cafaa9ea2b68f0e603951412110984eb16bd43901c32781e150650d2dc",
    "oshsky_shadow_watch.py": "e601f27567b01152837899a98ed76aa3c513305000bd9ec89432163fec4d363f",
    "oshsky_gateway_lab/trace_check.py": "179392d5c9b5dcdf7670b042e540bbf77b9ff732e457d0505df80967e6282502",
    "oshsky_gateway_lab/zero_stream.py": "4d598411927aa2c8fd91b2ef421c354666fe8c31f7e99bdd7fb497c82d8e355d",
}


def main():
    if os.name != "nt" or sys.argv[1:] not in (["--main"], ["--fc03"]):
        raise SystemExit("Windows, только --main или --fc03")
    if not Night.start <= datetime.now() < Night.end:
        raise SystemExit("Только с 29.12.2026 22:00 до 30.12.2026 08:00 по часам ПК.")
    for name, expected in MODULES.items():
        if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != expected:
            raise SystemExit("Изменён состав комплекта. Запись не запущена.")
    sys.path.append(str(ROOT))
    source = Path(os.environ["PROGRAMDATA"])
    home = Path(os.environ["LOCALAPPDATA"])
    if sys.argv[1] == "--main":
        import oshsky_resume_watch as monitor
        import oshsky_night_log as log
        import oshsky_pair_tcp_watch as tcp
        monitor.observe(log, tcp, source, home, night=Night)
    else:
        import oshsky_shadow_watch as shadow
        journal = source / "InSAT/MasterOPC Universal Modbus Server/SERVERLOGS/Server.log"
        shadow.watch(journal, home, night=Night)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Запись остановлена.")
    except FileExistsError:
        sys.exit("Каталог записи уже существует. Повторный запуск исключён.")
    except OSError as exc:
        sys.exit(f"Запись недоступна · код {getattr(exc, 'winerror', None) or exc.errno}")
