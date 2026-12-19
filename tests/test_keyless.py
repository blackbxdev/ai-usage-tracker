import hashlib
import json
import os
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from ai_usage_tracker.updates import download, helper, keyless, manage, release, verification
from ai_usage_tracker.updates.transaction import Health

FAKE = b'''#!/usr/bin/python3 -I
import hashlib, json, sys
from pathlib import Path
assert sys.argv[1] == 'verify-blob'
args = dict(zip(sys.argv[2:-1:2], sys.argv[3:-1:2], strict=True))
assert Path(args['--trusted-root']).read_bytes() == b'synthetic root'
assert Path(args['--bundle']).read_bytes() == json.dumps({
    'identity': args['--certificate-identity'], 'issuer': args['--certificate-oidc-issuer'],
    'ref': args['--certificate-github-workflow-ref'], 'chain': True, 'log': True,
    'digest': hashlib.sha256(Path(sys.argv[-1]).read_bytes()).hexdigest(),
}, sort_keys=True).encode()
'''
TAG = 'v9.0.0'
NAME = f'ai-usage-tracker-{TAG}.tar'


class Panel(helper.UserService):
    def dependencies(self, directory):
        return True

    def stop(self):
        (self.root / 'stopped').touch()

    def start(self, timeout):
        tag = (self.root / 'current').resolve().name
        return Health(tag, tag != TAG or not (self.root / 'fail').exists())


