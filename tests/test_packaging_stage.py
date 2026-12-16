"""Offline packaging checks; never invoke the host service manager."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Final

ROOT: Final = Path(__file__).resolve().parents[1]


class PackagingTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.source = self.base / 'checkout with spaces %h'
        self.stage = self.base / 'stage root'
        self.stage.mkdir()
        self.home = self.base / 'fake home'
        self.home.mkdir()
        self.unit = self.stage / 'config/systemd/user/burnstrip.service'
        self.desktop = self.stage / 'data/applications/burnstrip.desktop'
        shutil.copytree(ROOT / 'packaging', self.source / 'packaging')
        for script in ('install.sh', 'uninstall.sh'):
            shutil.copy2(ROOT / script, self.source)
        module = self.source / 'burnstrip'
        module.mkdir()
        (module / '__init__.py').touch()
        (module / '__main__.py').write_text('print("fixture")\n')
        stub = self.base / 'systemctl'
        stub.write_text('#!/bin/sh\ntouch "$HOME/called"\nexit 1\n')
        stub.chmod(0o700)
        self.env = {'PATH': f'{self.base}:/usr/bin:/bin', 'HOME': str(self.home)}
        for key in ('CONFIG', 'DATA', 'CACHE', 'STATE'):
            self.env[f'XDG_{key}_HOME'] = str(self.home / key)

    def stage_script(self, script: str) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            [self.source / script, '--stage', self.stage], cwd=self.base,
            env=self.env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(list(self.home.iterdir()), [])
        return result

    def test_launcher_starts_module_from_checkout(self) -> None:
        for _ in range(2):
            result = self.stage_script('install.sh')
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Exec=systemctl --user start burnstrip.service', self.desktop.read_text().splitlines())
        lines = self.unit.read_text().splitlines()
        self.assertIn(f'WorkingDirectory={str(self.source).replace("%", "%%")}', lines)
        self.assertIn('ExecStart=python3 -m burnstrip', lines)
        result = subprocess.run(['python3', '-m', 'burnstrip'], cwd=self.source,
                                env=self.env, capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout, 'fixture\n')

    def test_missing_entry_point_blocks_writes(self) -> None:
        (self.source / 'burnstrip/__main__.py').unlink()
        result = self.stage_script('install.sh')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('__main__.py', result.stderr)
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_stage_rejects_redirected_directories(self) -> None:
        (self.stage / 'config').symlink_to(self.home, target_is_directory=True)
        for script in ('install.sh', 'uninstall.sh'):
            result = self.stage_script(script)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('symlink', result.stderr)

    def test_uninstall_preserves_data_and_legacy_unit(self) -> None:
        self.assertEqual(self.stage_script('install.sh').returncode, 0)
        keep = [self.stage / key / 'burnstrip/sentinel' for key in ('config', 'state', 'cache', 'data')]
        keep.append(self.unit.with_name('openrouter-lens.service'))
        for path in keep:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('keep')
        for _ in range(2):
            self.assertEqual(self.stage_script('uninstall.sh').returncode, 0)
        self.assertFalse(self.unit.exists())
        self.assertFalse(self.desktop.exists())
        for path in keep:
            self.assertEqual(path.read_text(), 'keep')
