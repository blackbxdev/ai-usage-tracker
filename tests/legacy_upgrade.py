import shutil
import subprocess
import unittest
from pathlib import Path

from tests import test_managed_process as process

BASE = 'b985753c9b12c655ed3abe06d9c8da8c536bfc4e'
LEGACY = 'v1.3.0'


class LegacyUpgrade(process.ManagedProcess):
    def before_migration(self):
        self.candidate = self.home / 'candidate'
        shutil.copytree(self.repo / 'burnstrip', self.candidate)
        for path in (self.repo / 'burnstrip').rglob('*.py'):
            relative = path.relative_to(self.repo)
            if relative == Path('burnstrip/__init__.py'):
                continue
            if relative in (Path('burnstrip/updates/dependencies.py'), Path('burnstrip/updates/probe.py'),
                            Path('burnstrip/updates/keyless.py')):
                path.unlink()
                continue
            path.write_bytes(subprocess.check_output(
                ['/usr/bin/git', '--no-optional-locks', '--no-replace-objects', '--no-lazy-fetch',
                 'cat-file', 'blob', f'{BASE}:{relative}'], env=self.env, timeout=10))
        self.commit(LEGACY)

    def test_signed_legacy_upgrade(self):
        bootstrap = self.root / 'bootstrap/burnstrip'
        self.assertEqual((bootstrap / 'version.py').read_text(), "VERSION = '1.3.0'\n")
        self.assertFalse((self.root / 'dependencies').exists())
        self.assertFalse((bootstrap / 'updates/dependencies.py').exists())
        original = {p: p.read_bytes() for p in bootstrap.rglob('*.py')}
        shutil.copytree(self.candidate, self.repo / 'burnstrip', dirs_exist_ok=True)
        self.commit(process.OLD)
        self.call([*process.PY, 'burnstrip.updates.release', process.OLD, self.secret, self.assets])
        self.env['TEST_TARGET'] = process.OLD
        self.assertEqual(self.handoff(LEGACY), ['stop', process.OLD], self.errors())
        self.assertTrue((self.root / 'transaction.log').read_text().endswith(' installed\n'))
        self.assertEqual({p: p.read_bytes() for p in bootstrap.rglob('*.py')}, original)
        self.assertFalse((self.root / 'dependencies').exists())
        self.assertEqual((self.root / 'pin').read_bytes(), self.pin)


def load_tests(loader, tests, pattern):
    return unittest.TestSuite([LegacyUpgrade('test_signed_legacy_upgrade')])
