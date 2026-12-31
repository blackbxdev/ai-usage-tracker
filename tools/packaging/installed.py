"""Compare a delivered desktop tree with its normal build's external inventory."""

import argparse
import hashlib
import os
import stat
import subprocess
import sys
from pathlib import Path

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.packaging import freeze, inventory, notices
from tools.packaging.preflight import PreflightError


def verify(root: Path, target: str, tag: str, *, keep: bool = False) -> None:
    """Reconstruct the report without reading any original payload or notice files."""
    mac = target.startswith('macos-')
    try:
        report = Path(os.environ['DESKTOP_INVENTORY'])
        if not stat.S_ISREG(report.lstat().st_mode):
            raise PreflightError('Missing regular inventory')
        entries = inventory.scan(root, mac=mac)
        payload = {entry['path']: entry for entry in entries}
        if not mac:
            if not payload.pop('Uninstall.exe').get('size'):
                raise PreflightError('Empty generated uninstaller')
            if keep and payload.pop('_internal/keep.txt').get('sha256') != hashlib.sha256(b'unrelated').hexdigest():
                raise PreflightError('Unexpected fixture contents')
            # NSIS installs its sorted ownership manifest alongside the frozen files.
            manifest = payload.pop('files.sha256')
            rows = sorted(f"{entry.get('sha256')}\t{name}\n" for name, entry in payload.items())
            if manifest.get('sha256') != hashlib.sha256(''.join(rows).encode()).hexdigest():
                raise PreflightError('Incorrect installed ownership manifest')
        data = 'Contents/Resources' if mac else '_internal'
        required = [f'{data}/LICENSE', f'{data}/NOTICE',
                    'Contents/MacOS/' + freeze.NAME if mac else freeze.NAME + '.exe']
        if not all(payload[name].get('size') for name in required) or notices.problem(root, mac, frozen=True):
            raise PreflightError('Incomplete delivered desktop')
        expected = inventory.render(list(payload.values()), target, tag)
        with report.open('rb') as stream:
            if stream.read(len(expected) + 1) != expected:
                raise PreflightError('Delivered inventory mismatch')
    except (KeyError, OSError, ImportError, subprocess.SubprocessError):
        raise PreflightError('Cannot verify delivered desktop') from None
    links = sum('target' in entry for entry in entries)
    print(f'Validated {target}: files={len(payload) - links} links={links} extras={len(entries) - len(payload)}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('tag')
    parser.add_argument('--keep', action='store_true')
    args = parser.parse_args()
    try:
        verify(args.root, 'windows-x64', args.tag, keep=args.keep)
    except PreflightError:
        sys.exit('Windows desktop validation failed')
