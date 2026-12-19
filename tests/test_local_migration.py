import hashlib
import json
import subprocess
import time

from ai_usage_tracker.config import default_config

from tests import test_managed_process as process


class LocalMigration(process.ManagedProcess):
    def before_migration(self):
        folder = self.unit.with_suffix('.service.d')
        folder.mkdir()
        self.path = folder / '20-codex-path.conf'
        self.gi = folder / '30-ayatana.conf'
        lib = self.home / '.local/lib'
        types = lib / 'girepository-1.0'
        types.mkdir(parents=True)
        (types / 'AyatanaAppIndicator3-0.1.typelib').write_bytes(b'fixture')
        (lib / 'libayatana-appindicator3.so.1').write_bytes(b'fixture')
        binary = self.home / '.local/bin/codex'
        binary.parent.mkdir()
        target = lib / 'codex.js'
        target.write_text('#!/bin/sh\nread a\necho \'{"id":1,"result":{}}\'\nread b; read c\n'
                          'echo \'{"id":2,"result":{"rateLimits":{"primary":{"windowDurationMins":10080,"usedPercent":26}}}}\'\n')
        target.chmod(0o700)
        binary.symlink_to('../lib/codex.js')
        self.path.write_text('[Service]\nEnvironment="PATH=%h/.local/bin:/usr/bin:/bin"\n')
        self.gi.write_text(f'[Service]\nEnvironment=GI_TYPELIB_PATH={types}\nEnvironment=LD_LIBRARY_PATH={lib}\n')
        self.env['LOCAL_TEST'] = '1'
        super().before_migration()
        self.assertFalse(self.root.exists())
        self.assertNotIn('daemon-reload', (self.home / 'commands').read_text())
        original = self.path.read_bytes()
        unit = self.unit.read_bytes()
        for line in ('ExecStart=private-marker', 'Environment=LD_PRELOAD=private-marker',
                     'Environment=PATH=%h/.local/bin::/bin', 'Environment=PATH=/tmp/private-marker'):
            self.path.write_text('[Service]\n' + line + '\n')
            result = subprocess.run([*process.PY, 'ai_usage_tracker.updates.manage', 'migrate',
                                     '--trusted-public-hex', self.pin.hex()], cwd=self.repo,
                                    env=self.env, capture_output=True, timeout=15)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn(b'private-marker', result.stderr + result.stdout)
            self.assertFalse(self.root.exists())
            self.assertEqual(self.unit.read_bytes(), unit)
        self.path.write_bytes(original)
        self.backups = {p.name: p.read_bytes() for p in (self.path, self.gi)}
        self.login = self.unit.parent / 'graphical-session.target.wants/ai-usage-tracker.service'
        self.login.parent.mkdir()
        self.login.symlink_to(self.unit)
        self.settings = self.home / 'config/ai-usage-tracker/config.json'
        self.settings.parent.mkdir(mode=0o700)
        self.icon = self.settings.parent / 'custom.png'
        self.png = (self.repo / 'assets/ai-usage-tracker.png').read_bytes()
        self.icon.write_bytes(self.png)
        data = default_config()
        data['appearance']['icon_paths']['codex'] = str(self.icon)
        data['general']['launch_on_login'] = True
        data['updates']['automatic'] = False
        data['notifications']['enabled'] = False
        data['providers']['openrouter']['enabled'] = True
        data['providers']['codex']['enabled'] = True
        self.original = json.dumps(data)
        self.settings.write_text(self.original)
        self.settings.chmod(0o600)
        self.history = self.home / 'state/ai-usage-tracker/analytics.json'
        self.history.parent.mkdir(mode=0o700)
        self.point = [time.time() - 3600, None, 80]
        scope = hashlib.sha256(b'codex-unidentified').hexdigest()
        self.history.write_text(json.dumps({'keys': ['', scope], 'codex': [self.point], 'router': []}))
        self.history.chmod(0o600)

    def start(self, confirm=''):
        tag = super().start(confirm)
        if tag:
            self.assertTrue((self.home / f'checked-{self.desktop.pid}').exists(), self.errors())
            self.assertEqual(self.settings.read_text(), self.original)
            self.assertEqual(self.icon.read_bytes(), self.png)
            self.assertEqual(self.login.readlink(), self.unit)
            history = json.loads(self.history.read_bytes())
            self.assertEqual(history['codex'][0], self.point)
            self.assertEqual(history['codex'][-1][-1], 74)
            self.assertEqual(history['router'][-1][-1], 42.75)
            for name, raw in self.backups.items():
                self.assertEqual((self.root / name).read_bytes(), raw)
                self.assertFalse((self.path.parent / name).exists())
        return tag
