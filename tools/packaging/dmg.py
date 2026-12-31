"""Build and verify a native read-only macOS disk image."""

import argparse
import ctypes
import hashlib
import os
import stat
import subprocess
import sys
import tempfile
import unicodedata
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Final

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ai_usage_tracker.version import VERSION
from tools.packaging import base_library_evidence, freeze, freezer_input_evidence, installed
from tools.packaging.inventory import capture
from tools.packaging.preflight import PreflightError, preflight

ARCH: Final = {'macos-arm64': 'arm64', 'macos-x64': 'x86_64'}
APP: Final = freeze.NAME + '.app'


def _manifest(app: Path) -> Mapping[Path, tuple[int, bytes | str]]:
    if app.is_symlink() or not app.is_dir():
        raise PreflightError(f'Expected a bundle directory: {app}')
    root = app.resolve(strict=True)
    entries: dict[Path, tuple[int, bytes | str]] = {}
    pending = [root]
    while pending:
        path = pending.pop()
        mode = path.lstat().st_mode
        content: bytes | str
        if stat.S_ISDIR(mode):
            pending.extend(path.iterdir())
            content = b''
        elif stat.S_ISREG(mode):
            with path.open('rb') as stream:
                content = hashlib.file_digest(stream, 'sha256').digest()
        elif stat.S_ISLNK(mode):
            content = os.readlink(path)
            if os.path.isabs(content) or not path.resolve(strict=True).is_relative_to(root):
                raise PreflightError(f'Unsafe bundle link: {path}')
        else:
            raise PreflightError(f'Unsupported bundle entry: {path}')
        entries[path.relative_to(root)] = mode, content
    return entries


def _architecture(app: Path, arch: str) -> None:
    contents = app / 'Contents'
    libs = contents / 'Frameworks'
    binaries = [contents / 'MacOS' / freeze.NAME, libs / 'PySide6/Qt/plugins/platforms/libqcocoa.dylib']
    for part in ('Core', 'Gui', 'Widgets'):
        binaries.extend(libs.rglob(f'Qt{part}.framework/Versions/*/Qt{part}'))
    for binary in binaries:
        actual = subprocess.check_output(['/usr/bin/lipo', '-archs', binary], timeout=30)
        if actual.split() != [arch.encode()]:
            raise PreflightError(f'Expected {arch} binary: {binary}')


def _hdiutil(*args: str | Path) -> None:
    subprocess.run(['/usr/bin/hdiutil', *args], check=True, stdin=subprocess.DEVNULL, timeout=180)


@contextmanager
def _mounted(image: Path) -> Iterator[Path]:
    mount = Path(tempfile.mkdtemp(prefix='dmg-mount-')).resolve()
    attached = False
    try:
        _hdiutil('attach', '-readonly', '-nobrowse', '-noautoopen', '-mountpoint', mount, image)
        attached = True
        if not mount.is_mount() or not os.statvfs(mount).f_flag & os.ST_RDONLY:
            raise PreflightError('Expected a read-only disk image mount')
        yield mount
    finally:
        if attached or mount.is_mount():
            try:
                _hdiutil('detach', mount)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                _hdiutil('detach', '-force', mount)
        with suppress(FileNotFoundError):
            mount.rmdir()


def _package(image: Path, app: Path, arch: str) -> None:
    original = _manifest(app)
    if not os.access(app / 'Contents/MacOS' / freeze.NAME, os.X_OK):
        raise PreflightError('Missing executable mode')
    for name in ('LICENSE', 'NOTICE'):
        if (app / 'Contents/Resources' / name).read_bytes() != (freeze.ROOT / name).read_bytes():
            raise PreflightError(f'Incorrect {name}')
    _architecture(app, arch)
    stage = image.parent / 'stage'
    stage.mkdir()
    app.rename(stage / APP)
    (stage / 'Applications').symlink_to('/Applications', target_is_directory=True)
    _hdiutil('create', '-srcfolder', stage, '-volname', freeze.NAME, '-fs', 'HFS+', '-format', 'UDZO', image)
    if not stat.S_ISREG(image.lstat().st_mode) or not image.stat().st_size:
        raise PreflightError('Expected non-empty disk image')
    _hdiutil('verify', image)
    copied = image.parent / APP
    with _mounted(image) as mount:
        link = mount / 'Applications'
        if not link.is_symlink() or os.readlink(link) != '/Applications':
            raise PreflightError('Invalid Applications shortcut')
        if _manifest(mount / APP) != original:
            raise PreflightError('Mounted bundle differs from freeze')
        subprocess.run(['/usr/bin/ditto', mount / APP, copied], check=True, timeout=120)
    if _manifest(copied) != original:
        raise PreflightError('Copied bundle differs from freeze')
    freeze.verify(copied, mac=True)
    _architecture(copied, arch)


