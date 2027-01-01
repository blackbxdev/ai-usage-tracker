"""Disposable hosted Windows PR probe. No caller-supplied archives."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Final

COMPILER: Final = r'C:\Program Files (x86)\NSIS\makensis.exe'
READER: Final = r'C:\Program Files\7-Zip\7z.exe'
MEMBER: Final = r'$PLUGINSDIR\nsis_apply.exe'
SETUP: Final = b'fixture:setup\x00\xff\r\n'
REMOVE: Final = b'fixture:uninstall\x00\xfe\r\n'
TIMEOUT: Final = 30
SCRIPT: Final = r'''
Name "Reader fixture"
OutFile "fixture.exe"
RequestExecutionLevel user
SilentInstall silent
SilentUnInstall silent
CRCCheck force
SetCompress off
Section
  InitPluginsDir
  SetOutPath "$PLUGINSDIR"
  File /oname=nsis_apply.exe setup.bin
  WriteUninstaller "$EXEDIR\remove.exe"
  IfErrors 0 +2
  SetErrorLevel 1
SectionEnd
Section "Uninstall"
  InitPluginsDir
  SetOutPath "$PLUGINSDIR"
  File /oname=nsis_apply.exe remove.bin
SectionEnd
'''


class Unsupported(RuntimeError):
    """Only fixed diagnostic messages may reach the job log."""


def _run(root: Path, args: list[str], limit: int = 65536) -> bytes:
    """Read through EOF or one excess byte; never buffer arbitrary diagnostics."""
    env = {key: os.environ[key] for key in ('SystemRoot', 'WINDIR') if key in os.environ}
    env.update(TEMP=str(root), TMP=str(root))
    with subprocess.Popen(args, cwd=root, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
        assert child.stdout and child.stderr
        with ThreadPoolExecutor(max_workers=2) as pool:
            output = pool.submit(child.stdout.read, limit + 1)
            errors = pool.submit(child.stderr.read, 1)
            try:
                status = child.wait(timeout=TIMEOUT)
            except subprocess.TimeoutExpired:
                child.kill()
                raise Unsupported('fixture tool timed out') from None
            data = output.result()
            if status or errors.result() or len(data) > limit:
                raise Unsupported('tool error, warning or excess output')
            return data


def _version(compiler: bytes, reader: bytes) -> str:
    if compiler.strip() != b'v3.11':
        raise Unsupported('requires NSIS 3.11')
    text = reader.replace(b'\r\n', b'\n').lstrip(b'\n')
    version = re.match(rb'7-Zip ([0-9]{2}\.[0-9]{2}) \(x64\) : ', text)
    if not version:
        raise Unsupported('unsupported 7-Zip x64 banner')
    _, _, tables = text.partition(b'\nFormats:\n')
    formats, end, _ = tables.partition(b'\nCodecs:\n')
    if not end or not re.search(rb'(?m)^[ ]*[0-9]+ +[.A-Za-z+]+ +Nsis +nsis +offset=4 ', formats):
        raise Unsupported('unsupported 7-Zip NSIS format table')
    return version[1].decode('ascii')


def _listing(data: bytes, setup: bool) -> None:
    """Accept only the small fixture inventory from 7z l -ba -slt."""
    entries: dict[str, str] = {}
    for block in data.decode('ascii').replace('\r\n', '\n').strip('\n').split('\n\n'):
        fields: dict[str, str] = {}
        for line in block.split('\n'):
            key, sep, value = line.partition(' = ')
            if not sep or key in fields or key not in {
                'Path', 'Size', 'Packed Size', 'Modified', 'Attributes', 'Method',
                'Solid', 'Offset', 'Block', 'CRC', 'Folder',
            }:
                raise Unsupported('unsupported NSIS listing format')
            fields[key] = value
        name = fields.get('Path', '')
        if not name or name in entries or fields.get('Folder', '-') != '-':
            raise Unsupported('ambiguous fixture member')
        entries[name] = fields.get('Size', '')
    if setup:
        for name in ('remove.exe', r'$EXEDIR\remove.exe'):
            if name in entries:
                del entries[name]
                break
        else:
            raise Unsupported('missing generated uninstaller entry')
    if entries != {MEMBER: str(len(SETUP if setup else REMOVE))}:
        raise Unsupported('unsupported direct helper path, count or size')


def _verify(root: Path, *, setup: bool) -> None:
    archive = 'fixture.exe' if setup else 'remove.exe'
    expected = SETUP if setup else REMOVE
    listing = _run(root, [READER, 'l', '-tNsis', '-ba', '-slt', archive])
    _listing(listing, setup)
    data = _run(root, [READER, 'x', '-tNsis', '-so', '-spd', archive, MEMBER], len(expected))
    if len(data) != len(expected) or sha256(data).digest() != sha256(expected).digest():
        raise Unsupported('fixture helper bytes differ')


def main() -> None:
    if sys.argv[1:] != ['--disposable']:
        raise Unsupported('guard failed: disposable opt-in')
    if sys.platform != 'win32':
        raise Unsupported('guard failed: platform')
    required = {'GITHUB_ACTIONS': 'true', 'GITHUB_EVENT_NAME': 'pull_request',
                'RUNNER_OS': 'Windows', 'RUNNER_ARCH': 'X64', 'PILOT_HOST': 'github-hosted'}
    for key, expected in required.items():
        if os.getenv(key) != expected:
            raise Unsupported(f'guard failed: {key}')
    parent = Path(os.getenv('RUNNER_TEMP', ''))
    if not parent.is_absolute() or not parent.is_dir():
        raise Unsupported('guard failed: RUNNER_TEMP')
    with tempfile.TemporaryDirectory(dir=parent) as directory:
        root = Path(directory)
        version = _version(_run(root, [COMPILER, '/VERSION']), _run(root, [READER, 'i']))
        (root / 'setup.bin').write_bytes(SETUP)
        (root / 'remove.bin').write_bytes(REMOVE)
        (root / 'fixture.nsi').write_text(SCRIPT, encoding='ascii')
        _run(root, [COMPILER, '/NOCONFIG', '/WX', '/V1', 'fixture.nsi'])
        _verify(root, setup=True)
        _run(root, [str(root / 'fixture.exe'), '/S'], 0)
        _verify(root, setup=False)
    print(f'NSIS reader fixtures verified: NSIS=3.11 7-Zip={version} setup=1 uninstaller=1')


if __name__ == '__main__':
    try:
        main()
    except Unsupported as error:
        sys.exit(f'NSIS fixture pilot: {error}')
    except (OSError, UnicodeError):
        sys.exit('NSIS fixture pilot: unavailable tool, fixture I/O or unsupported encoding')
