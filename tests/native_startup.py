"""Run separately under isolated Xvfb + dbus-run-session with staged Ubuntu packages."""
import os
import select
import shutil
import socket
import subprocess
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

from ai_usage_tracker import config
from ai_usage_tracker.updates import manage, release
from ai_usage_tracker.updates.dependencies import CODEX, PANEL, TYPE, configured


class NativeStartup(unittest.TestCase):
    def setUp(self) -> None:
        home = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='private-marker-')))
        self.enterContext(patch.dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / 'config'),
                                     XDG_DATA_HOME=str(home / 'data'), XDG_STATE_HOME=str(home / 'state'),
                                     XDG_CACHE_HOME=str(home / 'cache')))
        self.assertTrue(os.environ['DBUS_SESSION_BUS_ADDRESS'])
        self.assertEqual(os.environ['AI_USAGE_TRACKER_TEST_XVFB'], '1')
        self.root = home / '.local/share/ai-usage-tracker-managed'
        self.enterContext(patch.object(manage, 'ROOT', self.root))
        self.types = home / '.local/share/girepository-1.0'
        self.types.mkdir(parents=True)
        self.typelib = self.types / TYPE
        shutil.copyfile(os.environ['AI_USAGE_TRACKER_TEST_AYATANA'], self.typelib)
        self.cli = home / '.local/ai-usage-tracker-codex/bin/codex'
        self.cli.parent.mkdir(parents=True)
        self.cli.touch(mode=0o700)
        self.checkout = home / 'checkout'
        for name in ('ai_usage_tracker', 'assets', 'packaging'):
            shutil.copytree(name, self.checkout / name, ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copy('install.sh', self.checkout)
        shutil.copy('ai-usage-tracker', self.checkout)
        # -EsB ignores PYTHONPATH. Include staged Python packages in the sealed fixture.
        packages = Path(os.environ['PYTHONPATH'])
        for name in ('PIL', 'gi', 'cryptography', '_cffi_backend*.so'):
            for path in packages.glob(name):
                if path.is_dir():
                    shutil.copytree(path, self.checkout / path.name, ignore=shutil.ignore_patterns('__pycache__'))
                else:
                    shutil.copy(path, self.checkout)
        self.enterContext(chdir(self.checkout))
        subprocess.run(['bash', 'install.sh', '--stage', str(home)], check=True)
        self.unit = home / 'config/systemd/user/ai-usage-tracker.service'
        self.desktop = home / 'data/applications/ai-usage-tracker.desktop'
        self.login = self.unit.parent / 'graphical-session.target.wants/ai-usage-tracker.service'
        self.login.parent.mkdir()
        self.login.symlink_to(self.unit)
        folder = self.unit.with_suffix('.service.d')
        folder.mkdir()
        self.drops = (folder / CODEX, folder / PANEL)
        self.drops[0].write_text('[Service]\nEnvironment=PATH=%h/.local/ai-usage-tracker-codex/bin:/usr/bin:/bin\n')
        self.drops[1].write_text('[Service]\nEnvironment=GI_TYPELIB_PATH=%h/.local/share/girepository-1.0\n')
        settings = home / 'config/ai-usage-tracker/config.json'
        prefs = config.default_config()
        prefs['general']['launch_on_login'] = True
        prefs['updates']['automatic'] = False
        config.save_config(prefs)
        history = home / 'state/ai-usage-tracker/analytics.json'
        history.parent.mkdir(parents=True)
        history.write_text('{"synthetic":true}')
        self.saved = {p: p.read_bytes() for p in (settings, history, self.unit, self.desktop, *self.drops)}
        self.link = self.login.lstat().st_ino
        self.env = dict(os.environ)
        self.env.pop('PYTHONPATH')
        subprocess.run(['/usr/bin/python3', '-EsB', '-c',
                        'import gi; assert not gi.Repository.get_default().enumerate_versions("AyatanaAppIndicator3")'],
                       env=self.env, check=True)

    def migrate(self) -> None:
        payload = release.archive({str(p): p.read_bytes() for p in Path('.').rglob('*') if p.is_file()})
        origin = b'https://github.com/blackbxdev/ai-usage-tracker.git'
        run = subprocess.run

        def staged_probe(command, *, env, **options):
            self.assertEqual(command[-1], 'ai_usage_tracker.updates.probe')
            self.assertEqual(env, {'HOME': str(Path.home()), 'PATH': '/usr/bin:/bin'})
            # Emulate the distribution search paths, never the local override.
            return run(command, env=env | {k: self.env[k] for k in ('GI_TYPELIB_PATH', 'LD_LIBRARY_PATH')},
                       **options)

        drops = ' '.join(map(str, self.drops))
        replies = [str(self.unit), drops, *([str(self.unit), 'inactive', drops] * 2), '', '']
        with patch.object(manage, 'git', return_value=origin), patch.object(manage, 'package', return_value=payload), \
                patch.object(manage.sigstore, 'dependencies'), patch.object(manage, 'ctl', side_effect=replies), \
                patch.object(subprocess, 'run', staged_probe):
            manage.manage('preflight', keyless=True)
            manage.manage('migrate', keyless=True)
        self.assertEqual((self.root / 'policy').read_bytes(), manage.sigstore.POLICY)
        self.assertFalse((self.root / 'pin').exists())
        self.assertEqual(configured(self.root).panel(), (self.types, ()))
        self.assertEqual(configured(self.root).codex(), str(self.cli))
        for path in self.drops:
            self.assertFalse(path.exists())
            self.assertEqual((self.root / path.name).read_bytes(), self.saved[path])

    def launch(self, failure: str = '') -> None:
        command = ['/usr/bin/python3', '-EsB', '-m', 'ai_usage_tracker.updates.helper', 'launch']
        self.assertIn('ExecStart=' + ' '.join(command), self.unit.read_text())
        address = f'ai-usage-tracker-test-{os.getpid()}'
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as channel:
            channel.bind('\0' + address)
            with subprocess.Popen(command, cwd=self.root / 'bootstrap', stderr=subprocess.PIPE,
                                  env=self.env | {'NOTIFY_SOCKET': '@' + address}) as app:
                try:
                    if failure:
                        _, error = app.communicate(timeout=10)
                        self.assertEqual(app.returncode, 1)
                        self.assertIn(failure, error.decode())
                        self.assertNotIn(b'private-marker', error)
                        self.assertNotIn(b'Traceback', error)
                        self.assertFalse(select.select([channel], [], [], 0)[0])
                        return
                    with os.fdopen(os.pidfd_open(app.pid), 'rb') as exited:
                        if channel not in select.select([channel, exited], [], [], 10)[0]:
                            app.kill()
                            self.fail(app.communicate()[1].decode() or 'No GTK readiness')
                    self.assertEqual(channel.recv(128), f'READY=1\nSTATUS={manage.TAG}'.encode())
                    proc = Path('/proc') / str(app.pid)
                    self.assertEqual((proc / 'cwd').readlink(), self.root / 'releases' / manage.TAG)
                    self.assertIn('libayatana-appindicator3.so.1', (proc / 'maps').read_text())
                finally:
                    app.kill()

    def test_managed_readiness(self) -> None:
        self.migrate()
        self.launch()

    def test_missing_codex(self) -> None:
        self.migrate()
        self.cli.unlink()
        self.launch('Codex executable')

    def test_corrupt_record(self) -> None:
        self.migrate()
        (self.root / 'dependencies').write_text('private-marker')
        self.launch('dependency record')

    def test_missing_typelib_and_manual_recovery(self) -> None:
        self.migrate()
        self.typelib.unlink()
        self.launch('Ayatana')
        shutil.copyfile(os.environ['AI_USAGE_TRACKER_TEST_AYATANA'], self.typelib)
        subprocess.run(['bash', 'install.sh', '--stage', str(Path.home())], check=True)
        for path in self.drops:
            shutil.copy(self.root / path.name, path)
        for path, content in self.saved.items():
            self.assertEqual(path.read_bytes(), content)
        self.assertEqual(self.login.lstat().st_ino, self.link)
        self.assertEqual(self.login.readlink(), self.unit)
        env = self.env | {'GI_TYPELIB_PATH': f"{self.types}:{self.env['GI_TYPELIB_PATH']}",
                          'PATH': f'{self.cli.parent}:/usr/bin:/bin'}
        subprocess.run(['/usr/bin/python3', '-EsB', '-c', '''
from ai_usage_tracker.desktop import Desktop, GLib, Gtk
assert Gtk.init_check()[0]
app = Desktop()
GLib.idle_add(app.window.destroy)
app.run()
assert app.closed
'''], env=env, check=True, timeout=10)
