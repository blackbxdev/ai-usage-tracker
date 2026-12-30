import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ai_usage_tracker.version import VERSION
from tools.packaging.freeze import NAME, TARGETS, PreflightError, build


def check_arch(exe: Path, target: str) -> None:
    if target == 'windows-x64':
        with exe.open('rb') as binary:
            header = binary.read(64)
            binary.seek(int.from_bytes(header[60:64], 'little'))
            if not header.startswith(b'MZ') or binary.read(6) != b'PE\0\0\x64\x86':
                raise PreflightError('Expected AMD64 PE executable')
    else:
        expected = {'macos-arm64': b'arm64', 'macos-x64': b'x86_64'}[target]
        if subprocess.check_output(['/usr/bin/lipo', '-archs', str(exe)], timeout=15).strip() != expected:
            raise PreflightError(f'Wrong Mach-O architecture for {target}')


def launch(exe: Path, home: Path) -> None:
    env = {key: os.environ[key] for key in ('SYSTEMROOT', 'WINDIR', 'LANG') if key in os.environ}
    env.update(dict.fromkeys(('HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TMPDIR', 'TEMP', 'TMP'), str(home)))
    env['PATH'] = os.defpath
    env['FREEZE_SMOKE_HOME'] = str(home)
    env['PYTHONTZPATH'] = ''
    try:
        subprocess.run([str(exe)], cwd=home, env=env, check=True, timeout=45, stdin=subprocess.DEVNULL)
        if (home / 'frozen.ok').read_bytes() != b'event-loop':
            raise PreflightError('Frozen launch did not complete')
    finally:
        try:
            with (home / 'frozen.log').open('rb') as log:
                evidence = log.read(8192).decode('utf-8', errors='replace')
        except OSError as exc:
            evidence = f'No child diagnostics ({type(exc).__name__})'
        for line in evidence.splitlines():
            print('probe:', line, file=sys.stderr)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('target', choices=tuple(TARGETS))
    target = parser.parse_args().target
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        product = build(target, 'v' + VERSION, root / 'output', smoke=True)
        exe = product / (NAME + '.exe') if target == 'windows-x64' else product / 'Contents/MacOS' / NAME
        check_arch(exe, target)
        home = root / 'home'
        home.mkdir()
        launch(exe, home)
        print(f'{target} v{VERSION}: architecture and frozen launch passed')