class Keyless(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch('pathlib.Path.home', return_value=self.home))
        base = self.home / '.local/share/ai-usage-tracker-verifier'
        base.mkdir(parents=True, mode=0o700)
        manage.replace(base / 'cosign', FAKE, 0o700)
        wheel = base / 'sigstore.whl'
        with zipfile.ZipFile(wheel, 'w') as output:
            output.writestr(keyless.ROOT_ENTRY, b'synthetic root')
        wheel.chmod(0o600)
        self.enterContext(patch.multiple(keyless, COSIGN=hashlib.sha256(FAKE).hexdigest(),
                                         WHEEL=hashlib.sha256(wheel.read_bytes()).hexdigest()))
        self.root = self.home / 'managed'
        old = self.root / 'releases' / helper.TAG
        (old / 'ai_usage_tracker').mkdir(parents=True)
        for directory in (self.root, old.parent, old):
            directory.chmod(0o700)
        files = {f'ai_usage_tracker/{name}.py': b'' for name in ('__init__', '__main__', 'version')}
        files['ai_usage_tracker/version.py'] = f"VERSION = '{helper.TAG[1:]}'\n".encode()
        for name, content in files.items():
            (old / name).write_bytes(content)
        helper.seal(old)
        self.bootstrap = release.archive(files)
        (self.root / 'current').symlink_to('releases/' + helper.TAG)
        manage.replace(self.root / 'policy', keyless.POLICY)
        files['ai_usage_tracker/version.py'] = b"VERSION = '9.0.0'\n"
        archive = release.archive(files)
        manifest = release.manifest_bytes(TAG, archive)
        self.fields = dict(identity='https://github.com/blackbxdev/ai-usage-tracker/.github/workflows/release.yml@refs/heads/main',
                           ref='refs/heads/main', issuer='https://token.actions.githubusercontent.com',
                           chain=True, log=True, digest=hashlib.sha256(manifest).hexdigest())
        self.assets = {NAME: archive, NAME + '.json': manifest,
                       NAME + '.sigstore.json': json.dumps(self.fields, sort_keys=True).encode()}
        self.fetch = self.enterContext(patch.object(download, 'fetch', side_effect=lambda n, limit: self.assets[n]))

    def update(self):
        return helper.execute(self.root, Panel(self.root), TAG).outcome

    def test_install(self):
        self.assertEqual(self.update(), 'installed')
        self.assertEqual(helper.installed_trust(self.root), keyless.POLICY)
        self.assertFalse((self.root / 'pin').exists())

    def test_rollback(self):
        (self.root / 'fail').touch()
        self.assertEqual(self.update(), 'rolled_back')
        self.assertEqual((self.root / 'current').resolve().name, helper.TAG)
        self.assertEqual(helper.installed_trust(self.root), keyless.POLICY)

    def test_wrong_claims_or_proof_never_fetch_archive(self):
        for field in self.fields:
            with self.subTest(field=field):
                self.assets[NAME + '.sigstore.json'] = json.dumps({**self.fields, field: False}, sort_keys=True).encode()
                self.assertEqual(self.update(), 'manual')
        self.assertEqual({call.args[0] for call in self.fetch.call_args_list},
                         {NAME + '.json', NAME + '.sigstore.json'})
        self.assertFalse((self.root / 'stopped').exists())

    def test_archive_tamper(self):
        self.assets[NAME] = bytes(len(self.assets[NAME]))
        self.assertEqual(self.update(), 'manual')
        self.assertFalse((self.root / 'releases' / TAG).exists())

    def test_manifest_tamper(self):
        self.assets[NAME + '.json'] += b' '
        self.assertEqual(self.update(), 'manual')
        self.assertEqual(self.fetch.call_count, 2)

    def test_dependency_tamper(self):
        (self.home / '.local/share/ai-usage-tracker-verifier/cosign').write_bytes(b'changed')
        self.assertEqual(self.update(), 'manual')

    def test_timeout(self):
        with patch.object(subprocess, 'run', side_effect=subprocess.TimeoutExpired('fake', 15)) as run:
            with self.assertRaises(verification.VerificationError):
                download.bundle(TAG, keyless.POLICY)
            self.assertEqual(run.call_args.kwargs['timeout'], 15)

    def test_size(self):
        self.assets[NAME + '.sigstore.json'] = bytes(keyless.LIMIT + 1)
        self.assertEqual(self.update(), 'manual')
        self.fetch.assert_called_with(NAME + '.sigstore.json', 65536)

    def test_no_rotation_or_fallback(self):
        with patch.object(manage, 'ROOT', self.root), self.assertRaises(manage.UnsafeLayout):
            manage.manage('rotate', '02' * 32)
        manage.replace(self.root / 'policy', bytes(32))
        self.assertFalse(helper.Independent(self.root).trusted())
        self.assertEqual(self.update(), 'manual')
        self.fetch.assert_not_called()

    def test_migration(self):
        subprocess.run(['bash', 'install.sh', '--stage', str(self.home)], check=True)
        unit = self.home / 'config/systemd/user/ai-usage-tracker.service'
        managed = self.home / 'new'
        with (patch.dict(os.environ, XDG_CONFIG_HOME=str(self.home / 'config'), XDG_DATA_HOME=str(self.home / 'data')),
              patch.object(manage, 'ROOT', managed), patch.object(manage, 'package', return_value=self.bootstrap),
              patch.object(manage, 'git', return_value=b'https://github.com/blackbxdev/ai-usage-tracker.git'),
              patch('ai_usage_tracker.updates.dependencies.Dependencies.probe'),
              patch.object(manage, 'ctl', side_effect=[str(unit), 'inactive', ''] * 2 + ['', ''])):
            manage.manage('migrate', keyless=True)
        self.assertEqual(helper.installed_trust(managed), keyless.POLICY)
        self.assertTrue(helper.Independent(managed).trusted())

    def test_missing_dependency(self):
        with tempfile.TemporaryDirectory() as tmp, patch('pathlib.Path.home', return_value=Path(tmp)):
            with self.assertRaisesRegex(manage.UnsafeLayout, 'Cosign'):
                manage.manage('preflight', keyless=True)

    def test_foreign_workflow_policy_is_not_trusted(self) -> None:
        foreign = keyless.POLICY.replace(b'/ai-usage-tracker/', b'/another-project/')
        manage.replace(self.root / 'policy', foreign)
        self.assertFalse(helper.Independent(self.root).trusted())

    def test_conflicting_trust(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manage.replace(root / 'pin', b'a' * 32)
            manage.replace(root / 'policy', b'unknown')
            self.assertFalse(helper.Independent(root).trusted())
