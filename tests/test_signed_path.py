import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from cryptography.hazmat.primitives import serialization as pem
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from ai_usage_tracker.updates import release, helper, download, manage
from ai_usage_tracker.version import VERSION

OLD = 'v' + VERSION
NEW = 'v9.0.0'


class SignedPath(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        old = self.root / 'releases' / OLD
        (old / 'ai_usage_tracker').mkdir(parents=True)
        old.chmod(0o700)
        old.parent.chmod(0o700)
        (self.root / 'current').symlink_to('releases/' + OLD)
        for name in ('__init__', '__main__', 'version'):
            (old / f'ai_usage_tracker/{name}.py').write_text(f"VERSION = '{VERSION}'\n")
        helper.seal(old)
        key = Ed25519PrivateKey.generate()
        secret = self.root / 'secret'
        secret.write_bytes(key.private_bytes(pem.Encoding.PEM, pem.PrivateFormat.PKCS8,
                                            pem.BestAvailableEncryption(b'disposable')))
        secret.chmod(0o600)
        pin = key.public_key().public_bytes(pem.Encoding.Raw, pem.PublicFormat.Raw)
        (self.root / 'pin').write_bytes(pin)
        (self.root / 'pin').chmod(0o600)
        files = {str(p.relative_to(old)): p.read_bytes() for p in old.rglob('*.py')}
        files['ai_usage_tracker/version.py'] = b"VERSION = '9.0.0'\n"
        data = release.archive(files)
        self.assertEqual(data, release.archive(dict(reversed(list(files.items())))))
        with patch('getpass.getpass', return_value='disposable'), patch('sys.stdout', io.StringIO()):
            release.sign(NEW, data, secret, self.root / 'assets')

    def invoke(self, mode):
        script = '''
import sys
from pathlib import Path
from ai_usage_tracker.updates import helper, download
from ai_usage_tracker.updates.transaction import Health
root = Path(sys.argv[1])
class Service(helper.UserService):
    def dependencies(self, directory): return True
    def stop(self): (root / 'stopped').touch()
    def start(self, timeout):
        tag = (root / 'current').resolve().name
        return Health(tag, sys.argv[2] != 'fail' or tag == sys.argv[3])
download.fetch = lambda name, limit: (root / 'assets' / name).read_bytes()
print(helper.execute(root, Service(root), sys.argv[4] or None).outcome)
'''
        return subprocess.check_output([sys.executable, '-B', '-c', script, str(self.root), mode,
                                        OLD, NEW if mode != 'cancel' else ''], text=True,
                                       start_new_session=True, timeout=10).strip()

    def test_success(self):
        self.assertEqual(self.invoke('ok'), 'installed')
        self.assertEqual((self.root / 'current').resolve().name, NEW)

    def test_failed_start(self):
        self.assertEqual(self.invoke('fail'), 'rolled_back')
        self.assertEqual((self.root / 'current').resolve().name, OLD)

    def test_cancel(self):
        self.assertEqual(self.invoke('cancel'), 'cancelled')
        self.assertFalse((self.root / 'stopped').exists())

    def test_tamper(self):
        next((self.root / 'assets').glob('*.tar')).write_bytes(b'changed')
        self.assertEqual(self.invoke('ok'), 'manual')
        self.assertFalse((self.root / 'stopped').exists())
        self.assertFalse((self.root / 'releases' / NEW).exists())

    def test_interrupted_start_restores_previous_release_once(self):
        with helper.locked(self.root) as store:
            store.begin(helper.Switch(OLD, NEW))
            store.select(OLD, NEW)
        helper.before_start(self.root)
        self.assertEqual((self.root / 'current').resolve().name, OLD)
        with self.assertRaises(helper.UnsafeLayout):
            helper.before_start(self.root)

    def test_dirty_tree_rejected(self):
        (self.root / 'current/untracked').touch()
        self.assertEqual(self.invoke('ok'), 'manual')
        self.assertFalse((self.root / 'stopped').exists())

    def test_opt_in_keeps_login_and_settings(self):
        subprocess.run(['bash', 'install.sh', '--stage', str(self.root)], check=True)
        unit = self.root / 'config/systemd/user/ai-usage-tracker.service'
        login = unit.parent / 'graphical-session.target.wants/ai-usage-tracker.service'
        login.parent.mkdir()
        login.symlink_to(unit)
        settings = self.root / 'config/ai-usage-tracker/config.json'
        settings.parent.mkdir()
        settings.write_text('{}')
        managed = self.root / 'managed'
        payload = release.archive({'ai_usage_tracker/version.py': (self.root / 'current/ai_usage_tracker/version.py').read_bytes()})
        pin = (self.root / 'pin').read_bytes()
        original = unit.read_bytes()
        phases: list[tuple[bool, bool]] = []

        def record_probe() -> None:
            self.assertEqual(unit.read_bytes(), original)
            phases.append((managed.exists(), (managed / 'dependencies').is_file()))

        with (patch.dict(os.environ, XDG_CONFIG_HOME=str(self.root / 'config'), XDG_DATA_HOME=str(self.root / 'data')),
              patch.object(manage, 'ROOT', managed), patch.object(manage, 'package', return_value=payload),
              patch.object(manage, 'git', return_value=b'https://github.com/blackbxdev/ai-usage-tracker.git'),
              patch('ai_usage_tracker.updates.dependencies.Dependencies.probe', side_effect=record_probe),
              patch.object(manage, 'ctl', side_effect=[str(unit), 'inactive', ''] * 2 + ['', ''])):
            manage.manage('migrate', pin.hex())
            self.assertEqual(phases, [(False, False), (True, True)])
        self.assertEqual((managed / 'pin').read_bytes(), pin)
        self.assertIn('Type=notify', login.read_text())
        self.assertIn(f'WorkingDirectory={managed}/bootstrap\n', login.read_text())
        self.assertIn('ai_usage_tracker.updates.helper launch', login.read_text())
        self.assertFalse((managed / 'bootstrap').is_symlink())
        self.assertNotEqual((managed / 'bootstrap/ai_usage_tracker/version.py').stat().st_ino,
                            (managed / 'current/ai_usage_tracker/version.py').stat().st_ino)
        self.assertEqual(settings.read_text(), '{}')


class Transport(unittest.TestCase):
    def test_cdn(self):
        first, second = MagicMock(), MagicMock()
        redirect = first.getresponse.return_value.__enter__.return_value
        redirect.status = 302
        redirect.getheader.return_value = 'https://release-assets.githubusercontent.com/github-production-release-asset/1/a?x=1'
        asset = second.getresponse.return_value.__enter__.return_value
        asset.status = 200
        asset.getheader.return_value = None
        asset.length = 0
        asset.read1.side_effect = [b'abc', b'']
        with patch.object(download, 'HTTPSConnection', side_effect=[first, second]):
            self.assertEqual(download.fetch('ai-usage-tracker-v2.0.0.tar', 3), b'abc')
        second.request.assert_called_once_with('GET', '/github-production-release-asset/1/a?x=1',
                                               headers={'User-Agent': 'AI Usage Tracker'})

    def test_invalid_redirect(self):
        with patch.object(download, 'HTTPSConnection') as connection:
            redirect = connection.return_value.getresponse.return_value.__enter__.return_value
            redirect.status = 302
            redirect.getheader.return_value = 'https://release-assets.githubusercontent.com@invalid.example/a'
            with self.assertRaises(ValueError):
                download.fetch('ai-usage-tracker-v2.0.0.tar', 3)
            self.assertEqual(connection.call_count, 1)
