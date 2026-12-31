import json
import unittest
from collections.abc import MutableMapping
from dataclasses import FrozenInstanceError, replace

from ai_usage_tracker.updates import desktop_index as desktop
from tools.packaging import preflight


def fixture(tag: str = 'v3.0.0') -> bytes:
    beta = '-beta.' in tag
    assets = {
        target: {'name': preflight.artifact_name(target, tag), 'size': size, 'sha256': digit * 64}
        for target, size, digit in (('windows-x64', 1, 'a'), ('macos-arm64', 2, 'b'),
                                    ('macos-x64', 512 * 1024**2, 'c'))
    }
    return canonical({'schema': 1, 'repository': 'blackbxdev/ai-usage-tracker',
                      'channel': 'beta' if beta else 'stable', 'tag': tag, 'commit': 'ab' * 20,
                      'ref': 'refs/heads/develop' if beta else 'refs/heads/main', 'assets': assets})


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode()


class DesktopIndexTests(unittest.TestCase):
    def test_round_trip_and_packaging_names(self) -> None:
        for tag in ('v3.0.0', 'v3.0.0-beta.10', 'v' + '1' * 123 + '.0.0'):
            raw = fixture(tag)
            index = desktop.parse(raw)
            self.assertEqual(index.tag, tag)
            self.assertEqual(index.commit, 'ab' * 20)
            self.assertEqual(index.name, f'ai-usage-tracker-{tag}-desktop.json')
            self.assertEqual(index.proof_name, index.name + '.sigstore.json')
            self.assertEqual(set(index.assets), set(preflight.TARGETS))
            for target in preflight.TARGETS:
                self.assertEqual(index.assets[target].name, preflight.artifact_name(target, tag))
            self.assertEqual(desktop.encode(index), raw)
            reversed_assets = dict(reversed(list(index.assets.items())))
            self.assertEqual(desktop.encode(replace(index, assets=reversed_assets)), raw)

    def test_immutable_snapshot(self) -> None:
        index = desktop.parse(fixture())
        source = dict(index.assets)
        copy = replace(index, assets=source)
        source.clear()
        self.assertEqual(copy, index)
        self.assertNotIsInstance(copy.assets, MutableMapping)
        with self.assertRaises(FrozenInstanceError):
            setattr(copy.assets['windows-x64'], 'size', 4)
        with self.assertRaises(FrozenInstanceError):
            setattr(copy, 'tag', 'v4.0.0')
        with self.assertRaises(ValueError):
            replace(index, assets=source)
        with self.assertRaises(ValueError):
            replace(index, tag='v4.0.0')

    def test_exact_keys_at_every_level(self) -> None:
        data = json.loads(fixture())
        assets = data['assets']
        for obj in (data, assets, *assets.values()):
            for key in list(obj):
                value = obj.pop(key)
                with self.subTest(missing=key), self.assertRaises(ValueError):
                    desktop.parse(canonical(data))
                obj[key] = value
                pair = canonical(key) + b':' + canonical(value)
                raw = canonical(data)
                with self.subTest(duplicate=key), self.assertRaises(ValueError):
                    desktop.parse(raw.replace(pair, pair + b',' + pair, 1))
                for wrong in (None, True, [], {}, 1.0):
                    obj[key] = wrong
                    with self.subTest(key=key, wrong=wrong), self.assertRaises(ValueError):
                        desktop.parse(canonical(data))
                obj[key] = value
            obj['url'] = 'https://example.invalid/'
            with self.assertRaises(ValueError):
                desktop.parse(canonical(data))
            del obj['url']

    def test_release_identity(self) -> None:
        for tag, channel, ref in (('v3.0.0', 'beta', 'refs/heads/develop'),
                                  ('v3.0.0-beta.1', 'stable', 'refs/heads/main')):
            data = json.loads(fixture(tag))
            for patch in ({'schema': 2}, {'repository': 'other/repo'}, {'channel': channel},
                          {'ref': ref}, {'channel': channel, 'ref': ref}, {'channel': 'preview'},
                          {'commit': 'A' * 40}, {'commit': 'z' * 40}, {'commit': 'a' * 39},
                          {'commit': 'a' * 41}):
                with self.subTest(patch=patch), self.assertRaises(ValueError):
                    desktop.parse(canonical(data | patch))

    def test_invalid_tags_even_with_matching_filenames(self) -> None:
        for tag in (b'3.0.0', b'v03.0.0', b'v3.0.0-rc.1', b'v' + b'1' * 124 + b'.0.0',
                    b'v3.0.0-beta.0', b'v3.0.0-beta.01'):
            base = 'v3.0.0-beta.1' if b'beta' in tag else 'v3.0.0'
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                desktop.parse(fixture(base).replace(base.encode(), tag))

    def test_asset_bounds_and_substitution(self) -> None:
        data = json.loads(fixture())
        assets = data['assets']
        arm = assets['macos-arm64']
        for field, values in (
            ('name', (assets['macos-x64']['name'], '../' + arm['name'], 'https://example.invalid/',
                      arm['name'].replace('v3', 'v4'), arm['name'].replace('.dmg', '.exe'))),
            ('size', (0, -1, '1', 512 * 1024**2 + 1, float('nan'), float('inf'))),
            ('sha256', ('B' * 64, 'g' * 64, 'b' * 63, 'b' * 65)),
        ):
            for value in values:
                assets['macos-arm64'] = arm | {field: value}
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    desktop.parse(canonical(data))
        assets['windows-arm64'] = arm
        del assets['macos-arm64']
        with self.assertRaises(ValueError):
            desktop.parse(canonical(data))

    def test_reject_malformed_or_noncanonical_bytes(self) -> None:
        raw = fixture()
        for invalid in (b'', b'null', b'[]', b'\xff', raw[:-1], raw + b'\n', raw + raw,
                        raw.decode().encode('utf-16'), b'\xef\xbb\xbf' + raw,
                        raw.replace(b'stable', br'\u0073table'), b'[' * 1800 + b']' * 1800,
                        json.dumps(dict(reversed(list(json.loads(raw).items()))), separators=(',', ':')).encode()):
            with self.subTest(prefix=invalid[:16]), self.assertRaises(ValueError):
                desktop.parse(invalid)

    def test_byte_limit_before_decode(self) -> None:
        with self.assertRaisesRegex(ValueError, 'length'):
            desktop.parse(fixture().ljust(4097))
        with self.assertRaisesRegex(ValueError, 'canonical'):
            desktop.parse(fixture().ljust(4096))
