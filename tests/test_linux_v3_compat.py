"""Current Linux updater against simulated v2 installs, not historical bootstrap binaries."""

import ast
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from typing import Final
from unittest.mock import call, patch

from ai_usage_tracker.updates import download, helper, keyless, manage, release, verification
from ai_usage_tracker.updates.transaction import Health
from ai_usage_tracker.updates.versions import order
from tests.test_keyless import Panel

OLD: Final = ('v2.2.0', 'v2.3.0')
TARGET: Final = 'v3.0.0'
NAME: Final = 'ai-usage-tracker-v3.0.0.tar'
SOURCE: Final = Path(__file__).resolve().parents[1]


def candidate() -> bytes:
    # Mirror release.source_files without requiring Git metadata or a release tag.
    paths = [SOURCE / name for name in ('LICENSE', 'NOTICE', 'docs/UPDATES.md',
                                        'assets/ai-usage-tracker.png')]
    for folder in ('ai_usage_tracker', 'assets/providers'):
        paths.extend(p for p in (SOURCE / folder).rglob('*')
                     if p.is_file() and '__pycache__' not in p.parts and not p.is_symlink())
    files = {str(p.relative_to(SOURCE)): p.read_bytes() for p in paths}
    files['ai_usage_tracker/version.py'] = b"VERSION = '3.0.0'\n"
    return release.archive(files)


