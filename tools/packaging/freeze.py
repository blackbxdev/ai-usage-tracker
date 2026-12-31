"""Freeze the native desktop into a new output directory (never an installer)."""

import argparse
import hashlib
import platform
import plistlib
import stat
import subprocess
import sys
import sysconfig
from importlib import metadata
from pathlib import Path
from typing import Final

ROOT: Final = Path(__file__).resolve().parents[2]
if __name__ == '__main__':
    sys.path.insert(0, str(ROOT))

from tools.packaging import notices
from tools.packaging.preflight import PIN, TARGETS, PreflightError, preflight

NAME: Final = 'AI Usage Tracker'
IDENTIFIER: Final = 'com.blackbxdev.ai-usage-tracker'
DATA: Final = ('LICENSE', 'NOTICE', 'assets/ai-usage-tracker.png', 'assets/providers/balance.png',
               'assets/providers/quota.png', 'assets/providers/claude.png')
TOOLS: Final = ROOT / 'tools/packaging'
# Windows inventory, run 53026581216 attempt 1. Review llvmpipe.txt on drift.
RENDERER_SIZE: Final = 20_639_544
RENDERER_SHA256: Final = 'd05c658cfb998ba62b0b09fe1609ba8d05fc068134c65371913d729b3e691944'


def native_target() -> str:
    machine = platform.machine().lower()
    if sys.maxsize == 2**63 - 1:
        if sys.platform == 'win32' and machine in ('amd64', 'x86_64') and sysconfig.get_platform() == 'win-amd64':
            return 'windows-x64'
        if sys.platform == 'darwin' and machine in ('arm64', 'x86_64'):
            if machine == 'x86_64':
                translated = subprocess.check_output(['/usr/sbin/sysctl', '-in', 'sysctl.proc_translated'])
                if translated.strip() not in (b'', b'0'):
                    raise PreflightError('Use native Python, not Rosetta')
            return 'macos-arm64' if machine == 'arm64' else 'macos-x64'
    raise PreflightError('Requires native Windows x64 or macOS arm64/x64 Python')


def checked_target(target: str, tag: str) -> None:
    preflight(ROOT, target, tag)
    if native_target() != target:
        raise PreflightError(f'Expected a native {target} interpreter')


def dependencies() -> None:
    build = (TOOLS / 'requirements-freeze.txt').read_text(encoding='utf-8')
    desktop = (ROOT / 'tools/ci/desktop.txt').read_text(encoding='utf-8')
    packages = set()
    for raw in (build + '\n' + desktop).splitlines():
        line = raw.partition('#')[0].strip()
        if not line or line == '-r ../ci/desktop.txt':
            continue
        pin = PIN.fullmatch(line)
        if not pin:
            raise PreflightError(f'Expected exact pin: {line}')
        if pin['platform'] in (None, sys.platform):
            package = pin['package']
            expected = line.partition('==')[2].partition(';')[0].strip()
            if metadata.version(package) != expected:
                raise PreflightError(f'Requires {line}')
            packages.add(package)
    required = {'PyInstaller', 'PySide6-Essentials', 'shiboken6', 'tzdata'}
    required.update(['pywin32'] if sys.platform == 'win32' else [
        'pyobjc-core', 'pyobjc-framework-Cocoa', 'pyobjc-framework-Security',
        'pyobjc-framework-UserNotifications'])
    if required - packages:
        raise PreflightError(f'Missing pins: {sorted(required - packages)}')


def verify_renderer(product: Path) -> None:
    """Bind the Windows notice to the reviewed frozen fallback DLL."""
    dll = product / '_internal/PySide6/opengl32sw.dll'
    try:
        if dll.parent.is_junction() or not stat.S_ISDIR(dll.parent.lstat().st_mode):
            raise PreflightError(f'Invalid renderer directory: {dll.parent}')
        info = dll.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size != RENDERER_SIZE:
            raise PreflightError(f'Invalid renderer: {dll}')
        with dll.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != RENDERER_SHA256:
                raise PreflightError(f'Changed renderer: {dll}')
    except OSError as exc:
        raise PreflightError(f'Cannot check renderer: {dll}') from exc