def _publish(pending: Path, output: Path) -> None:
    if sys.platform == 'win32':
        pending.rename(output)
        return
    source, destination = os.fsencode(pending), os.fsencode(output)
    if b'\0' in source or b'\0' in destination:
        raise PreflightError('Invalid publication path')
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == 'darwin':
        rename_excl = 0x00000004
        rename = libc.renamex_np
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        result = rename(source, destination, rename_excl)
    elif sys.platform == 'linux':
        at_fdcwd, rename_noreplace = -100, 1
        rename = libc.renameat2
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        result = rename(at_fdcwd, source, at_fdcwd, destination, rename_noreplace)
    else:
        raise PreflightError('Exclusive directory rename unavailable')
    if result != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), output)


def build(target: str, tag: str, output: Path) -> Path:
    if target not in ARCH:
        raise PreflightError('Expected a macOS target')
    name = preflight(freeze.ROOT, target, tag)
    if freeze.native_target() != target:
        raise PreflightError(f'Expected native {target}')
    if os.path.lexists(output):
        raise FileExistsError(output)
    parent = output.parent.resolve(strict=True)
    if any(part.casefold() == 'applications' for part in parent.parts):
        raise PreflightError('Use a disposable output directory')
    destination = os.getenv('DESKTOP_INVENTORY')
    qt_inputs = os.getenv('DESKTOP_MACOS_QT_INPUTS') == '1'
    if qt_inputs:
        from tools.packaging.macos_qt_inputs import BUNDLE_REPORT, REPORT
        if not destination or (parent.samefile(Path(destination).parent)
                               and output.name.casefold() in (REPORT, BUNDLE_REPORT)):
            raise PreflightError('Expected separate Qt input evidence directory')
    if destination is not None:
        report = Path(destination)
        if (os.getenv(freezer_input_evidence.FLAG) == '1' and parent.samefile(report.parent)
                and unicodedata.normalize('NFD', output.name.casefold()) == freezer_input_evidence.REPORT):
            raise PreflightError('Freezer input evidence conflicts with DMG output directory')
        if (os.getenv(base_library_evidence.FLAG) == '1' and parent.samefile(report.parent)
                and unicodedata.normalize('NFD', output.name.casefold()) == base_library_evidence.REPORT):
            raise PreflightError('Base library evidence conflicts with DMG output directory')
        if (parent.samefile(report.parent) and unicodedata.normalize('NFD', report.name.casefold())
                == unicodedata.normalize('NFD', output.name.casefold())):
            raise PreflightError('Inventory report conflicts with DMG output directory')
    pending = Path(tempfile.mkdtemp(dir=parent, prefix='.dmg-'))
    directory = pending.lstat()
    staged = pending / name
    verified = None
    published = False
    try:
        with tempfile.TemporaryDirectory(dir=parent) as tmp:
            work = Path(tmp)
            if qt_inputs:
                app = freeze.build(target, tag, work / 'freeze', macos_qt_inputs=True,
                                   freezer_inputs=os.getenv(freezer_input_evidence.FLAG) == '1')
            else:
                app = freezer_input_evidence.build(target, tag, work / 'freeze')
            capture(app, target, tag)
            if qt_inputs:
                from tools.packaging import macos_qt_bundle
                macos_qt_bundle.verify(app, target, tag)
            base_library_evidence.record(app, target, tag)
            freezer_input_evidence.record(app, target, tag)
            image = work / name
            _package(image, app, ARCH[target])
            if destination is not None:
                installed.verify(work / APP, target, tag)
            verified = image.lstat()
            image.rename(staged)
        if not os.path.samestat(directory, pending.lstat()) or not os.path.samestat(verified, staged.lstat()):
            raise PreflightError('Staged disk image replaced during cleanup')
        _publish(pending, output)
        published = True
    finally:
        if not published:
            with suppress(OSError):
                if os.path.samestat(directory, pending.lstat()):
                    if verified is not None and staged.exists() and os.path.samestat(verified, staged.lstat()):
                        staged.unlink()
                    pending.rmdir()
    return output / name


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', choices=tuple(ARCH))
    parser.add_argument('output', type=Path, help='new directory under an existing temporary parent')
    parser.add_argument('--tag', default='v' + VERSION)
    args = parser.parse_args()
    if (os.getenv('GITHUB_ACTIONS') or os.getenv('CI')) and not os.getenv('DESKTOP_INVENTORY'):
        sys.exit('Missing desktop inventory')
    try:
        print(build(args.target, args.tag, args.output).name)
    except (PreflightError, OSError, subprocess.SubprocessError):
        sys.exit(f'Disk image build or validation failed for {args.target}')
