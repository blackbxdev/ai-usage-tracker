import unittest
from itertools import permutations

from ai_usage_tracker.updates.desktop_index import Asset, DesktopIndex, encode, parse
from ai_usage_tracker.updates.desktop_selection import select_update


def _index(tag: str, *, commit: str = 'a' * 40, arm_size: int = 10) -> DesktopIndex:
    prefix = f'ai-usage-tracker-{tag}-'
    assets = {
        'windows-x64': Asset(prefix + 'windows-x64.exe', 20, '1' * 64),
        'macos-x64': Asset(prefix + 'macos-x64.dmg', 30, '2' * 64),
        'macos-arm64': Asset(prefix + 'macos-arm64.dmg', arm_size, '3' * 64),
    }
    return parse(encode(DesktopIndex(tag, commit, assets)))


class DesktopSelectionTests(unittest.TestCase):
    def test_default_selects_newest_stable_for_exact_target_in_any_order(self) -> None:
        stable = _index('v10.0.0')
        for indexes in permutations((stable, _index('v9.12.0'), _index('v10.1.0-beta.1'))):
            for target, asset in stable.assets.items():
                with self.subTest(target=target, tags=[i.tag for i in indexes]):
                    result = select_update(iter(indexes), current='v9.9.0', target=target)
                    self.assertEqual(result, (stable, asset))

    def test_beta_orders_build_numbers_numerically(self) -> None:
        latest = _index('v3.0.0-beta.10')
        indexes = [latest, _index('v2.9.9'), _index('v3.0.0-beta.9')]
        result = select_update(indexes, current='v2.9.8', target='macos-x64', channel='beta')
        self.assertEqual(result, (latest, latest.assets['macos-x64']))

    def test_final_outranks_same_version_beta_on_either_channel(self) -> None:
        final = _index('v3.0.0')
        indexes = [final, _index('v3.0.0-beta.10')]
        for channel in ('stable', 'beta'):
            with self.subTest(channel=channel):
                result = select_update(indexes, current='v3.0.0-beta.9', target='windows-x64', channel=channel)
                self.assertEqual(result, (final, final.assets['windows-x64']))

    def test_opting_out_neither_rolls_back_nor_advances_beta(self) -> None:
        indexes = [_index('v2.9.9'), _index('v3.0.0-beta.10')]
        self.assertIsNone(select_update(indexes, current='v3.0.0-beta.9', target='macos-arm64'))

    def test_empty_current_or_stale_releases_give_no_offer(self) -> None:
        for tags in ((), ('v3.0.0',), ('v2.9.9', 'v3.0.0-beta.10')):
            with self.subTest(tags=tags):
                result = select_update(map(_index, tags), current='v3.0.0', target='windows-x64', channel='beta')
                self.assertIsNone(result)

    def test_invalid_request_fails_even_without_candidates(self) -> None:
        for current, target, channel in (
            ('3.0.0', 'windows-x64', 'stable'), ('v3.0.0-beta.0', 'macos-x64', 'beta'),
            ('v3.0.0', 'windows-arm64', 'stable'), ('v3.0.0', 'macos-x64', 'Beta'),
            ('v3.0.0', 'windows-x64', ''),
        ):
            with self.subTest(current=current, target=target, channel=channel), self.assertRaises(ValueError):
                select_update([], current=current, target=target, channel=channel)

    def test_identical_indexes_are_unambiguous(self) -> None:
        first = _index('v3.0.0')
        result = select_update([first, _index(first.tag)], current='v2.0.0', target='macos-arm64')
        self.assertEqual(result, (first, first.assets['macos-arm64']))

    def test_conflicting_commit_or_other_platform_invalidates_entire_set(self) -> None:
        first = _index('v3.0.0')
        for conflict in (_index(first.tag, commit='b' * 40), _index(first.tag, arm_size=11)):
            indexes = [first, _index('v4.0.0'), conflict]
            with self.subTest(commit=conflict.commit), self.assertRaises(ValueError):
                select_update(indexes, current='v2.0.0', target='windows-x64')