def verify(product: Path, mac: bool, *, smoke: bool = False) -> None:
    base = product / 'Contents' if mac else product
    libs = base / 'Frameworks' if mac else base / '_internal'
    data = base / 'Resources' if mac else libs

    def present(path: Path) -> bool:
        return path.is_file() and path.stat().st_size > 0 and path.resolve().is_relative_to(product.resolve())

    executable = base / 'MacOS' / NAME if mac else base / (NAME + '.exe')
    for path in (executable, data / 'tzdata/zoneinfo/UTC', *(data / name for name in DATA)):
        if not present(path):
            raise PreflightError(f'Missing output: {path}')
    if issue := notices.problem(product, mac, frozen=True):
        raise PreflightError(issue)
    if not mac and not smoke:
        verify_renderer(product)
    plugin = libs / ('PySide6/Qt/plugins/platforms/libqcocoa.dylib' if mac else
                     'PySide6/plugins/platforms/qwindows.dll')
    if not present(plugin):
        raise PreflightError(f'Missing Qt platform plugin: {plugin}')
    patterns = []
    for part in ('Core', 'Gui', 'Widgets'):
        patterns.append(f'Qt{part}.framework/Versions/*/Qt{part}' if mac else f'Qt6{part}.dll')
    for pattern in patterns:
        if not any(map(present, libs.rglob(pattern))):
            raise PreflightError(f'Missing Qt output: {pattern}')
    if mac:
        info = plistlib.loads((base / 'Info.plist').read_bytes())
        if (info.get('LSUIElement') is not True or info.get('CFBundleIdentifier') != IDENTIFIER
                or info.get('CFBundleExecutable') != NAME):
            raise PreflightError('Invalid menu bar bundle metadata')


def build(target: str, tag: str, output: Path, *, smoke: bool = False, freezer_inputs: bool = False,
          macos_qt_inputs: bool = False) -> Path:
    if macos_qt_inputs and (smoke or target not in ('macos-arm64', 'macos-x64')):
        raise PreflightError('Qt input evidence requires a normal macOS build')
    if smoke and freezer_inputs:
        raise PreflightError('Freezer inputs require a normal desktop build')
    checked_target(target, tag)
    dependencies()
    spec = TOOLS / 'desktop.spec'
    for path in (spec, TOOLS / 'launcher.py', ROOT / 'ai_usage_tracker/qtapp/host.py',
                 ROOT / 'ai_usage_tracker/qtapp/dialog.py'):
        if not path.is_file() or path.is_symlink() or not path.stat().st_size:
            raise PreflightError(f'Missing build input: {path}')
    output.mkdir(parents=True, exist_ok=False)
    dist = output.resolve() / 'dist'
    subprocess.run([sys.executable, '-IB', '-m', 'PyInstaller', '--distpath', str(dist),
                    '--workpath', str(output.resolve() / 'work'), str(spec), '--', target, tag,
                    *(['--smoke'] if smoke else []), *(['--freezer-inputs'] if freezer_inputs else []),
                    *(['--macos-qt-inputs'] if macos_qt_inputs else [])],
                   cwd=ROOT, check=True, stdin=subprocess.DEVNULL)
    mac = target.startswith('macos-')
    product = dist / (NAME + '.app' if mac else NAME)
    verify(product, mac, smoke=smoke)
    return product


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', choices=tuple(TARGETS))
    parser.add_argument('tag')
    parser.add_argument('output', type=Path, help='must not exist')
    parser.add_argument('--freezer-inputs', action='store_true', help='record PYZ and EXE inputs under work/desktop')
    args = parser.parse_args()
    try:
        print(build(args.target, args.tag, args.output, freezer_inputs=args.freezer_inputs))
    except (OSError, ValueError, metadata.PackageNotFoundError, subprocess.CalledProcessError,
            plistlib.InvalidFileException) as exc:
        parser.error(str(exc))
