import os
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from .. import config
from . import beta, keyless, verification
from .helper import ROOT, UserService, installed_trust, seal
from .release import private_file
from .transaction import Result, Service, Transaction, VerifiedStage
from .transaction_store import Switch, UnsafeLayout, opened


def supported(root: Path) -> bool:
    return (installed_trust(root) == keyless.POLICY
            and (root / 'bootstrap/ai_usage_tracker/updates/recovery.py').is_file())


def stage(root: Path, change: Switch, commit: str) -> VerifiedStage:
    if not supported(root) or config.load_config()['updates']['channel'] != 'beta':
        raise UnsafeLayout
    build = beta.latest()
    if (build.tag, build.commit) != (change.new, commit):
        raise UnsafeLayout
    with opened(root) as store:
        stable = store.retained() if '-beta.' in change.old else change.old
        if not UserService(root).clean(store.release(stable), stable):
            raise UnsafeLayout
        with NamedTemporaryFile(dir=root, delete_on_close=False) as tmp:
            tmp.write(stable.encode('ascii'))
            tmp.flush()
            os.fsync(tmp.fileno())
            Path(tmp.name).replace(root / 'known-stable')
            os.fsync(store.fd)
        directory = root / 'releases' / build.tag
        expected = bytes.fromhex(build.sha256)
        data = beta.artifact(build)
        if not os.path.lexists(directory):
            verification.publish_verified(build.tag, data, directory.parent)
            seal(directory, expected)
        elif private_file(root / (build.tag + '.sha256')) != expected:
            raise UnsafeLayout
        if private_file(store.release(build.tag) / 'ai_usage_tracker/build.sha') != commit.encode():
            raise UnsafeLayout
        return VerifiedStage(build.tag, directory)


def restore(root: Path, service: Service, target: str) -> Result:
    with opened(root) as store:
        change = Switch(store.current, target, restore=True)

    def prepare() -> VerifiedStage:
        if not supported(root):
            raise UnsafeLayout
        with opened(root) as store:
            path = store.release(target)
            if not service.clean(path, target):
                raise UnsafeLayout
        return VerifiedStage(target, path)

    return Transaction(root, service).install_bundle(change, prepare)


if __name__ == '__main__':
    if Path.cwd() != ROOT / 'bootstrap' or Path(__file__).resolve().parents[2] != Path.cwd():
        raise SystemExit('Run from the managed bootstrap')
    with opened(ROOT) as store:
        target = store.retained()
    if sys.argv[1:] != ['--restore', target]:
        raise SystemExit(f'To leave Beta and restart offline, confirm with --restore {target}')
    result = restore(ROOT, UserService(ROOT), target)
    print(result.message)
    raise SystemExit(int(result.outcome != 'installed'))
