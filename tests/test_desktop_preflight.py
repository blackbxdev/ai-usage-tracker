import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_usage_tracker.updates.dependencies import APP, CODEX, PANEL, TYPE, Dependencies, UnsafeLayout


class DesktopPreflight(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(Path, 'home', return_value=self.home))
        self.env = {'HOME': str(self.home), 'PATH': '/usr/bin:/bin',
                    'XDG_CONFIG_HOME': str(self.home / 'config'), 'XDG_DATA_HOME': str(self.home / 'data')}
        subprocess.run(['bash', 'install.sh', '--stage', str(self.home)], env=self.env, check=True)
        self.folder = self.home / 'config/systemd/user/ai-usage-tracker.service.d'
        self.folder.mkdir()
        self.cli = self.folder / CODEX
        self.panel = self.folder / PANEL
        self.cli.write_text('[Service]\nEnvironment=PATH=%h/.nvm/versions/node/v24.13.0/bin:/usr/bin:/bin\n')
        self.panel.write_text('[Service]\nEnvironment=GI_TYPELIB_PATH=%h/.local/share/girepository-1.0\n')
        self.types = self.home / '.local/share/girepository-1.0'
        self.types.mkdir(parents=True)
        (self.types / TYPE).write_bytes(b'fixture')
        (self.types.parent / APP).write_bytes(b'never load')
        self.bin = self.home / '.nvm/versions/node/v24.13.0/bin'
        self.bin.mkdir(parents=True)
        self.target = self.bin.parent / 'lib/codex.js'
        self.target.parent.mkdir()
        self.target.write_text('#!/bin/sh\nexit 1\n')
        self.target.chmod(0o775)
        (self.bin / 'codex').symlink_to('../lib/codex.js')
        self.bin.chmod(0o775)

    def preview(self, *args: str) -> str:
        before = [(p.stat().st_mode, p.read_bytes()) for p in (self.cli, self.panel)]
        result = subprocess.run(['/usr/bin/python3', '-EsB', '-c', '''
import runpy, subprocess
from pathlib import Path
from ai_usage_tracker.updates import helper, release
unit = Path.home() / 'config/systemd/user/ai-usage-tracker.service'
def show(command, flag, field, *rest):
    assert command == 'show'
    return {'FragmentPath': str(unit), 'DropInPaths': ' '.join(map(str, sorted(unit.with_suffix('.service.d').iterdir())))}[field]
helper.ctl = show
release.git = lambda *args: b'https://github.com/blackbxdev/ai-usage-tracker.git'
def probe(command, **kw):
    assert command[-1] == 'ai_usage_tracker.updates.probe' and len(__import__('sys').argv) == 2
subprocess.run = probe
runpy.run_module('ai_usage_tracker.updates.manage', run_name='__main__')
''', 'preflight', *args], env=self.env, capture_output=True, text=True, timeout=10)
        text = result.stdout + result.stderr
        self.assertEqual(result.returncode, 2 if args else 0, text)
        self.assertNotIn(str(self.home), text)
        self.assertNotIn('private-marker', text)
        self.assertEqual(before, [(p.stat().st_mode, p.read_bytes()) for p in (self.cli, self.panel)])
        self.assertFalse((self.home / '.local/share/ai-usage-tracker-managed').exists())
        return text

    def test_writable_overrides(self) -> None:
        self.folder.chmod(0o775)
        self.cli.chmod(0o664)
        self.panel.chmod(0o664)
        self.panel.write_text('[Service]\nEnvironment=GI_TYPELIB_PATH=/private-marker\n')
        text = self.preview('--keyless')
        for label in ('Cosign', 'drop-in directory', CODEX, PANEL, 'group', 'Codex', 'Ayatana'):
            self.assertIn(label, text)
        self.assertNotIn('Release not verified', text)
        self.assertEqual(self.folder.stat().st_mode & 0o777, 0o775)

    def test_independent_blockers(self) -> None:
        (self.types / TYPE).chmod(0o664)
        text = self.preview('--keyless')
        for label in ('Cosign', 'Codex', 'directory', 'Ayatana', 'typelib'):
            self.assertIn(label, text)

    def test_target(self) -> None:
        self.bin.chmod(0o755)
        self.assertIn('target', self.preview('--keyless'))

    def test_private_replacement(self) -> None:
        private = self.home / '.local/ai-usage-tracker-codex/bin'
        private.mkdir(parents=True, mode=0o700)
        (private / 'codex').write_bytes(b'not executed')
        (private / 'codex').chmod(0o700)
        self.cli.write_text('[Service]\nEnvironment="PATH=%h/.local/ai-usage-tracker-codex/bin:/usr/bin:/bin"\n')
        self.assertIn('Release not verified', self.preview())
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o775)

    def test_share_is_not_a_library_directory(self) -> None:
        self.assertEqual(Dependencies(types=str(self.types)).panel(), (self.types, ()))
        with self.assertRaises(UnsafeLayout):
            Dependencies(types=str(self.types), libraries=str(self.types.parent)).panel()
        (self.types / TYPE).unlink()
        (self.types / TYPE).symlink_to('../' + APP)
        with self.assertRaises(UnsafeLayout):
            Dependencies(types=str(self.types)).panel()
