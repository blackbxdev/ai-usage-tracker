import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from burnstrip.updates.dependencies import CODEX, PANEL, Dependencies, configured
from burnstrip.updates.helper import UserService


class DependencyLayout(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.file = self.root / 'dependencies'
        self.version = self.root / 'bootstrap/burnstrip/version.py'
        self.version.parent.mkdir(parents=True)
        self.version.write_bytes(b"VERSION = '1.3.0'\n")
        self.version.chmod(0o600)

    def test_legacy_uses_no_local_or_environment_data(self):
        with patch.dict(os.environ, PATH='/fake', GI_TYPELIB_PATH='/fake', LD_LIBRARY_PATH='/fake'):
            self.assertEqual(configured(self.root), Dependencies())
            with patch('subprocess.run') as run, patch('burnstrip.updates.helper.ctl') as ctl:
                ctl.side_effect = ['', str(self.root / 'bootstrap'), 'notify']
                (self.version.parent / '__main__.py').touch()
                self.assertTrue(UserService(self.root).dependencies(self.root / 'bootstrap'))
                self.assertEqual(run.call_args.kwargs['input'], b'\n\n')
                self.assertEqual(run.call_args.kwargs['env'], {'HOME': str(Path.home()), 'PATH': '/usr/bin:/bin'})
        self.assertFalse(self.file.exists())

    def test_bad_file_never_becomes_legacy(self):
        for raw in (b'', b'bad', b'\n\n\n', b'/tmp\n\n', b'\n\n/missing', b'\xff'):
            self.file.write_bytes(raw)
            self.file.chmod(0o600)
            with self.subTest(raw=raw), self.assertRaises((ValueError, OSError)):
                configured(self.root)
        self.file.unlink()
        self.file.symlink_to('missing')
        with self.assertRaises(ValueError):
            configured(self.root)

    def test_new_or_ambiguous_install_requires_data(self):
        for marker in (self.root / CODEX, self.root / PANEL, self.version.parent / 'updates/dependencies.py'):
            marker.parent.mkdir(exist_ok=True)
            marker.touch()
            with self.subTest(marker=marker), self.assertRaises((ValueError, OSError)):
                configured(self.root)
            marker.unlink()
        self.version.write_bytes(b"VERSION = '1.3.1'\n")
        with self.assertRaises((ValueError, OSError)):
            configured(self.root)
        self.file.write_bytes(b'\n\n')
        self.file.chmod(0o600)
        (self.root / CODEX).touch()
        with self.assertRaises(ValueError):
            configured(self.root)
