"""Integration workflow contracts, without a YAML dependency on portable runners."""
import io
import os
import plistlib
import re
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path
from typing import Final
from unittest.mock import patch


WORKFLOWS: Final = ('cross-platform', 'desktop-smoke', 'desktop-freeze', 'macos-dmg', 'windows-nsis')


def workflow(name: str) -> str:
    return Path(f'.github/workflows/{name}.yml').read_text(encoding='utf-8')


class ArmCI(unittest.TestCase):
    def test_integration_coverage(self) -> None:
        for name in WORKFLOWS:
            text = workflow(name)
            self.assertIn('  pull_request:\n    branches: [integration/v3-cross-platform]', text)
            self.assertEqual('  push:' in text, name in ('cross-platform', 'desktop-smoke'))
        for name, script in [('cross-platform', 'portable'), ('desktop-smoke', 'desktop')]:
            text = workflow(name)
            self.assertIn('  push:\n    branches: [integration/v3-cross-platform]', text)
            self.assertIn('event:\n          - ${{ github.event_name }}', text)
            self.assertIn('exclude:\n          - os: macos-15\n            event: pull_request\n', text)
            self.assertNotIn('include:', text)
            self.assertIn('runs-on: ${{ matrix.os }}', text)
            self.assertIn('architecture: ${{ env.ARCH }}', text)
            runners = re.findall(r'^          - ([\w.-]+)$', text, re.M)
            expected = ['windows-2025', 'macos-15', 'macos-15-intel']
            self.assertCountEqual(runners, expected + (['ubuntu-24.04'] if script == 'portable' else []))
            self.assertIn("ARCH: ${{ matrix.os == 'macos-15' && 'arm64' || 'x64' }}", text)
            self.assertIn(f'tools/ci/{script}.py ${{{{ env.ARCH }}}}', text)
        self.assertIn('uses: ./.github/workflows/offline.yml', workflow('cross-platform'))
        self.assertEqual(re.findall(r'- os: (.*)', workflow('desktop-freeze')), ['windows-2025', 'macos-15-intel'])
        self.assertIn('runs-on: windows-2025', workflow('windows-nsis'))
        dmg = workflow('macos-dmg')
        self.assertEqual(re.findall(r'- os: (.*)', dmg), ['macos-15', 'macos-15-intel'])
        self.assertIn('- os: macos-15\n            arch: arm64\n            target: macos-arm64', dmg)

    def test_only_superseded_pr_runs_cancel(self) -> None:
        names = set()
        for name in WORKFLOWS:
            text = workflow(name)
            names.add(text.splitlines()[0])
            self.assertIn('concurrency:\n  group: ${{ github.workflow }}-${{ github.event_name }}-'
                          '${{ github.event.pull_request.number || github.run_id }}\n'
                          "  cancel-in-progress: ${{ github.event_name == 'pull_request' }}", text)
        self.assertEqual(len(names), len(WORKFLOWS))

    def test_arm_stages_fail_closed_in_order(self) -> None:
        text = workflow('macos-dmg')
        self.assertIn("timeout-minutes: ${{ matrix.arch == 'arm64' && 75 || 20 }}", text)
        self.assertIn('fetch-depth: 0', text)
        self.assertIn('PR_BASE: ${{ github.event.pull_request.base.sha }}', text)
        self.assertIn('PUSH_BEFORE: ${{ github.event.before }}', text)
        self.assertNotRegex(text, r'continue-on-error|always\(|failure\(|\|\| true|set \+e')
        self.assertEqual(re.findall(r'^ +if: (.*)', text.split('    steps:', 1)[1], re.M),
                         ["matrix.arch == 'arm64'"] * 3)
        steps = text.split('\n      - ')[1:]
        stages = [s for s in steps if s.startswith('name:')]
        for stage, script, minutes in zip(stages, ('portable.py arm64', 'desktop.py arm64',
                                                   'smoke.py macos-arm64', 'dmg.py'), (10, 10, 20, 20), strict=True):
            self.assertIn(script, stage)
            self.assertIn(f'timeout-minutes: {minutes}\n', stage)
            self.assertIn('set -eu\n', stage)
            self.assertEqual("if: matrix.arch == 'arm64'" in stage, script != 'dmg.py')
        self.assertLess(text.index('portable.py'), text.index('pip install'))
        self.assertLess(text.index('smoke.py'), text.index('--report'))
        self.assertLess(text.index('--report'), text.index('dmg.py'))

    def test_smoke_installs_cannot_satisfy_report_dependencies(self) -> None:
        text = workflow('macos-dmg')
        self.assertNotRegex(text, r'GITHUB_(PATH|ENV)|activate|--system-site-packages')
        steps = text.split('\n      - ')
        for script, requirements in [('ci/desktop.py arm64', 'ci/desktop.txt'),
                                     ('packaging/smoke.py macos-arm64', 'packaging/requirements-freeze.txt')]:
            step, = (block for block in steps if script in block)
            self.assertIn('HOME=$(mktemp -d', step)
            self.assertIn('TMPDIR="$HOME/tmp"', step)
            self.assertIn('PYINSTALLER_CONFIG_DIR="$HOME/pyinstaller"', step)
            self.assertIn('python -I -m venv "$HOME/venv"', step)
            self.assertIn('"$HOME/venv/bin/python" -I -m pip install --only-binary=:all: --no-input -r tools/'
                          + requirements, step)
            self.assertIn('"$HOME/venv/bin/python" -IB tools/' + script, step)
            self.assertNotIn('--report', step)


