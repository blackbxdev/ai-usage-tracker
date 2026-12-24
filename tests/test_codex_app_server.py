import json
import tempfile
import unittest
from pathlib import Path
from time import monotonic

from ai_usage_tracker.config import default_config
from ai_usage_tracker.providers.codex import CodexError, CodexProvider


HANDSHAKE = '''#!/usr/bin/python3 -I
import json, os, sys, time
from pathlib import Path
Path(__file__).with_suffix('.pid').write_text(str(os.getpid()))
assert sys.argv[1:] == ['app-server', '--listen', 'stdio://']
init = json.loads(input())
assert init['method'] == 'initialize' and init['params']['clientInfo']['name'] == 'ai-usage-tracker'
print(json.dumps({'id': init['id'], 'result': {'userAgent': 'fixture'}}), flush=True)
assert json.loads(input())['method'] == 'initialized'
read = json.loads(input())
assert read['method'] == 'account/rateLimits/read' and read.get('params') is None
print(json.dumps({'method': 'fixture/notification'}), flush=True)
print('private diagnostic', file=sys.stderr)
'''


class CodexTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cli = Path(temp.name) / 'fake codex'
        self.provider = CodexProvider(executable=str(self.cli), timeout=2)
        self.settings = default_config()['providers']['codex']
        self.settings['enabled'] = True
        self.week = {'windowDurationMins': 10080, 'usedPercent': 26, 'resetsAt': 1800000000}
        self.session = {'windowDurationMins': 300, 'usedPercent': 100}

    def script(self, body: str) -> None:
        self.cli.write_text(HANDSHAKE + body)
        self.cli.chmod(0o700)

    def reply(self, **result: object) -> None:
        self.script(f"print(json.dumps({{'id': read['id'], 'result': json.loads({json.dumps(result)!r})}}))")

    def test_opt_in_required_before_spawn(self) -> None:
        self.script('raise SystemExit')
        self.assertEqual(self.provider.provider_id, 'codex')
        self.assertEqual(self.provider.placeholder.text, '--%')
        for settings in ({}, {'enabled': False}, {'enabled': 1}, {'credential_source': 'other'}):
            with self.assertRaises(CodexError):
                self.provider.poll({**self.settings, **settings} if settings else {})
        self.assertFalse(self.cli.with_suffix('.pid').exists())

    def test_weekly_first_with_whole_credits_and_resets(self) -> None:
        self.reply(rateLimits={'primary': self.week, 'secondary': self.session,
                               'credits': {'balance': '1234.8'}},
                   rateLimitResetCredits={'availableCount': 2}, accountId='private')
        snapshot = self.provider.poll(self.settings)
        self.assertEqual(snapshot.strip.text, '74%')
        self.assertIn('weekly', snapshot.strip.description)
        lines = [line.text for line in snapshot.menu]
        self.assertIn('Session (5h): 0% remaining', lines)
        self.assertIn('Banked reset credits: 2', lines)
        self.assertEqual(snapshot.banked_resets, 2)
        self.assertEqual(snapshot.balance, '1,235')
        self.assertIn('Codex credits: 1,235 (not USD)', lines)
        self.assertTrue(any(line.startswith('Resets: ') for line in lines))
        self.assertNotIn('private', repr(snapshot))

    def test_optional_balance_is_separate_from_allowance_and_resets(self) -> None:
        for raw, expected in [({'balance': '0.00'}, '0'), ({'balance': '42.21'}, '42'),
                              ({'unlimited': True, 'balance': '0'}, 'unlimited'),
                              ({'balance': '1e20'}, None), ({'balance': '-1'}, None),
                              ({'balance': True}, None), (None, None)]:
            with self.subTest(raw=raw):
                self.reply(rateLimits={'primary': self.week, 'credits': raw})
                sample = self.provider.poll(self.settings)
                self.assertEqual(sample.balance, expected)
                self.assertIsNone(sample.banked_resets)
                self.assertEqual(sample.strip.text, '74%')

    def test_only_bounded_integer_reset_counts_are_available(self) -> None:
        for raw in (True, False, -1, 2**63, 1.5, '3', None, {}, []):
            with self.subTest(raw=raw):
                self.reply(rateLimits={'primary': self.week, 'credits': {'balance': '99'}},
                           rateLimitResetCredits={'availableCount': raw})
                sample = self.provider.poll(self.settings)
                self.assertIsNone(sample.banked_resets)
                self.assertEqual(sample.strip.text, '74%')

    def test_session_from_codex_bucket_with_hidden_credits(self) -> None:
        self.reply(rateLimits={'primary': self.week}, rateLimitsByLimitId={
            'codex': {'secondary': self.session, 'credits': {'balance': '500'}}})
        self.settings.update(metric='session', decimals=2, show_credits=False)
        snapshot = self.provider.poll(self.settings)
        self.assertEqual(snapshot.strip.text, '0.00%')
        self.assertIn('session', snapshot.strip.description)
        self.assertNotIn('500', repr(snapshot))

    def test_no_guess_for_missing_week_or_invalid_percentage(self) -> None:
        for window in (self.session, {'usedPercent': 9}, dict(self.week, usedPercent=True),
                       dict(self.week, usedPercent=-1), dict(self.week, usedPercent=101)):
            self.reply(rateLimits={'primary': window})
            with self.assertRaises(CodexError):
                self.provider.poll(self.settings)

    def test_optional_data_absent(self) -> None:
        self.reply(rateLimits={'secondary': self.week, 'primary': None, 'credits': None})
        self.assertEqual(self.provider.poll(self.settings).strip.text, '74%')

    def test_rejected_initialize_sends_no_followup(self) -> None:
        self.cli.write_text('''#!/usr/bin/python3 -I
import json, sys
from pathlib import Path
request = json.loads(input())
print(json.dumps({'id': request['id'], 'error': {'message': 'private'}}), flush=True)
if sys.stdin.readline():
    Path(__file__).with_suffix('.extra').touch()
''')
        self.cli.chmod(0o700)
        with self.assertRaises(CodexError):
            self.provider.poll(self.settings)
        self.assertFalse(self.cli.with_suffix('.extra').exists())

    def test_parent_test_flag_is_not_forwarded(self) -> None:
        result = {'rateLimits': {'primary': self.week}}
        self.script("assert 'AI_USAGE_TRACKER_TEST_XVFB' not in os.environ\n"
                    f"print(json.dumps({{'id': read['id'], 'result': {result!r}}}))")
        self.assertEqual(self.provider.poll(self.settings).strip.text, '74%')

    def test_missing_cli(self) -> None:
        with self.assertRaises(CodexError):
            self.provider.poll(self.settings)

    def test_bad_frames_are_private(self) -> None:
        for body in ("print('private')", "print(json.dumps({'id': read['id'], 'error': 'private'}))",
                     "print(json.dumps({'id': 99, 'result': {}}))", 'raise SystemExit(1)'):
            self.script(body)
            with self.assertRaises(CodexError) as caught:
                self.provider.poll(self.settings)
            self.assertNotIn('private', str(caught.exception))

    def test_oversized_valid_frame_rejected(self) -> None:
        self.reply(rateLimits={'primary': self.week}, padding='x' * 300000)
        with self.assertRaises(CodexError):
            self.provider.poll(self.settings)

    def test_partial_frame_timeout_reaps_child(self) -> None:
        self.script("print('{', end='', flush=True); time.sleep(10)")
        start = monotonic()
        with self.assertRaises(CodexError):
            CodexProvider(executable=str(self.cli), timeout=0.5).poll(self.settings)
        self.assertLess(monotonic() - start, 3)
        pid = int(self.cli.with_suffix('.pid').read_text())
        self.assertFalse(Path(f'/proc/{pid}').exists())
