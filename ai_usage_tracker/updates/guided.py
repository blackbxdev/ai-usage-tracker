"""One-time bootstrap exchange, run independently of the panel service."""

import ctypes
import os
import sys
from pathlib import Path

from .helper import ROOT, TAG, UNIT, UserService, ctl, installed_trust
from .keyless import POLICY
from .transaction import Transaction
from .transaction_store import Phase, Store, UnsafeLayout, locked
from .versions import parse


def eligible(store: Store, tag: str) -> bool:
    parse(tag)
    last = store.latest()
    return bool(last and last.phase == Phase.INSTALLED and not last.switch.restore
                and last.switch.new == store.current == tag and installed_trust(store.root) == POLICY
                and not os.path.lexists(store.root / 'bootstrap/ai_usage_tracker/updates/recovery.py'))


def exchange(store: Store, staged: Path) -> None:
    rename = getattr(ctypes.CDLL(None), 'renameat2', None)
    rename_exchange = 2
    if not rename or rename(store.fd, os.fsencode(staged.name), store.fd, b'bootstrap', rename_exchange):
        raise UnsafeLayout('Atomic bootstrap exchange unavailable')


def supervise(store: Store, staged: Path, service: UserService) -> None:
    """Keep the previous tree intact even if restart or reverse exchange fails."""
    try:
        os.fsync(store.fd)
        with locked(store.root / 'bootstrap'):
            Transaction(store.root, service)._start(TAG)
    except (OSError, ValueError, RuntimeError):
        service.stop()
        if store.current != TAG or ctl('show', '-p', 'ActiveState', '--value', UNIT) != 'inactive':
            raise UnsafeLayout('Cannot safely restore the previous bootstrap') from None
        exchange(store, staged)
        os.fsync(store.fd)
        raise


if __name__ == '__main__':
    from .manage import refresh_bootstrap

    if (len(sys.argv) != 3 or sys.argv[1] != TAG or not sys.argv[2].isdecimal() or int(sys.argv[2]) <= 0
            or Path.cwd() != ROOT / 'releases' / TAG or Path(__file__).resolve().parents[2] != Path.cwd()):
        raise SystemExit('Expected the confirmed managed Stable release')
    refresh_bootstrap(pid=sys.argv[2])
