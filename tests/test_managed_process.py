import hashlib
import json
import os
import secrets
import select
import shutil
import signal
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path

from cryptography.hazmat.primitives import serialization as pem
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from ai_usage_tracker.updates.helper import seal
from ai_usage_tracker.updates.transaction_store import Switch, locked
from ai_usage_tracker.updates.verification import ReleaseBundle, verify_and_stage
from ai_usage_tracker.version import VERSION

OLD = 'v' + VERSION
NEW = 'v9.0.0'
PY = ['/usr/bin/python3', '-EsB', '-m']
FIXTURES = Path(__file__).resolve().parent / 'fixtures'


class ManagedProcess(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = self.home / 'synthetic'
        self.root = self.home / '.local/share/ai-usage-tracker-managed'
        self.assets = self.home / 'assets'
        self.unit = self.home / 'config/systemd/user/ai-usage-tracker.service'
        self.repo.mkdir()
        self.env = {k: os.environ[k] for k in ('DISPLAY', 'XAUTHORITY', 'GI_TYPELIB_PATH', 'PYTHONPATH',
                    'LD_LIBRARY_PATH', 'XDG_DATA_DIRS', 'GSETTINGS_BACKEND') if k in os.environ}
        self.env.update(PATH='/usr/bin:/bin', HOME=str(self.home), TMPDIR=str(self.home),
                        GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL='/dev/null',
                        GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='remote.origin.url',
                        GIT_CONFIG_VALUE_0='https://github.com/blackbxdev/ai-usage-tracker.git',
                        FAKE_MANAGER=str(FIXTURES / 'user_manager_command.py'), MANAGER_SOCKET=secrets.token_hex())
        for kind in ('config', 'state', 'cache', 'data', 'runtime'):
            location = self.home / kind
            location.mkdir(0o700)
            self.env['XDG_RUNTIME_DIR' if kind == 'runtime' else f'XDG_{kind.upper()}_HOME'] = str(location)
        for path in (*Path('ai_usage_tracker').rglob('*.py'), *Path('assets/providers').glob('*.png'),
                     Path('assets/ai-usage-tracker.png'), Path('install.sh'), Path('ai-usage-tracker'), *Path('packaging').glob('*')):
            if path.is_file():
                dest = self.repo / path
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, dest)
        shutil.copyfile(FIXTURES / 'managed_runtime.py', self.repo / 'ai_usage_tracker/__init__.py')
        self.call(['git', 'init', '-q', '--template='])
        self.secret = self.home / 'throwaway.pem'
        key = Ed25519PrivateKey.generate()
        self.pin = key.public_key().public_bytes(pem.Encoding.Raw, pem.PublicFormat.Raw)
        self.secret.write_bytes(key.private_bytes(pem.Encoding.PEM, pem.PrivateFormat.PKCS8,
                                                pem.BestAvailableEncryption(b'disposable')))
        self.secret.chmod(0o600)
        self.call(['bash', 'install.sh', '--stage', str(self.home)])
        self.before_migration()
        self.call([*PY, 'ai_usage_tracker.updates.manage', 'migrate', '--trusted-public-hex', self.pin.hex()])
        self.assertEqual((self.root / 'pin').read_bytes(), self.pin)
        self.env['TEST_DESKTOP'] = '1'
        self.log = self.enterContext((self.home / 'stderr').open('wb'))
        self.manager = self.enterContext(socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET))
        self.manager.bind('\0' + self.env['MANAGER_SOCKET'])
        self.manager.listen()
        self.manager.settimeout(8)

    def before_migration(self):
        self.env['FAKE_STATE'] = 'active'
        preview = self.call([*PY, 'ai_usage_tracker.updates.manage', 'preflight'])
        self.assertIn(b'not verified', preview)
        self.env.pop('FAKE_STATE')
        self.call([*PY, 'ai_usage_tracker.updates.manage', 'migrate', '--trusted-public-hex', self.pin.hex()], success=False)
        self.assertFalse(self.root.exists())
        self.commit(OLD)

    def call(self, args, *, success=True):
        proc = subprocess.run(args, cwd=self.repo, env=self.env, capture_output=True, input=b'disposable\n',
                              start_new_session=True, timeout=15)
        self.assertEqual(proc.returncode == 0, success, proc.stderr.decode())
        return proc.stdout.strip()

    def commit(self, tag):
        self.call(['git', 'add', '.'])
        self.call(['git', '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                   'commit', '-qm', tag])
        self.call(['git', 'tag', tag])

    def sign(self, broken=False):
        (self.repo / 'ai_usage_tracker/version.py').write_text("VERSION = '9.0.0'\n")
        if broken:
            (self.repo / 'ai_usage_tracker/updates/helper.py').write_text(
                "from pathlib import Path\n(Path.home() / 'broken-import').touch()\n"
                "raise ImportError('broken release')\n")
        self.commit(NEW)
        self.signer = [*PY, 'ai_usage_tracker.updates.release', NEW, self.secret]
        self.assertEqual(self.call([*self.signer, self.assets]), self.pin.hex().encode())

    def stage(self):
        tar = self.assets / f'ai-usage-tracker-{NEW}.tar'
        manifest = Path(str(tar) + '.json').read_bytes()
        self.assertEqual(json.loads(manifest)['sha256'], hashlib.sha256(tar.read_bytes()).hexdigest())
        with tar.open('rb') as stream:
            bundle = ReleaseBundle(manifest, Path(str(tar) + '.sig').read_bytes(), tar.name, stream)
            return verify_and_stage(NEW, bundle, self.root / 'releases', pin=self.pin).directory

    def test_staged_analytics_imports(self) -> None:
        fixture = self.repo / 'ai_usage_tracker/analytics/stage_fixture.py'
        fixture.write_text('from ..timestamps import format_timestamp\n')
        modules = [path.relative_to(self.repo) for folder in ('analytics', 'ui')
                   for path in (self.repo / 'ai_usage_tracker' / folder).rglob('*.py')]
        modules.append(Path('ai_usage_tracker/timestamps.py'))
        self.sign()
        stage = self.stage()
        probe = (
            'from ai_usage_tracker.ui.analytics import AnalyticsWindow\n'
            'from importlib import import_module\n'
            'from pathlib import Path\n'
            'import sys\n'
            'for path in map(Path, sys.argv[1:]):\n'
            '    name = ".".join(path.with_suffix("").parts).removesuffix(".__init__")\n'
            '    assert Path(import_module(name).__file__).resolve() == path.resolve(), name\n'
        )
        subprocess.run(['/usr/bin/python3', '-B', '-s', '-c', probe, *modules],
                       cwd=stage, env=self.env, check=True, timeout=15)

    def test_sign_exact_tag_deterministic_and_verify(self):
        self.sign()
        again = self.home / 'again'
        self.call([*self.signer, again])
        for path in self.assets.iterdir():
            self.assertEqual(path.read_bytes(), (again / path.name).read_bytes())
        self.assertEqual((self.stage() / 'ai_usage_tracker/version.py').read_text(), "VERSION = '9.0.0'\n")
        (self.repo / 'dirty').touch()
        self.call([*self.signer, self.home / 'dirty-output'], success=False)
        self.commit('v9.0.1')
        self.call([*self.signer, self.home / 'wrong-head'], success=False)

    def test_explicit_pin_rotation(self):
        rotate = [*PY, 'ai_usage_tracker.updates.manage', 'rotate', '--trusted-public-hex']
        self.call([*rotate, '00' * 32], success=False)
        self.assertEqual((self.root / 'pin').read_bytes(), self.pin)
        replacement = Ed25519PrivateKey.generate().public_key().public_bytes(pem.Encoding.Raw, pem.PublicFormat.Raw)
        self.call([*rotate, replacement.hex()])
        self.assertEqual((self.root / 'pin').read_bytes(), replacement)
        self.assertEqual((self.root / 'pin').stat().st_mode & 0o777, 0o600)

    def errors(self):
        return (self.home / 'stderr').read_text()[-1600:]

    @staticmethod
    def stop(process):
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=5)

    def spawn(self, args, cwd, **env):
        proc = subprocess.Popen(args, cwd=cwd, env=self.env | env, stderr=self.log,
                                stdout=subprocess.DEVNULL, start_new_session=True, umask=0o077)
        self.addCleanup(self.stop, proc)
        return proc

    def start(self, confirm=''):
        fields = dict(line.split('=', 1) for line in self.unit.read_text().splitlines() if '=' in line)
        address = secrets.token_hex()
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as notify:
            notify.bind('\0' + address)
            self.desktop = self.spawn(fields['ExecStart'].split(), fields['WorkingDirectory'],
                                      NOTIFY_SOCKET='@' + address, CONFIRM=confirm)
            fd = os.pidfd_open(self.desktop.pid)
            try:
                ready, _, _ = select.select([notify, fd], [], [], 8)
            finally:
                os.close(fd)
            self.assertTrue(ready, self.errors())
            if notify not in ready:
                self.desktop.wait(timeout=2)
                return None
            message = notify.recv(256).decode()
            self.assertTrue(message.startswith('READY=1\nSTATUS='))
            tag = message.split('STATUS=')[1]
            self.assertEqual(Path(f'/proc/{self.desktop.pid}/cwd').resolve(), self.root / 'releases' / tag)
            (self.home / 'ready').write_text(tag)
            return tag

    def test_interrupted_broken_import(self):
        self.sign(broken=True)
        seal(self.stage())
        with locked(self.root) as store:
            store.begin(Switch(OLD, NEW))
            store.select(OLD, NEW)
        self.assertEqual(self.start(), OLD, self.errors())
        self.assertEqual((self.root / 'current').resolve().name, OLD)
        self.assertFalse((self.home / 'broken-import').exists())

    def handoff(self, installed=OLD):
        self.assertEqual(self.start('yes'), installed, self.errors())
        runner = self.enterContext(self.manager.accept()[0])
        command, *args = json.loads(runner.recv(4096))
        self.assertEqual(command, '/usr/bin/systemd-run')
        cwd = next(arg.split('=', 1)[1] for arg in args if arg.startswith('--working-directory='))
        worker = self.spawn(args[args.index('/usr/bin/python3'):], cwd)
        self.assertNotEqual(os.getsid(self.desktop.pid), os.getsid(worker.pid))
        events = []
        fd = os.pidfd_open(worker.pid)
        self.addCleanup(os.close, fd)
        while True:
            ready, _, _ = select.select([fd, self.manager], [], [], 10)
            self.assertTrue(ready, self.errors())
            if fd in ready:
                break
            with self.manager.accept()[0] as client:
                command, action, unit = json.loads(client.recv(4096))
                self.assertEqual((command, unit), ('/usr/bin/systemctl', 'ai-usage-tracker.service'))
                if action == 'stop':
                    self.stop(self.desktop)
                    self.assertIsNone(worker.poll())
                    events.append('stop')
                    client.send(b'ok')
                else:
                    self.assertEqual(action, 'start')
                    events.append(self.start())
                    client.send(b'ok' if events[-1] else b'failed')
        self.assertEqual(worker.wait(timeout=1), 0 if events else 1, self.errors())
        self.assertIsNone(self.desktop.poll())
        return events

    def test_restart(self):
        self.sign()
        self.assertEqual(self.handoff(), ['stop', NEW], self.errors())
        self.assertTrue((self.root / 'transaction.log').read_text().endswith(' installed\n'))

    def test_failed_restart(self):
        self.sign(broken=True)
        self.assertEqual(self.handoff(), ['stop', None, 'stop', OLD], self.errors())
        self.assertTrue((self.home / 'broken-import').exists())
        self.assertTrue((self.root / 'transaction.log').read_text().endswith(' rolled_back\n'))

    def test_missing_dependency_keeps_desktop(self):
        self.sign()
        self.env['NO_INDICATOR'] = '1'
        self.assertEqual(self.handoff(), [], self.errors())
        self.assertTrue((self.root / 'releases' / NEW).is_dir())
        self.assertFalse((self.root / 'transaction.log').exists())
