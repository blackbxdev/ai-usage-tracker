import json
import unittest
from unittest.mock import patch

from ai_usage_tracker.updates.checker import Release, UpdateError, fetch_latest
from ai_usage_tracker.updates.versions import parse
from ai_usage_tracker.version import VERSION


class VersionTests(unittest.TestCase):
    def test_numeric_order(self) -> None:
        self.assertEqual(VERSION, '2.1.1')
        self.assertEqual(parse('v' + VERSION), (2, 1, 1))
        self.assertLess(parse('v1.0.99'), parse('v' + VERSION))
        self.assertLess(parse('v2.9.99'), parse('v2.10.0'))
        self.assertLess(parse('v2.0.9'), parse('v2.0.10'))

    def test_only_canonical_stable_tags(self) -> None:
        for tag in ('1.2.3', 'v1.2', 'v01.2.3', 'v1.2.3-rc1', 'v1.2.3+build',
                    'v1.2.3\n', 'v１.2.3', 'v1.2.3/other'):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                parse(tag)


class CheckerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.https = self.enterContext(patch('http.client.HTTPSConnection'))
        self.connection = self.https.return_value
        self.response = self.connection.getresponse.return_value
        self.response.status = 200
        self.response.headers = {}
        self.payload = dict(tag_name='v2.10.0', draft=False, prerelease=False,
                            body='<b>literal</b>', html_url='https://example.invalid/')
        self.response.read.return_value = json.dumps(self.payload).encode()

    def test_fixed_request_and_release_link(self) -> None:
        release = fetch_latest()
        self.assertEqual(release, Release('v2.10.0', '<b>literal</b>',
            'https://github.com/blackbxdev/ai-usage-tracker/releases/tag/v2.10.0'))
        self.https.assert_called_once_with('api.github.com', timeout=5)
        self.connection.request.assert_called_once_with(
            'GET', '/repos/blackbxdev/ai-usage-tracker/releases/latest',
            headers={'User-Agent': 'AI Usage Tracker', 'Accept': 'application/vnd.github+json'})
        self.connection.close.assert_called_once()

    def test_current_release_without_notes(self) -> None:
        self.response.read.return_value = json.dumps(
            dict(self.payload, tag_name='v' + VERSION, body=None)).encode()
        self.assertEqual(fetch_latest().notes, '')

    def test_invalid_release(self) -> None:
        for change in ({'draft': True}, {'prerelease': True}, {'draft': 0},
                       {'tag_name': 'v1.3.0-beta'}, {'tag_name': None}, {'body': []},
                       {'body': '\ud800'}, {'body': '\x00'}):
            self.response.read.return_value = json.dumps(self.payload | change).encode()
            with self.subTest(change=change), self.assertRaises(UpdateError):
                fetch_latest()

    def test_malformed_response(self) -> None:
        for body in (b'{', b'\xff', b'[]', b'{}', b'[' * 2000):
            self.response.read.return_value = body
            with self.subTest(body=body), self.assertRaises(UpdateError):
                fetch_latest()

    def test_bounded_read(self) -> None:
        self.response.read.return_value += b' ' * (256 * 1024)
        with self.assertRaises(UpdateError):
            fetch_latest()
        self.response.read.assert_called_once_with(256 * 1024 + 1)

    def test_timeout(self) -> None:
        self.response.read.side_effect = TimeoutError
        with self.assertRaises(UpdateError) as caught:
            fetch_latest()
        self.assertEqual(caught.exception.retry_after, 0)
        self.connection.close.assert_called_once()

    def test_missing_release(self) -> None:
        self.response.status = 404
        with self.assertRaises(UpdateError):
            fetch_latest()
        self.response.read.assert_not_called()

    def test_redirect_is_never_followed(self) -> None:
        self.response.status = 302
        self.response.headers = {'Location': 'https://example.invalid/'}
        with self.assertRaises(UpdateError):
            fetch_latest()
        self.https.assert_called_once()
        self.connection.request.assert_called_once()
        self.response.read.assert_not_called()

    def test_throttling_returns_seconds(self) -> None:
        self.enterContext(patch('ai_usage_tracker.updates.checker.time.time', return_value=1000.5))
        for status, headers, expected in (
            (429, {'Retry-After': '7200'}, 7200),
            (403, {'Retry-After': '60', 'X-RateLimit-Reset': '9000'}, 8000),
            (429, {'Retry-After': 'Thu, 01 Jan 1970 02:30:00 GMT'}, 8000),
            (429, {'Retry-After': 'bad', 'X-RateLimit-Reset': 'bad'}, 0),
        ):
            self.response.status = status
            self.response.headers = headers
            with self.subTest(headers=headers), self.assertRaises(UpdateError) as caught:
                fetch_latest()
            self.assertEqual(caught.exception.retry_after, expected)
