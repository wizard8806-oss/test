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


CHECK = """<section id="probe">
<h2 id="result" aria-live="polite">Проверка на телефоне</h2>
<div id="step" class="caption">Откройте файл в браузере с поддержкой JavaScript.</div>
<button id="check" disabled>Проверить</button>
</section>"""


def build(check=False):
    html = (ASSETS / "INDEX.HTM").read_text(encoding="utf-8")
    scripts = ["GUARD.JS", "VIEW.JS", "DEMO.JS"]
    if check:
        scripts.append("CHECK.JS")
    script = "\n".join((ASSETS / name).read_text(encoding="utf-8") for name in scripts)
    digest = base64.b64encode(sha256(script.encode()).digest()).decode()
    replacements = {
        '<html lang="ru">': '<html lang="ru" data-demo="true">',
        "script-src 'self' file:": f"script-src 'sha256-{digest}'",
        "<small>TEST_ONLY · Просмотр</small>": CHOICES.replace("Демо", "Учебные данные") if check else CHOICES,
        "<span>Automatika_KG</span>": "<span>Automatika_KG · Учебные данные</span>",
        '<script src="GUARD.JS"></script><script src="VIEW.JS"></script>': f"<script>{script}</script>",
    }
    if check:
        replacements["</header>"] = "</header>\n" + CHECK
        replacements["</style>"] = """#check{width:100%;background:var(--ok);color:var(--bg);font-weight:600;margin-top:8px}
#check:disabled{background:var(--line);color:var(--ink);opacity:1}
#scenario[disabled]{display:none}
</style>"""
    for key, value in replacements.items():
        if html.count(key) != 1:
            raise ValueError(f"Unexpected template near {key}")
        html = html.replace(key, value)
    return html


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--check", action="store_true", help="Include the guided phone check")
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    with args.output.open("xb") as out:
        out.write(build(check=args.check).encode("utf-8"))
