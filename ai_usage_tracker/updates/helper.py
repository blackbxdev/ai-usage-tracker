import hashlib
import os
import socket
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from time import monotonic

from ..version import VERSION
from . import download, keyless, verification
from .dependencies import configured
from .release import archive, private_file
from .transaction import Health, Result, Transaction, VerifiedStage
from .transaction_store import Busy, Phase, Switch, UnsafeLayout, locked, opened

ROOT = Path.home() / '.local/share/ai-usage-tracker-managed'
TAG = 'v' + VERSION
UNIT = 'ai-usage-tracker.service'


def digest(directory: Path) -> bytes:
    return hashlib.sha256(rebuild(directory)).digest()


def rebuild(directory: Path) -> bytes:
    files = {}
    for folder, dirs, names in directory.walk(on_error=fail):
        if not names and not dirs:
            raise UnsafeLayout
        for name in names:
            path = folder / name
            if path.is_symlink() or not path.is_file():
                raise UnsafeLayout
            files[str(path.relative_to(directory))] = path.read_bytes()
    if files.get('ai_usage_tracker/version.py') != f"VERSION = '{directory.name[1:]}'\n".encode():
        raise UnsafeLayout
    return archive(files)


def fail(error: OSError) -> None:
    raise error


def seal(directory: Path, expected: bytes | None = None) -> None:
    value = digest(directory)
    if expected is not None and value != expected:
        raise UnsafeLayout
    root = directory.parents[1]
    with (root / (directory.name + '.sha256')).open('xb') as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(value)
        stream.flush()
        os.fsync(stream.fileno())


def ctl(*args: str, timeout: float = 10) -> str:
    try:
        return subprocess.check_output(['/usr/bin/systemctl', '--user', *args],
                                       text=True, timeout=timeout, stderr=subprocess.DEVNULL).strip()
    except subprocess.SubprocessError as exc:
        raise OSError('User manager unavailable') from exc


@dataclass(frozen=True, slots=True)
class UserService:
    root: Path

    def clean(self, directory: Path, tag: str) -> bool:
        return digest(directory) == private_file(self.root / (tag + '.sha256'))

    def dependencies(self, directory: Path) -> bool:
        configured(self.root).probe()
        return ((directory / 'ai_usage_tracker/__main__.py').is_file()
                and not ctl('show', '-p', 'DropInPaths', '--value', UNIT)
                and ctl('show', '-p', 'WorkingDirectory', '--value', UNIT) == str(self.root / 'bootstrap')
                and ctl('show', '-p', 'Type', '--value', UNIT) == 'notify')

    def stop(self) -> None:
        ctl('stop', UNIT, timeout=20)

    def start(self, timeout: float) -> Health:
        deadline = monotonic() + timeout
        ctl('start', UNIT, timeout=timeout)
        status = ctl('show', '-p', 'StatusText', '-p', 'ActiveState', UNIT,
                     timeout=max(0, deadline - monotonic()))
        fields = dict(line.split('=', 1) for line in status.splitlines())
        return Health(fields.get('StatusText', ''), fields.get('ActiveState') == 'active')


def before_start(root: Path) -> Path:
    try:
        with locked(root) as store:
            last = store.latest()
            if last and last.phase in (Phase.RESTORING, Phase.FAILED):
                raise UnsafeLayout('Use manual recovery')
            target = store.current
            if last and last.phase == Phase.PENDING:
                if target not in (last.switch.old, last.switch.new):
                    raise UnsafeLayout
                target = last.switch.old
            if not UserService(root).clean(store.release(target), target):
                raise UnsafeLayout
            if last and last.phase == Phase.PENDING:
                if store.current != target:
                    store.select(last.switch.new, target)
                last.switch.sync_channel(rollback=True)
                store.disarm()
                store.record(last.switch, Phase.RESTORING)
            return root / 'releases' / target
    except Busy:
        # systemctl start waits for READY while the transaction holds the lock.
        with opened(root) as store:
            last = store.latest()
            if last and last.phase == Phase.INSTALLED and not last.switch.restore and last.switch.new == TAG:
                # Only a supervised bootstrap refresh holds both directory locks.
                try:
                    with locked(root / 'bootstrap'):
                        raise UnsafeLayout
                except Busy:
                    directory = store.release(TAG)
                    if (store.current == TAG and '-beta.' not in TAG and installed_trust(root) == keyless.POLICY
                            and UserService(root).clean(directory, TAG)):
                        return directory
                    raise UnsafeLayout from None
            if not last or last.phase not in (Phase.PENDING, Phase.RESTORING):
                raise UnsafeLayout
            expected = last.switch.new if last.phase == Phase.PENDING else last.switch.old
            directory = store.release(expected)
            if store.current != expected or not UserService(root).clean(directory, expected):
                raise UnsafeLayout
            return directory


