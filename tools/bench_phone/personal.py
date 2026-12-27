"""Build a personal, offline-capable HTML viewer. Keep the result private and outside Git."""
import argparse
from base64 import urlsafe_b64encode, urlsafe_b64decode
from pathlib import Path
import re

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from build import ROOT, build


def write_private(path, data):
    if path.resolve().is_relative_to(ROOT.parents[1]):
        raise ValueError("Select an output directory outside the project")
    with path.open('xb') as stream:
        path.chmod(0o600)
        stream.write(data)


def public(raw):
    return urlsafe_b64encode(raw).decode('ascii').rstrip('=')


def initialize(path):
    key = X25519PrivateKey.generate()
    write_private(path, key.private_bytes_raw())
    return public(key.public_key().public_bytes_raw())


def finish(path, response, output):
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}', response):
        raise ValueError('Expected the public X25519 response from the paired office')
    raw = urlsafe_b64decode(response + '=')
    if public(raw) != response:
        raise ValueError('Invalid public key')
    ephemeral = X25519PrivateKey.from_private_bytes(path.read_bytes())
    shared = ephemeral.exchange(X25519PublicKey.from_public_bytes(raw))
    root = HKDF(algorithm=SHA256(), length=32, salt=None, info=b'stand-phone/binding/v2').derive(shared)
    write_private(output, build(personal=root).encode())
    path.unlink()


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest='cmd', required=True)
    sub.add_parser('init').add_argument('ephemeral', type=Path)
    pack = sub.add_parser('finish')
    pack.add_argument('ephemeral', type=Path)
    pack.add_argument('public_response')
    pack.add_argument('output', type=Path)
    args = cli.parse_args()
    if args.cmd == 'init':
        print(initialize(args.ephemeral))
    else:
        finish(args.ephemeral, args.public_response, args.output)
