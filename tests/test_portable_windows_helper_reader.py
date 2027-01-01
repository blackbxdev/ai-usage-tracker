import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools.packaging import windows_helper_reader as pilot

NSIS_ROW = b' 0  ...F..O...............  Nsis     nsis          offset=4 EF BE AD DE'
INFO = (b'\r\n7-Zip 25.01 (x64) : Copyright (c) 1999-2025 Igor Pavlov\r\n\r\n'
        b'Formats:\r\n' + NSIS_ROW + b'\r\n\r\nCodecs:\r\n')
MEMBER = b'$PLUGINSDIR\\nsis_apply.exe'
UNINSTALL = b'Path = ' + MEMBER + b'\r\nSize = 21\r\n'
INSTALL = b'Path = ' + MEMBER + b'\r\nSize = 17\r\n\r\nPath = $EXEDIR\\remove.exe\r\nSize = 90000\r\n'


class ReaderPilot(unittest.TestCase):
    def test_workflow(self) -> None:
        workflow = Path(__file__).resolve().parents[1] / '.github/workflows/windows-nsis.yml'
        text = workflow.read_text(encoding='utf-8')
        command = 'python -IB tools/packaging/windows_helper_reader.py --disposable'
        self.assertEqual(text.count(command), 1)
        self.assertIn('runs-on: windows-2025\n', text)
        self.assertIn('PILOT_HOST: ${{ runner.environment }}\n        run: ' + command, text)
        self.assertLess(text.index('choco install nsis --version=3.11'), text.index(command))
        self.assertLess(text.index(command), text.index('nsis_smoke.ps1'))

    def test_disabled_before_spawn(self) -> None:
        with patch.object(pilot, '_run') as run, patch.dict(os.environ, {}, clear=True), \
                patch.object(sys, 'argv', ['pilot', '--disposable']), self.assertRaises(pilot.Unsupported):
            pilot.main()
        run.assert_not_called()

    def test_inventory(self) -> None:
        for data in (b'', INSTALL, UNINSTALL * 2, UNINSTALL + b'\r\n' + UNINSTALL,
                     UNINSTALL + b'\r\n' + UNINSTALL.lower(), UNINSTALL.replace(b'21', b'22'),
                     UNINSTALL.replace(MEMBER, b'nested\\' + MEMBER), UNINSTALL.lower(),
                     UNINSTALL + b'Size = 21', UNINSTALL + b'Warnings = 1'):
            with self.assertRaises(pilot.Unsupported):
                pilot._listing(data, False)

    def test_tool_profile(self) -> None:
        self.assertEqual(pilot._version(b'v3.11', INFO), '25.01')
        newer = INFO.replace(b'25.01', b'26.00').replace(b'\r\n', b'\n')
        self.assertEqual(pilot._version(b'v3.11\r\n', newer), '26.00')
        with self.assertRaisesRegex(pilot.Unsupported, '^requires NSIS 3.11$'):
            pilot._version(b'v3.10', INFO)

    def test_reader_banner(self) -> None:
        for reader in (b'', INFO.replace(b'x64', b'x86'), INFO.replace(b'x64', b'arm64'),
                       INFO.replace(b'25.01', b'25x01'), INFO.replace(b'7-Zip', b'7-Zip (a)')):
            with self.assertRaisesRegex(pilot.Unsupported, '^unsupported 7-Zip x64 banner$'):
                pilot._version(b'v3.11', reader)

    def test_reader_format_table(self) -> None:
        for reader in (INFO.replace(b'Nsis', b'Zip'), INFO.replace(b'nsis', b'exe'),
                       INFO.replace(b'nsis', b'nsis2'), INFO.replace(b'Formats:', b'Libraries:'),
                       INFO.replace(b'Nsis     nsis', b'Nsis\r\nnsis'),
                       INFO.replace(NSIS_ROW, b'') + NSIS_ROW, INFO.partition(b'Codecs:')[0]):
            with self.assertRaisesRegex(pilot.Unsupported, '^unsupported 7-Zip NSIS format table$'):
                pilot._version(b'v3.11', reader)

    def test_bytes(self) -> None:
        expected = pilot.REMOVE
        for data in (pilot.SETUP, expected[:-1], expected + b'x', b'x' + expected[1:], expected * 2):
            with patch.object(pilot, '_run', side_effect=[UNINSTALL, data]), self.assertRaises(pilot.Unsupported):
                pilot._verify(Path(), setup=False)

    def test_guard_denials_before_fixture_creation(self) -> None:
        env = dict(GITHUB_ACTIONS='true', GITHUB_EVENT_NAME='pull_request', PILOT_HOST='github-hosted',
                   RUNNER_OS='Windows', RUNNER_ARCH='X64', RUNNER_TEMP=str(Path.cwd()))
        invalid = dict(GITHUB_ACTIONS='false', GITHUB_EVENT_NAME='push', PILOT_HOST='self-hosted',
                       RUNNER_OS='Linux', RUNNER_ARCH='ARM64', RUNNER_TEMP='relative')
        with patch.dict(os.environ, env, clear=True), patch.object(sys, 'platform', 'win32'), \
                patch.object(sys, 'argv', ['pilot', '--disposable']), \
                patch.object(tempfile, 'TemporaryDirectory') as fixture, patch.object(pilot, '_run') as run:
            for key, value in invalid.items():
                for bad in ('', value):
                    with patch.dict(os.environ, {key: bad}), self.assertRaisesRegex(
                            pilot.Unsupported, f'^guard failed: {key}$'):
                        pilot.main()
            for args in (['pilot'], ['pilot', '--disposable', 'other.exe']):
                with patch.object(sys, 'argv', args), self.assertRaisesRegex(
                        pilot.Unsupported, '^guard failed: disposable opt-in$'):
                    pilot.main()
            with patch.object(sys, 'platform', 'linux'), self.assertRaisesRegex(
                    pilot.Unsupported, '^guard failed: platform$'):
                pilot.main()
            fixture.assert_not_called()
            run.assert_not_called()

    def test_hosted_sequence_and_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as parent:
            env = dict(GITHUB_ACTIONS='true', GITHUB_EVENT_NAME='pull_request', PILOT_HOST='github-hosted',
                       RUNNER_OS='Windows', RUNNER_ARCH='X64', RUNNER_TEMP=parent)
            outputs = [b'v3.11', INFO, b'', INSTALL, pilot.SETUP, b'', UNINSTALL, pilot.REMOVE]
            with patch.dict(os.environ, env, clear=True), patch.object(sys, 'platform', 'win32'), \
                    patch.object(sys, 'argv', ['pilot', '--disposable']), patch('builtins.print') as log, \
                    patch.object(pilot, '_run', side_effect=outputs) as run:
                pilot.main()
                log.assert_called_once_with('NSIS reader fixtures verified: NSIS=3.11 7-Zip=25.01 setup=1 uninstaller=1')
                calls = [call.args[1] for call in run.call_args_list]
                for index, name in ((4, 'fixture.exe'), (7, 'remove.exe')):
                    self.assertEqual(calls[index], [pilot.READER, 'x', '-tNsis', '-so', '-spd', name, pilot.MEMBER])
                self.assertEqual(calls[5], [str(run.call_args.args[0] / 'fixture.exe'), '/S'])
                with patch.dict(os.environ, {'ImageOS': 'unexpected-image'}):
                    run.side_effect = outputs
                    pilot.main()
                    self.assertEqual(log.call_count, 2)
                run.side_effect = [*outputs[:-1], pilot.SETUP]
                log.reset_mock()
                with self.assertRaises(pilot.Unsupported):
                    pilot.main()
                log.assert_not_called()
            self.assertEqual(list(Path(parent).iterdir()), [])

    def test_process_bounds(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            command = [sys.executable, '-IB', '-c']
            binary = 'import sys; sys.stdout.buffer.write(bytes([0,255]))'
            self.assertEqual(pilot._run(root, [*command, binary], 2), b'\0\xff')
            for script in (binary, 'raise SystemExit(1)', 'import sys; sys.stderr.write("warning")'):
                with self.assertRaises(pilot.Unsupported):
                    pilot._run(root, [*command, script], 1)
            with patch.object(pilot, 'TIMEOUT', 0), self.assertRaisesRegex(pilot.Unsupported, 'timed out'):
                pilot._run(root, [*command, 'import time; time.sleep(5)'])