def ready() -> bool:
    address = os.environ.pop('NOTIFY_SOCKET')
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
        sock.sendto(f'READY=1\nSTATUS={TAG}'.encode(), '\0' + address[1:] if address.startswith('@') else address)
    try:
        with locked(ROOT) as store:
            last = store.latest()
            if last and last.phase == Phase.RESTORING and last.switch.old == TAG == store.current:
                store.record(last.switch, Phase.ROLLED_BACK)
    except Busy:
        return False
    return False


def installed_trust(root: Path) -> bytes:
    if os.path.lexists(root / 'policy'):
        if os.path.lexists(root / 'pin') or private_file(root / 'policy') != keyless.POLICY:
            raise ValueError('Conflicting or invalid release policy')
        return keyless.POLICY
    pin = private_file(root / 'pin')
    if len(pin) != 32:
        raise ValueError('Invalid Ed25519 pin')
    return pin


def execute(root: Path, service: UserService, tag: str | None, *, commit: str = '') -> Result:
    if not tag:
        return Result('cancelled', 'No confirmed release.')

    def report(event: str) -> None:
        (root / 'progress').write_text(event)

    def prepare() -> VerifiedStage:
        if '-beta.' in tag:
            from .recovery import stage
            return stage(root, Switch(TAG, tag), commit)
        pin = installed_trust(root)
        report('downloading')
        bundle = download.bundle(tag, pin)
        with bundle.stream:
            report('verifying and staging')
            _, expected = verification._signed_artifact(tag, bundle, pin)
            stage = verification.verify_and_stage(tag, bundle, root / 'releases', pin=pin)
        seal(stage.directory, bytes.fromhex(expected))
        return VerifiedStage(tag, stage.directory)

    try:
        return Transaction(root, service, report).install_bundle(Switch(TAG, tag), prepare)
    except (verification.VerificationError, ImportError, ValueError):
        return Result('manual', 'Cannot verify this release or its prerequisites.')


@dataclass(frozen=True, slots=True)
class Independent:
    root: Path

    def trusted(self) -> bool:
        try:
            installed_trust(self.root)
            return True
        except (OSError, ValueError):
            return False

    def run(self, tag: str, progress: Callable[[str], None], *, commit: str = '', restore: bool = False,
            setup: bool = False) -> Result:
        if setup:
            if tag != TAG or restore or commit or '-beta.' in TAG:
                raise UnsafeLayout
        else:
            Switch(TAG, tag, restore)
        with locked(self.root) as store:
            if (store.current != TAG or not UserService(self.root).clean(store.release(TAG), TAG)
                    or ctl('show', '-p', 'MainPID', '--value', UNIT) != str(os.getpid())):
                raise UnsafeLayout
            (self.root / 'progress').unlink(missing_ok=True)
        cwd = self.root / 'bootstrap' if restore else Path.cwd()
        args = ['ai_usage_tracker.updates.recovery', '--restore', tag] if restore else [
            'ai_usage_tracker.updates.helper', tag, *([commit] if commit else [])]
        if setup:
            args = ['ai_usage_tracker.updates.guided', TAG, str(os.getpid())]
        command = ['/usr/bin/systemd-run', '--user', '--wait', '--collect', '--quiet',
                   '--property=RuntimeMaxSec=240', '--property=UMask=0077',
                   '--working-directory=' + str(cwd), '/usr/bin/python3', '-EsB', '-m', *args]
        previous = ''
        with subprocess.Popen(command) as runner:
            while runner.poll() is None:
                try:
                    runner.wait(timeout=0.25)
                except subprocess.TimeoutExpired:
                    try:
                        event = (self.root / 'progress').read_text()
                    except OSError:
                        continue
                    if event and event != previous:
                        progress(event)
                        previous = event
        if setup:
            return Result('manual', 'Setup failed. Check your connection, pinned Cosign and managed service, then retry.')
        return Result('manual', 'Update helper finished. Check transaction.log and docs/UPDATES.md.')


if __name__ == '__main__':
    action, *extra = sys.argv[1:]
    service = UserService(ROOT)
    if action == 'launch':
        if Path.cwd() != ROOT / 'bootstrap' or Path(__file__).resolve().parents[2] != Path.cwd():
            raise SystemExit('Expected the independent bootstrap')
        os.chdir(before_start(ROOT))
        os.execv('/usr/bin/python3', ['/usr/bin/python3', '-EsB', '-m', 'ai_usage_tracker'])
    if action == 'recover':
        result = Transaction(ROOT, service).recover()
    else:
        if Path.cwd() != ROOT / 'releases' / TAG or Path(__file__).resolve().parents[2] != Path.cwd():
            raise SystemExit('Not a managed release')
        result = execute(ROOT, service, action, commit=extra[0] if len(extra) == 1 else '')
    print(result.message)
    raise SystemExit(int(result.outcome not in ('installed', 'rolled_back', 'idle')))