class LinuxCompatibility(unittest.TestCase):
    def setUp(self) -> None:
        self.tar = candidate()
        self.manifest = release.manifest_bytes(TARGET, self.tar)
        self.assets = {NAME: self.tar, NAME + '.json': self.manifest,
                       NAME + '.sigstore.json': b'synthetic proof'}
        self.fetch = self.enterContext(patch.object(download, 'fetch',
                                      side_effect=lambda name, limit: self.assets[name]))
        self.verify = self.enterContext(patch.object(keyless, 'verify', return_value=None))

    def managed(self, tag: str) -> Path:
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / 'config'),
                                     XDG_STATE_HOME=str(home / 'state')))
        root = home / '.local/share/ai-usage-tracker-managed'
        root.mkdir(mode=0o700, parents=True)
        old = root / 'releases' / tag
        old.parent.mkdir(0o700)
        old.mkdir(0o700)
        package = old / 'ai_usage_tracker'
        package.mkdir(0o700)
        for module in ('__init__.py', '__main__.py'):
            manage.replace(package / module, (SOURCE / 'ai_usage_tracker' / module).read_bytes())
        manage.replace(package / 'version.py', f"VERSION = '{tag[1:]}'\n".encode())
        helper.seal(old)
        (root / 'current').symlink_to('releases/' + tag)
        manage.replace(root / 'policy', keyless.POLICY)
        self.enterContext(patch.object(helper, 'TAG', tag))
        self.enterContext(patch.object(verification, 'VERSION', tag[1:]))
        return root

    def test_stable_wire_format(self) -> None:
        self.managed(OLD[1])
        expected = dict(repository='blackbxdev/ai-usage-tracker', artifact=NAME, tag=TARGET,
                        size=len(self.tar), sha256=hashlib.sha256(self.tar).hexdigest())
        self.assertEqual(self.manifest, json.dumps(expected, sort_keys=True, separators=(',', ':')).encode())
        self.assertLessEqual(len(self.tar), 32 * 1024 * 1024)
        self.assertLessEqual(len(self.manifest), 4096)
        with download.bundle(TARGET, keyless.POLICY).stream as stream:
            self.assertEqual(stream.read(), self.tar)
        self.assertEqual(self.fetch.call_args_list, [call(NAME + '.json', 4096),
                                                    call(NAME + '.sigstore.json', 65536),
                                                    call(NAME, len(self.tar))])
        self.verify.assert_called_with(self.manifest, b'synthetic proof')

    def test_linux_entry_points_do_not_import_qt(self) -> None:
        with tarfile.open(fileobj=io.BytesIO(self.tar), mode='r:') as archive:
            for module in ('__main__', 'app', 'desktop', 'updates/helper', 'updates/probe'):
                name = f'ai_usage_tracker/{module}.py'
                source = archive.extractfile(name)
                assert source is not None
                with source:
                    tree = ast.parse(source.read(), filename=name)
                for node in ast.walk(tree):
                    if isinstance(node, (ast.Import, ast.ImportFrom)):
                        imports = [alias.name for alias in node.names]
                        if isinstance(node, ast.ImportFrom) and node.module:
                            imports.append(node.module)
                        for path in imports:
                            self.assertNotRegex(path, r'(^|\.)(PySide6|shiboken6|qtapp)(\.|$)', name)

    def test_only_confirmed_newer_tag_can_stage(self) -> None:
        for tag in OLD:
            with self.subTest(tag=tag):
                root = self.managed(tag)
                self.assertLess(order(tag), order(TARGET))
                panel = Panel(root)
                self.assertEqual(helper.execute(root, panel, None).outcome, 'cancelled')
                for stale in (tag, 'v2.1.0'):
                    self.assertEqual(helper.execute(root, panel, stale).outcome, 'manual')
                self.fetch.assert_not_called()
                self.assertFalse((root / 'stopped').exists())

    def test_changed_offer_rejected_before_tar(self) -> None:
        root = self.managed(OLD[0])
        self.assets[NAME + '.json'] = release.manifest_bytes('v3.0.1', self.tar)
        result = helper.execute(root, Panel(root), TARGET)
        self.assertEqual(result.outcome, 'manual')
        self.assertEqual(self.fetch.call_count, 2)
        self.assertFalse((root / 'releases' / TARGET).exists())
        self.assertFalse((root / 'stopped').exists())
        self.assertEqual(helper.before_start(root).name, OLD[0])

    def check_restart(self, old: str, *, responsive: bool) -> None:
        root = self.managed(old)
        home = Path.home()
        data = {home / 'config/ai-usage-tracker/config.json': b'{"updates":{"automatic":false}}',
                home / 'state/ai-usage-tracker/analytics.json': b'[{"time":123}]',
                home / 'config/ai-usage-tracker/icons/codex.png': b'custom icon'}
        for path, content in data.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        starts: list[str] = []

        def start(timeout: float) -> Health:
            # Exercise supervised selection under the transaction lock. No site packages (Qt),
            # GTK display, real systemd or provider calls are needed for the version probe.
            selected = helper.before_start(root)
            starts.append(selected.name)
            output = subprocess.check_output(
                [sys.executable, '-ESB', '-m', 'ai_usage_tracker', '--version'],
                cwd=selected, timeout=timeout, text=True)
            self.assertEqual(output.strip(), 'AI Usage Tracker ' + selected.name[1:])
            return Health(selected.name, responsive or selected.name == old)

        with patch.object(Panel, 'start', side_effect=start):
            result = helper.execute(root, Panel(root), TARGET)

        self.assertEqual(result.outcome, 'installed' if responsive else 'rolled_back')
        self.assertEqual(starts, [TARGET] if responsive else [TARGET, old])
        self.assertEqual(helper.before_start(root), root / 'releases' / starts[-1])
        self.assertEqual(helper.rebuild(root / 'releases' / TARGET), self.tar)
        self.assertTrue(helper.UserService(root).clean(root / 'releases' / old, old))
        phases = [line.split()[3] for line in (root / 'transaction.log').read_text().splitlines()]
        self.assertEqual(phases, ['pending', 'installed'] if responsive else
                         ['pending', 'restoring', 'rolled_back'])
        for path, content in data.items():
            self.assertEqual(path.read_bytes(), content)

    def test_select_v3(self) -> None:
        for old in OLD:
            with self.subTest(old=old):
                self.check_restart(old, responsive=True)

    def test_unresponsive_v3_restores_previous_once(self) -> None:
        for old in OLD:
            with self.subTest(old=old):
                self.check_restart(old, responsive=False)
