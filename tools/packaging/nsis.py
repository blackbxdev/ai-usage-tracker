"""Build an unsigned per-user installer: python -IB tools/packaging/nsis.py TAG NEW_DIR."""

import argparse
import hashlib
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Final

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.packaging import base_library_evidence, freeze, freezer_input_evidence, windows_helper_inventory
from tools.packaging.inventory import capture
from tools.packaging.preflight import PreflightError, preflight

TARGET: Final = 'windows-x64'


def inventory(product: Path) -> str:
    lines: list[str] = []
    pending = [product]
    while pending:
        path = pending.pop()
        info = path.lstat()
        name = path.relative_to(product).as_posix()
        if (stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or name.casefold() in ('uninstall.exe', 'files.sha256') or not name.isprintable()):
            raise PreflightError(f'Unsafe payload path: {name}')
        if stat.S_ISDIR(info.st_mode):
            pending.extend(path.iterdir())
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise PreflightError(f'Expected regular file: {name}')
        with path.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        lines.append(f'{digest}\t{name}\n')
    if not lines:
        raise PreflightError('Empty desktop')
    return ''.join(sorted(lines))


def compile_setup(directory: Path, version: str) -> None:
    compiler = Path(os.environ['ProgramFiles(x86)']) / 'NSIS/makensis.exe'
    # Only the transaction helper is standalone. The desktop remains an unmodified onedir.
    subprocess.run([sys.executable, '-IB', '-m', 'PyInstaller', '--onefile', '--windowed', '--noupx',
                    '--distpath', '.', '--exclude-module', 'PySide6', str(freeze.TOOLS / 'nsis_apply.py')],
                   cwd=directory, check=True, timeout=300)
    shutil.copyfile(freeze.TOOLS / 'nsis.nsi', directory / 'setup.nsi')
    with windows_helper_inventory.observe(directory, 'v' + version):
        subprocess.run([compiler, '/NOCONFIG', '/V2', '/DVERSION=' + version, 'setup.nsi'],
                       cwd=directory, check=True, timeout=300)


def build(tag: str, output: Path) -> Path:
    artifact = output / preflight(freeze.ROOT, TARGET, tag)
    freeze.checked_target(TARGET, tag)
    for name in ('nsis.nsi', 'nsis_apply.py'):
        source = freeze.TOOLS / name
        if source.is_symlink() or not source.is_file() or not source.stat().st_size:
            raise PreflightError(f'Invalid installer input: {name}')
    output.mkdir(parents=True, exist_ok=False)
    product = freezer_input_evidence.build(TARGET, tag, output / 'freeze')
    if product != output.resolve() / 'freeze/dist' / freeze.NAME:
        raise PreflightError('Unexpected freeze directory')
    capture(product, TARGET, tag)
    base_library_evidence.record(product, TARGET, tag)
    freezer_input_evidence.record(product, TARGET, tag)
    work = output / 'compiler'
    work.mkdir()
    (work / 'files.sha256').write_text(inventory(product), encoding='utf-8', newline='\n')
    compile_setup(work, tag[1:])
    setup = work / 'setup.exe'
    with setup.open('rb') as stream:
        if setup.is_symlink() or stream.read(2) != b'MZ' or setup.stat().st_size < 65536:
            raise PreflightError('Invalid installer output')
    return setup.rename(artifact)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tag')
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    print(build(args.tag, args.output))
