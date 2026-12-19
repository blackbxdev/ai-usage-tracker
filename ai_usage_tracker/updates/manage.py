import argparse
import hashlib
import os
import re
import subprocess
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .dependencies import inspect_dropins
from . import keyless as sigstore
from .helper import ROOT, TAG, UNIT, ctl, installed_trust, seal
from .release import git, package
from .transaction_store import UnsafeLayout, locked
from .verification import _stage


def replace(path: Path, data: bytes, mode: int = 0o600) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete_on_close=False) as stream:
        temp = Path(stream.name)
        stream.write(data)
        stream.flush()
        os.fchmod(stream.fileno(), mode)
        os.fsync(stream.fileno())
        temp.replace(path)


def migrate(pin: bytes | None, *, paths_only: bool = False) -> None:
    base = Path.cwd()
    config = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    data = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share')
    unit = config / 'systemd/user' / UNIT
    desktop = data / 'applications/ai-usage-tracker.desktop'
    if (not os.getuid() or ROOT.resolve() != ROOT or not re.fullmatch(r'/[\w./-]+', str(ROOT), re.ASCII)
            or any(not p.is_absolute() or p.resolve() != p or not p.is_file()
                   or p.stat().st_uid != os.getuid() or p.stat().st_mode & 0o022 for p in (unit, desktop))):
        raise UnsafeLayout('Expected standard desktop installation')
    if git('config', '--get', 'remote.origin.url').strip() not in (
            b'https://github.com/blackbxdev/ai-usage-tracker.git', b'https://github.com/blackbxdev/ai-usage-tracker',
            b'git@github.com:blackbxdev/ai-usage-tracker.git'):
        raise UnsafeLayout('Expected official checkout')
    template = (base / 'packaging/ai-usage-tracker.service.in').read_text()
    working = re.search(r'^WorkingDirectory=(/[-\w./]+)$', unit.read_text(), re.M)
    if not working or Path(working[1]).resolve() != Path(working[1]) or not Path(working[1]).is_dir():
        raise UnsafeLayout('Expected a standard launcher with a physical checkout path')
    previous = working[1]
    original = template.replace('@CHECKOUT@', previous)
    launcher = (base / 'packaging/ai-usage-tracker.desktop').read_text()
    original_icon = re.sub('^Icon=.*$', f'Icon={previous}/assets/ai-usage-tracker.png', launcher, flags=re.M)

    def inspect():
        if (unit.read_bytes() != original.encode() or desktop.read_bytes() != original_icon.encode()
                or ctl('show', '-p', 'FragmentPath', '--value', UNIT) != str(unit)):
            raise UnsafeLayout('Expected the unmodified standard checkout launcher')
        if pin is not None and ctl('show', '-p', 'ActiveState', '--value', UNIT) != 'inactive':
            raise UnsafeLayout('Quit AI Usage Tracker before migration')
        return inspect_dropins(unit, ctl('show', '-p', 'DropInPaths', '--value', UNIT))

    if os.path.lexists(ROOT):
        raise UnsafeLayout('Managed directory exists; follow docs/UPDATES.md recovery first')
    deps, drops = inspect()
    if pin is None:
        if paths_only:
            deps.check_paths()
            return
        deps.probe()
        print(f'{TAG}: launcher and dependencies checked ({len(drops)} supported drop-ins). '
              'Release not verified: migrate requires a clean exact tag. Keep running until verified.')
        return
    payload = package(TAG)
    deps.probe()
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
        replace(ROOT / ('policy' if pin == sigstore.POLICY else 'pin'), pin)
        (ROOT / 'current').symlink_to('releases/' + TAG)
        managed = template.replace('@CHECKOUT@', str(bootstrap)).replace(
            'ExecStart=python3 -m ai_usage_tracker',
            'Type=notify\nTimeoutStartSec=25\nTimeoutStopSec=12\n'
            'ExecStart=/usr/bin/python3 -EsB -m ai_usage_tracker.updates.helper launch'
        ).replace('Restart=on-failure', 'Restart=no')
        replace(ROOT / 'original.service', original.encode())
        replace(ROOT / 'original.desktop', original_icon.encode())
        replace(ROOT / 'dependencies', deps.encode())
        for path, content in drops.items():
            replace(ROOT / path.name, content)
        for _, _, _, fd in os.fwalk('.', topdown=False, dir_fd=store.fd):
            os.fchmod(fd, 0o700)
            os.fsync(fd)
        deps.probe()
        if inspect() != (deps, drops):
            raise UnsafeLayout('Launcher changed; check backups before retrying')
        modes = {path: path.stat().st_mode & 0o777 for path in (unit, desktop, *drops)}
        changed = {}
        try:
            for path in drops:
                path.unlink()
                changed[path] = drops[path]
            replace(unit, managed.encode())
            changed[unit] = original.encode()
            replace(desktop, original_icon.replace(f'Icon={previous}/', f'Icon={ROOT}/current/').encode())
            changed[desktop] = original_icon.encode()
            ctl('daemon-reload')
            if ctl('show', '-p', 'DropInPaths', '--value', UNIT):
                raise UnsafeLayout('Unexpected systemd overrides after reload')
        except (OSError, ValueError):
            for path, content in changed.items():
                replace(path, content, modes[path])
            ctl('daemon-reload')
            raise


def manage(action: str, trusted_hex: str = '', *, keyless: bool = False) -> None:
    if keyless:
        if trusted_hex or action not in ('preflight', 'migrate'):
            raise UnsafeLayout('Keyless requires a fresh migration without a public pin')
        try:
            sigstore.dependencies()
        except sigstore.Unavailable as exc:
            if action == 'preflight':
                try:
                    migrate(None, paths_only=True)
                except UnsafeLayout as issue:
                    raise UnsafeLayout(f'{exc}\n{issue}') from None
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                    raise UnsafeLayout(f'{exc}\nCheck the launcher and user manager (docs/UPDATES.md)') from None
            raise UnsafeLayout(str(exc)) from exc
        return migrate(None if action == 'preflight' else sigstore.POLICY)
    if action == 'preflight':
        return migrate(None)
    if not re.fullmatch('[0-9a-f]{64}', trusted_hex):
        raise UnsafeLayout('Expected independently authenticated lowercase public hex')
    pin = bytes.fromhex(trusted_hex)
    if pin in (bytes(32), b'\x01' + bytes(31)):
        raise UnsafeLayout('Invalid public pin')
    Ed25519PublicKey.from_public_bytes(pin)
    if action == 'migrate':
        migrate(pin)
    elif action == 'rotate':
        with locked(ROOT) as store:
            if installed_trust(ROOT) == sigstore.POLICY:
                raise UnsafeLayout('Cannot rotate keyless trust')
            store.release(store.current)
            if ctl('show', '-p', 'ActiveState', '--value', UNIT) != 'inactive':
                raise UnsafeLayout('Quit before rotating')
            replace(ROOT / 'pin', pin)
            os.fsync(store.fd)
    else:
        raise ValueError('Unknown operation')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('action', choices=('preflight', 'migrate', 'rotate'))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--trusted-public-hex', default='')
    mode.add_argument('--keyless', action='store_true')
    options = parser.parse_args()
    try:
        manage(options.action, options.trusted_public_hex, keyless=options.keyless)
    except UnsafeLayout as exc:
        parser.error(str(exc) or 'Check the managed layout and recovery instructions')
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        parser.error('Check the clean official tag, user manager, dependency files and backups (docs/UPDATES.md)')
