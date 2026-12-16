"""Bundle the six original Client frames for offline comparison outside the repo."""
import argparse
from base64 import b64encode
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
ASSETS = HERE.parents[1] / 'docs/reports/assets/oshsky-radio-reader-20261216'


def standalone():
    page = (HERE / 'index.html').read_text(encoding='utf-8')
    names = re.findall(r"file:'([a-z0-9-]+)'", page)
    marker = 'const images = {};'
    if len(set(names)) != 6 or page.count(marker) != 1:
        raise ValueError('Check the frame list and image placeholder')
    images = {}
    for name in names:
        data = (ASSETS / (name + '.png')).read_bytes()
        images[name] = 'data:image/png;base64,' + b64encode(data).decode('ascii')
    return page.replace(marker, 'const images = ' + json.dumps(images) + ';')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='New HTML file')
    args = parser.parse_args()
    if args.output.suffix.lower() != '.html':
        parser.error('Use a new HTML file')
    result = standalone()
    with args.output.open('x', encoding='utf-8', newline='\n') as out:
        out.write(result)
