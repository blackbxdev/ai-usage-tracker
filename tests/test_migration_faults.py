import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from burnstrip.updates import manage, release
from burnstrip.updates.dependencies import CODEX, PANEL


class MigrationFaults(unittest.TestCase):
    def setUp(self) -> None:
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / 'config'),
                                    XDG_DATA_HOME=str(home / 'data')))
        subprocess.run(['bash', 'install.sh', '--stage', str(home)], check=True)
        self.unit = home / 'config/systemd/user/burnstrip.service'
        self.desktop = home / 'data/applications/burnstrip.desktop'
        self.login = self.unit.parent / 'graphical-session.target.wants/burnstrip.service'
        self.login.parent.mkdir()
        self.login.symlink_to(self.unit)
        folder = self.unit.with_suffix('.service.d')
        folder.mkdir()
        self.drops = (folder / CODEX, folder / PANEL)
        self.drops[0].write_text('[Service]\nEnvironment=PATH=%h/bin:/usr/bin\n')
        self.drops[1].write_text('[Service]\nEnvironment=GI_TYPELIB_PATH=%h/.local/lib/girepository-1.0\n')
        self.settings = home / 'config/burnstrip/config.json'
        self.settings.parent.mkdir()
        self.settings.write_text('{"general":{"launch_on_login":true}}')
        self.root = home / 'managed'
        self.enterContext(patch.object(manage, 'ROOT', self.root))
        self.enterContext(patch.object(manage, 'git', return_value=b'https://github.com/blackbxdev/burnstrip.git'))
        self.enterContext(patch('burnstrip.updates.dependencies.Dependencies.probe'))
        payload = release.archive({'burnstrip/version.py': Path('burnstrip/version.py').read_bytes()})
        self.enterContext(patch.object(manage, 'package', return_value=payload))

    def snapshot(self):
        return {p: (p.read_bytes(), p.stat().st_mode) for p in (self.unit, self.desktop, *self.drops, self.settings)}

    def check_restore(self, fault: str) -> None:
        before = self.snapshot()
        link = self.login.lstat().st_ino
        replace = Path.replace
        events = []

        def inject(source, target):
            if target == self.desktop and not events and fault == 'desktop':
                self.assertIn('Type=notify', self.unit.read_text())
                self.assertFalse(any(p.exists() for p in self.drops))
                events.append('desktop')
                raise OSError('injected')
            return replace(source, target)

        def manager(command, **options):
            self.assertEqual(command[:2], ['/usr/bin/systemctl', '--user'])
            args = tuple(command[2:])
            if args == ('daemon-reload',):
                if not events and fault in ('reload', 'timeout'):
                    self.assertIn('Type=notify', self.unit.read_text())
                    self.assertIn('managed/current/', self.desktop.read_text())
                    self.assertFalse(any(p.exists() for p in self.drops))
                    events.append(fault)
                    if fault == 'timeout':
                        raise subprocess.TimeoutExpired(command, options['timeout'])
                    raise subprocess.CalledProcessError(1, command)
                self.assertEqual(self.snapshot(), before)
                events.append('restored')
                return ''
            self.assertEqual(args[0], 'show')
            return {'FragmentPath': str(self.unit), 'DropInPaths': ' '.join(map(str, self.drops)),
                    'ActiveState': 'inactive'}[args[2]]

        with patch.object(Path, 'replace', inject), patch.object(subprocess, 'check_output', manager):
            with self.assertRaisesRegex(OSError, 'injected' if fault == 'desktop' else 'User manager unavailable'):
                manage.manage('migrate', 'ab' * 32)
        self.assertEqual(events, [fault, 'restored'])
        self.assertEqual(self.login.lstat().st_ino, link)
        self.assertEqual(self.login.readlink(), self.unit)
        self.assertEqual(self.snapshot(), before)
        for path in self.drops:
            self.assertEqual((self.root / path.name).read_bytes(), before[path][0])
        self.assertEqual(list(self.desktop.parent.iterdir()), [self.desktop])

    def test_daemon_reload_failure(self) -> None:
        self.check_restore('reload')

    def test_launcher_replace_failure(self) -> None:
        self.check_restore('desktop')

    def test_daemon_reload_timeout(self) -> None:
        self.check_restore('timeout')