class DmgDiagnostics(unittest.TestCase):
    def setUp(self) -> None:
        stage, = (s for s in workflow('macos-dmg').split('\n      - ') if 'tools/packaging/dmg.py' in s)
        self.script = textwrap.dedent(stage.split('run: |\n')[1])
        self.assertIn("<<'PY'", self.script)

    def test_only_aggregate_values_or_unavailable(self) -> None:
        probe = self.script.split("<<'PY'", 1)[1].split('\n', 1)[1].split('\nPY\n')[0]
        disk = b'Filesystem blocks used available capacity mounted\n/private 100 58 42 58% /private\n'
        images = plistlib.dumps({'images': [{'image-path': '/private'}, {}]})
        for outputs, free, count in [([disk, images], '42', '2'),
                                     ([disk, b'private'], '42', 'unavailable'),
                                     ([b'private', images], 'unavailable', '2'),
                                     ([FileNotFoundError, subprocess.TimeoutExpired('private', 3)],
                                      'unavailable', 'unavailable')]:
            with self.subTest(free=free, count=count):
                with patch('subprocess.check_output', side_effect=outputs) as calls, \
                        patch('sys.stdout', new_callable=io.StringIO) as out, \
                        patch('sys.stderr', new_callable=io.StringIO) as err:
                    exec(probe, {'__name__': '__main__'})
                self.assertEqual(out.getvalue(), f'free_kib={free} attached_images={count}\n')
                self.assertEqual(err.getvalue(), '')
                self.assertEqual([call.args[0] for call in calls.call_args_list], [
                    ('/bin/df', '-Pk', os.environ['HOME']), ('/usr/bin/hdiutil', 'info', '-plist')])
                for call in calls.call_args_list:
                    self.assertEqual(call.kwargs['timeout'], 3)
                    self.assertEqual(call.kwargs['stderr'], subprocess.DEVNULL)

    if os.name == 'posix':
        def test_stage_preserves_command_status_when_probe_fails(self) -> None:
            shell = '''
python() {
  case "$2" in
    tools/packaging/dmg.py) echo build; return "$build" ;;
    tools/packaging/package_evidence.py) echo evidence; return "$evidence" ;;
    *) echo private >&2; return 91 ;;
  esac
}
'''
            unavailable = 'free_kib=unavailable attached_images=unavailable\n'
            for arch, build, evidence, expected in [
                ('arm64', 0, 0, unavailable + 'build\nevidence\n'),
                ('arm64', 37, 0, unavailable + 'build\n' + unavailable),
                ('arm64', 0, 43, unavailable + 'build\nevidence\n' + unavailable),
                ('x64', 37, 0, 'build\n'),
            ]:
                script = self.script.replace('${{ matrix.arch }}', arch).replace('${{ matrix.target }}', f'macos-{arch}')
                env = {'PATH': '/usr/bin:/bin', 'RUNNER_TEMP': self.enterContext(tempfile.TemporaryDirectory()),
                       'build': str(build), 'evidence': str(evidence)}
                result = subprocess.run(['bash', '-ec', shell + script], capture_output=True, text=True,
                                        env=env, timeout=10)
                self.assertEqual(result.returncode, build or evidence)
                self.assertEqual(result.stdout, expected)
                self.assertEqual(result.stderr, '')
