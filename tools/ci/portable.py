import os
import platform
import sys
import tempfile
import unittest
from pathlib import Path


def main() -> None:
    machine = platform.machine().lower()
    arch = 'x64' if machine in ('amd64', 'x86_64') else machine
    print(f'{platform.system()} {arch}, Python {platform.python_version()}', flush=True)
    if sys.argv[1:] and sys.argv[1:] != [arch]:
        raise SystemExit(f'Expected {sys.argv[1:]}, got {arch}')

    with tempfile.TemporaryDirectory() as home:
        root = Path(home)
        keep = ('PATH', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATHEXT', 'LANG')
        inherited = {key: os.environ[key] for key in keep if key in os.environ}
        os.environ.clear()
        os.environ.update(inherited, HOME=home, USERPROFILE=home, TMPDIR=home,
                          TEMP=home, TMP=home, PYTHONNOUSERSITE='1', PYTHONDONTWRITEBYTECODE='1')
        tempfile.tempdir = home
        for key in ('APPDATA', 'LOCALAPPDATA', 'CLAUDE_CONFIG_DIR', 'XDG_CONFIG_HOME',
                    'XDG_STATE_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME', 'XDG_RUNTIME_DIR'):
            (root / key).mkdir(mode=0o700)
            os.environ[key] = str(root / key)

        suite = unittest.TestLoader().discover('tests', 'test_portable*.py', top_level_dir='.')
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        if not result.testsRun:
            raise SystemExit('No portable tests ran')
        if result.skipped or result.expectedFailures or not result.wasSuccessful():
            raise SystemExit('Portable tests must all pass without skips')


if __name__ == '__main__':
    main()
