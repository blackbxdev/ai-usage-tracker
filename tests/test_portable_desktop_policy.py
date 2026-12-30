import unittest
from dataclasses import FrozenInstanceError

from ai_usage_tracker.updates.desktop_policy import required_claims

SHA = '0123456789abcdefabcd' * 2
CHANNELS = (('stable', 'v3.0.0'), ('beta', 'v3.0.0-beta.12'))


class DesktopPolicyTests(unittest.TestCase):
    def test_stable_requires_main_dispatch(self) -> None:
        claims = required_claims('stable', 'v3.0.0', SHA)
        self.assertEqual(claims.channel, 'stable')
        self.assertEqual(claims.tag, 'v3.0.0')
        self.assertEqual(claims.commit, SHA)
        self.assertEqual(claims.issuer, 'https://token.actions.githubusercontent.com')
        self.assertEqual(claims.repository, 'blackbxdev/ai-usage-tracker')
        self.assertEqual(claims.identity, 'https://github.com/blackbxdev/ai-usage-tracker/'
                         '.github/workflows/release.yml@refs/heads/main')
        self.assertEqual(claims.ref, 'refs/heads/main')
        self.assertEqual(claims.trigger, 'workflow_dispatch')

    def test_beta_requires_develop_push(self) -> None:
        claims = required_claims('beta', 'v3.0.0-beta.12', 'f' * 40)
        self.assertEqual(claims.channel, 'beta')
        self.assertEqual(claims.tag, 'v3.0.0-beta.12')
        self.assertEqual(claims.commit, 'f' * 40)
        self.assertEqual(claims.issuer, 'https://token.actions.githubusercontent.com')
        self.assertEqual(claims.repository, 'blackbxdev/ai-usage-tracker')
        self.assertEqual(claims.identity, 'https://github.com/blackbxdev/ai-usage-tracker/'
                         '.github/workflows/beta.yml@refs/heads/develop')
        self.assertEqual(claims.ref, 'refs/heads/develop')
        self.assertEqual(claims.trigger, 'push')

    def test_claims_are_immutable(self) -> None:
        claims = required_claims('stable', 'v3.0.0', SHA)
        with self.assertRaises(FrozenInstanceError):
            setattr(claims, 'commit', '0' * 40)

    def test_channel_must_be_exact_and_match_tag(self) -> None:
        for channel, tag in CHANNELS:
            for wrong in ('', 'preview', channel.upper(), ' ' + channel, channel + '\n',
                          'beta' if channel == 'stable' else 'stable'):
                with self.subTest(channel=wrong, tag=tag), self.assertRaises(ValueError):
                    required_claims(wrong, tag, SHA)

    def test_invalid_tags(self) -> None:
        for channel, suffix in (('stable', ''), ('beta', '-beta.1')):
            for base in ('', '3.0.0', 'v3.0', 'v03.0.0', 'v3.00.0', 'v3.0.01', ' v3.0.0'):
                with self.subTest(base=base, channel=channel), self.assertRaises(ValueError):
                    required_claims(channel, base + suffix, SHA)
            with self.assertRaises(ValueError):
                required_claims(channel, 'v3.0.0' + suffix + '\n', SHA)

    def test_invalid_beta_numbers(self) -> None:
        for number in ('', '0', '01', '-1', '+1', ' 1', '１', '1.2', '1-beta.2'):
            with self.subTest(number=number), self.assertRaises(ValueError):
                required_claims('beta', 'v3.0.0-beta.' + number, SHA)

    def test_tag_length_limit(self) -> None:
        for channel, prefix in (('stable', 'v3.0.'), ('beta', 'v3.0.0-beta.')):
            tag = prefix.ljust(128, '1')
            self.assertEqual(required_claims(channel, tag, SHA).tag, tag)
            with self.assertRaises(ValueError):
                required_claims(channel, tag + '1', SHA)

    def test_full_lowercase_commit_required_for_both_channels(self) -> None:
        for channel, tag in CHANNELS:
            for commit in ('', SHA[:-1], SHA + 'a', SHA.upper(), 'g' + SHA[1:], ' ' + SHA, SHA + '\n'):
                with self.subTest(channel=channel, commit=commit), self.assertRaises(ValueError):
                    required_claims(channel, tag, commit)

    def test_non_string_inputs(self) -> None:
        for value in (None, True, 1, b'stable', []):
            with self.subTest(value=value):
                self.assertRaises(ValueError, required_claims, value, 'v3.0.0', SHA)
                self.assertRaises(ValueError, required_claims, 'stable', value, SHA)
                self.assertRaises(ValueError, required_claims, 'stable', 'v3.0.0', value)
