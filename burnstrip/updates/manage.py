import argparse
import hashlib
import os
import re
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .helper import ROOT, TAG, UNIT, ctl, seal
from .release import git, package
from .transaction_store import UnsafeLayout, locked
from .verification import _stage


def replace(path: Path, data: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    temp.replace(path)


def migrate(pin: bytes) -> None:
    base = Path.cwd()
    config = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    data = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share')
    unit = config / 'systemd/user' / UNIT
    desktop = data / 'applications/burnstrip.desktop'
    if (not os.getuid() or ROOT.resolve() != ROOT or not re.fullmatch(r'/[\w./-]+', str(ROOT))
            or any(not p.is_absolute() or p.resolve() != p or not p.is_file()
                   or p.stat().st_uid != os.getuid() for p in (unit, desktop))):
        raise UnsafeLayout('Expected standard desktop installation')
    if git('config', '--get', 'remote.origin.url').strip() not in (
            b'https://github.com/blackbxdev/burnstrip.git', b'https://github.com/blackbxdev/burnstrip',
            b'git@github.com:blackbxdev/burnstrip.git'):
        raise UnsafeLayout('Expected official checkout')
    template = (base / 'packaging/burnstrip.service.in').read_text()
    original = template.replace('@CHECKOUT@', str(base).replace('%', '%%'))
    launcher = (base / 'packaging/burnstrip.desktop').read_text()
    original_icon = re.sub('^Icon=.*$', f'Icon={base}/assets/burnstrip.png', launcher, flags=re.M)
    if (unit.read_text() != original or desktop.read_text() != original_icon
            or ctl('show', '-p', 'FragmentPath', '--value', UNIT) != str(unit)
            or ctl('show', '-p', 'DropInPaths', '--value', UNIT)
            or ctl('show', '-p', 'ActiveState', '--value', UNIT) != 'inactive'):
        raise UnsafeLayout('Quit the standard checkout launcher before migration')
    payload = package(TAG)
    ROOT.mkdir(mode=0o700, parents=True)
    with locked(ROOT) as store:
        release = ROOT / 'releases' / TAG
        release.parent.mkdir(0o700)
        release.mkdir(0o700)
        _stage(bytearray(payload), release)
        seal(release, hashlib.sha256(payload).digest())
        bootstrap = ROOT / 'bootstrap'
        bootstrap.mkdir(0o700)
        _stage(bytearray(payload), bootstrap)
        replace(ROOT / 'pin', pin)
        (ROOT / 'current').symlink_to('releases/' + TAG)
        managed = template.replace('@CHECKOUT@', str(bootstrap)).replace(
            'ExecStart=python3 -m burnstrip',
            'Type=notify\nTimeoutStartSec=25\nTimeoutStopSec=12\n'
            'ExecStart=/usr/bin/python3 -EsB -m burnstrip.updates.helper launch'
        ).replace('Restart=on-failure', 'Restart=no')
        replace(ROOT / 'original.service', original.encode())
        replace(ROOT / 'original.desktop', original_icon.encode())
        for _, _, _, fd in os.fwalk('.', topdown=False, dir_fd=store.fd):
            os.fchmod(fd, 0o700)
            os.fsync(fd)
        try:
            replace(unit, managed.encode())
            replace(desktop, original_icon.replace(f'Icon={base}/', f'Icon={ROOT}/current/').encode())
            ctl('daemon-reload')
        except OSError:
            replace(unit, original.encode())
            replace(desktop, original_icon.encode())
            ctl('daemon-reload')
            raise


def manage(action: str, trusted_hex: str) -> None:
    if not re.fullmatch('[0-9a-f]{64}', trusted_hex):
        raise ValueError('Expected independently authenticated lowercase public hex')
    pin = bytes.fromhex(trusted_hex)
    if pin in (bytes(32), b'\x01' + bytes(31)):
        raise ValueError('Invalid public pin')
    Ed25519PublicKey.from_public_bytes(pin)
    if action == 'migrate':
        migrate(pin)
    elif action == 'rotate':
        with locked(ROOT) as store:
            store.release(store.current)
            if ctl('show', '-p', 'ActiveState', '--value', UNIT) != 'inactive':
                raise UnsafeLayout('Quit before rotating')
            replace(ROOT / 'pin', pin)
            os.fsync(store.fd)
    else:
        raise ValueError('Unknown operation')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('action', choices=('migrate', 'rotate'))
    parser.add_argument('--trusted-public-hex', required=True)
    options = parser.parse_args()
    manage(options.action, options.trusted_public_hex)
