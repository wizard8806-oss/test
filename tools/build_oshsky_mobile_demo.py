"""Build a self-contained, synthetic phone viewer. No site files or network needed."""
import argparse
import base64
from hashlib import sha256
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[1] / "assets/scada/oshsky-phone-web21"
CHOICES = """<small>Демо</small>
<select id="scenario" aria-label="Демонстрационный сценарий">
<option value="OK">В норме</option>
<option value="plc">Нет ПЛК</option>
<option value="radio">Нет модема</option>
<option value="PRESS">Нет давления</option>
<option value="FAULT4">Ошибка ПЧ4</option>
<option value="LINK4">Нет ПЧ4</option>
<option value="pause">Пауза</option>
</select>"""


def build():
    html = (ASSETS / "INDEX.HTM").read_text(encoding="utf-8")
    script = "\n".join((ASSETS / name).read_text(encoding="utf-8")
                       for name in ("GUARD.JS", "VIEW.JS", "DEMO.JS"))
    digest = base64.b64encode(sha256(script.encode()).digest()).decode()
    replacements = {
        '<html lang="ru">': '<html lang="ru" data-demo="true">',
        "script-src 'self' file:": f"script-src 'sha256-{digest}'",
        "<small>TEST_ONLY · Просмотр</small>": CHOICES,
        "<span>Automatika_KG</span>": "<span>Automatika_KG · Учебные данные</span>",
        '<script src="GUARD.JS"></script><script src="VIEW.JS"></script>': f"<script>{script}</script>",
    }
    for key, value in replacements.items():
        if html.count(key) != 1:
            raise ValueError(f"Unexpected template near {key}")
        html = html.replace(key, value)
    return html


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    path = cli.parse_args().output
    with path.open("xb") as out:
        out.write(build().encode("utf-8"))
