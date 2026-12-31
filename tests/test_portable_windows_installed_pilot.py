import sys
import unittest
from pathlib import Path
from typing import Final
from unittest.mock import patch

from tools.packaging import windows_installed_launch

ROOT: Final = Path(__file__).resolve().parents[1]
SMOKE: Final = (ROOT / 'tools/packaging/nsis_smoke.ps1').read_text(encoding='utf-8')


class InstalledPilot(unittest.TestCase):
    def test_explicit_hosted_pr_opt_in_before_build(self) -> None:
        workflow = (ROOT / '.github/workflows/windows-nsis.yml').read_text(encoding='utf-8')
        self.assertIn('runs-on: windows-2025', workflow)
        self.assertIn('RUNNER_ENVIRONMENT: ${{ runner.environment }}', workflow)
        self.assertIn('DESKTOP_INVENTORY: ${{ runner.temp }}/inventory.json', workflow)
        self.assertIn('run: ./tools/packaging/nsis_smoke.ps1 -DisposablePilot', workflow)
        gate = SMOKE.split('$version =', 1)[0]
        self.assertTrue(gate.startswith('param([switch]$DisposablePilot)'))
        for condition in ('!$DisposablePilot', '!$IsWindows', "$env:GITHUB_ACTIONS -cne 'true'",
                          "$env:GITHUB_EVENT_NAME -cne 'pull_request'", "$env:RUNNER_OS -cne 'Windows'",
                          "$env:RUNNER_ARCH -cne 'X64'", "$env:RUNNER_ENVIRONMENT -cne 'github-hosted'"):
            self.assertIn(condition, gate)
        self.assertIn('throw ', gate)

    def test_first_install_only_and_nonzero_stops_before_marker(self) -> None:
        before, _, pilot = SMOKE.partition('\nInvoke-Setup $setup $true\nCheck-Desktop\n')
        self.assertIn('Not a fresh profile', before)
        self.assertIn('Bad uninstaller digest', before)
        pilot = pilot.split('Invoke-Setup $remove $true', 1)[0]
        self.assertEqual(SMOKE.count('windows_installed_launch.launch('), 1)
        self.assertIn('windows_installed_launch.launch(', pilot)
        self.assertIn('python -IB -c $pilot $root "v$version"\nif ($LASTEXITCODE) { throw ', pilot)
        self.assertLess(pilot.index('$LASTEXITCODE'), pilot.index('Check-Desktop'))
        self.assertLess(pilot.index('Check-Desktop'), pilot.index('WINDOWS_INSTALLED_PILOT_OK'))

    def test_bridge_passes_installed_path_and_build_tag_once(self) -> None:
        code = SMOKE.split("$pilot = @'\n", 1)[1].split("\n'@", 1)[0]
        root = Path('Synthetic User/Programs/AI Usage Tracker')
        with (patch.object(sys, 'argv', ['-c', str(root), 'v3.0.0']), patch.object(sys, 'path', sys.path.copy()),
              patch.object(windows_installed_launch, 'launch', return_value=None) as launch):
            exec(code, {})
            launch.assert_called_once_with(root, 'v3.0.0', disposable=True)

    def test_bridge_propagates_postcheck_failure(self) -> None:
        code = SMOKE.split("$pilot = @'\n", 1)[1].split("\n'@", 1)[0]
        with (patch.object(sys, 'argv', ['-c', 'synthetic', 'v3.0.0']), patch.object(sys, 'path', sys.path.copy()),
              patch.object(windows_installed_launch, 'launch', side_effect=RuntimeError('postcheck')),
              self.assertRaisesRegex(RuntimeError, 'postcheck')):
            exec(code, {})
