"""Create private service settings offline. Only passwords' salted verifiers go to the host."""
import argparse
import base64
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sys
import tempfile


def b64(data):
    return base64.urlsafe_b64encode(data).decode('ascii').rstrip('=')


def valid_id(name):
    return bool(re.fullmatch("[a-z][a-z0-9_-]{0,31}", name))


def save(folder, config):
    with tempfile.NamedTemporaryFile('w', dir=folder, delete=False) as tmp:
        json.dump(config, tmp, separators=(',', ':'))
    os.replace(tmp.name, folder/'access.json')


def configure(folder, action, name, *, title=None, stations=None, password=None):
    if folder.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        raise ValueError("Choose a private directory outside the project")
    if not valid_id(name):
        raise ValueError('Invalid station or group')
    path = folder/'access.json'
    if action=='station' and not folder.exists():
        folder.mkdir(mode=0o700, parents=True)
    config=json.loads(path.read_text()) if path.exists() else dict(stations={}, groups={})
    if action=='station':
        if not title or not 1<=len(title.strip())<=72 or name in config['stations']:
            raise ValueError('Check station name')
        token=secrets.token_urlsafe(32)
        with os.fdopen(os.open(folder/(name+'.key'),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600), 'w', encoding='ascii') as out:
            out.write(token)
        config['stations'][name]={'title':title,'writer':b64(hashlib.sha256(token.encode()).digest())}
    elif action=='password':
        if name=='all' and stations==['*'] and config['stations']:
            stations='*'
        elif not stations or any(s not in config['stations'] for s in stations):
            raise ValueError('Check permitted station IDs')
        if len(password.strip())<12 or len(password.encode())>256:
            raise ValueError('Use at least 12 characters and no more than 256 bytes')
        salt=secrets.token_bytes(16)
        h=hashlib.scrypt(password.encode(),salt=salt,n=131072,r=8,p=1,maxmem=192*1024**2,dklen=32)
        config['groups'][name]=dict(salt=b64(salt),viewer=b64(h),stations='*' if stations=='*' else list(dict.fromkeys(stations)))
    else:
        raise ValueError('Invalid operation')
    save(folder,config)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    cmd=parser.add_subparsers(dest='action',required=True)
    station=cmd.add_parser('station')
    station.add_argument('name')
    station.add_argument('title')
    group=cmd.add_parser('password')
    group.add_argument('name')
    group.add_argument('stations',nargs='+')
    args=vars(parser.parse_args())
    if args['action']=='password':
        if not sys.stdin.isatty():
            parser.error("Для ввода пароля нужен личный терминал.")
        args['password']=getpass.getpass("Пароль просмотра (минимум 12 символов) — ")
        if args['password']!=getpass.getpass("Повторите пароль — "):
            parser.error("Пароли различаются.")
    try:
        configure(args.pop('directory'),**args)
    except (OSError,KeyError,ValueError):
        parser.error('Проверьте каталог, имя, разрешённые станции и длину пароля.')
    print('Готово. На сервере обновите access.json. Ключи отправителей оставьте в офисе.')
