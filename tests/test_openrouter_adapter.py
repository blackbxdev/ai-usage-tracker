from datetime import UTC, datetime
from decimal import Decimal
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch
from urllib.parse import parse_qs, urlsplit

from ai_usage_tracker.config import default_config
from ai_usage_tracker.contracts import Snapshot
from ai_usage_tracker.providers.openrouter import (
    ACTIVITY, OpenRouterError, OpenRouterProvider, activity_url,
)
from ai_usage_tracker.registry import Registry
from ai_usage_tracker.scheduler import Scheduler


class ProviderTests(TestCase):
    def setUp(self) -> None:
        self.https = self.enterContext(patch('http.client.HTTPSConnection'))
        self.supplier = Mock(return_value='synthetic-only')
        self.provider = OpenRouterProvider(self.supplier, clock=lambda: 123.0)
        self.settings = default_config()['providers']['openrouter']
        self.settings.update(enabled=True, credential_source='keyring')
        self.credits = b'{"data":{"total_credits":12.345,"total_usage":"2.10"}}'
        self.key = (b'{"data":{"usage":1.25,"limit":5,"limit_remaining":3.75,'
                    b'"usage_daily":0,"usage_weekly":0.3,"usage_monthly":1,"label":"private"}}')

    def respond(self, *bodies: bytes) -> list[MagicMock]:
        connections = []
        for body in bodies:
            connection = MagicMock()
            response = connection.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = body
            connections.append(connection)
        self.https.side_effect = connections
        return connections

    def test_two_bounded_authenticated_reads_and_precise_metrics(self) -> None:
        connections = self.respond(self.credits, self.key)
        self.settings['decimals'] = 3
        result = self.provider.poll(self.settings)
        self.assertIsInstance(result, Snapshot)
        self.assertEqual(result.strip.text, '$10.245')
        self.assertEqual(result.usage.total_usage, Decimal('2.10'))
        self.assertEqual(result.usage.key_usage, Decimal('1.25'))
        self.assertEqual(result.usage.fetched_at, 123.0)
        self.assertIn(ACTIVITY, result.links)
        lines = [line.text for line in result.menu]
        self.assertIn('Key remaining: $3.750 of $5.000', lines)
        self.assertIn('Key usage (UTC): today $0.000 · week $0.300 · month $1.000', lines)
        self.assertNotIn('private', repr(result))
        self.assertNotIn('synthetic-only', repr(result))
        self.supplier.assert_called_once_with('keyring')
        self.assertEqual(self.https.call_count, 2)
        for call, connection, endpoint in zip(self.https.call_args_list, connections, ('credits', 'key'), strict=True):
            self.assertEqual(call.args, ('openrouter.ai',))
            self.assertTrue(0 < call.kwargs['timeout'] <= 15)
            self.assertEqual(connection.request.call_args.args, ('GET', '/api/v1/' + endpoint))
            self.assertEqual(connection.request.call_args.kwargs['headers']['Authorization'], 'Bearer synthetic-only')
            response = connection.getresponse.return_value.__enter__.return_value
            self.assertTrue(0 < response.read.call_args.args[0] <= 1048577)
            connection.close.assert_called_once()

    def test_registry_and_disabled_default(self) -> None:
        registry = Registry()
        registry.register(self.provider)
        scheduler = Scheduler(registry, lambda work, done: done(work()))
        config = default_config()
        scheduler.configure(config)
        scheduler.tick()
        self.supplier.assert_not_called()
        self.respond(self.credits, b'{"data":{"limit":null,"limit_remaining":null}}')
        config['providers']['openrouter']['enabled'] = True
        scheduler.configure(config)
        scheduler.tick()
        self.supplier.assert_called_once_with('environment')
        lines = scheduler.views()['openrouter'].menu
        self.assertIn('Key remaining: unlimited', [line.text for line in lines])

    def test_negative_balance_and_zero_limit_are_not_missing(self) -> None:
        self.respond(b'{"data":{"total_credits":0,"total_usage":2}}',
                     b'{"data":{"limit":0,"limit_remaining":0}}')
        result = self.provider.poll(self.settings)
        self.assertEqual(result.strip.text, '$-2.00')
        self.assertIn('Key remaining: $0.00 of $0.00', [line.text for line in result.menu])

    def test_fail_closed_before_io(self) -> None:
        for options in ({}, {'enabled': False}, {'credential_source': 'other'}, {'decimals': 9999}):
            settings = self.settings | options if options else {}
            with self.subTest(options=options), self.assertRaises(OpenRouterError):
                self.provider.poll(settings)
        self.supplier.assert_not_called()
        for value in (None, '', ' ', 'a\r\nb', 'a b'):
            self.supplier.return_value = value
            with self.assertRaises(OpenRouterError):
                self.provider.poll(self.settings)
        self.https.assert_not_called()

    def test_supplier_and_transport_errors_are_private(self) -> None:
        for target in (self.supplier, self.https):
            target.side_effect = RuntimeError('sensitive detail')
            with self.assertRaises(OpenRouterError) as caught:
                self.provider.poll(self.settings)
            self.assertNotIn('sensitive', str(caught.exception))
            target.side_effect = None

    def test_redirects_and_error_bodies_are_not_followed_or_read(self) -> None:
        for status in (301, 302, 303, 307, 308, 401, 429, 500):
            self.https.reset_mock()
            connection, = self.respond(b'private')
            response = connection.getresponse.return_value.__enter__.return_value
            response.status = status
            with self.subTest(status=status), self.assertRaises(OpenRouterError):
                self.provider.poll(self.settings)
            self.assertEqual(self.https.call_count, 1)
            connection.close.assert_called_once()
            response.read.assert_not_called()

    def test_second_read_timeout_closes_both_connections(self) -> None:
        first, second = self.respond(self.credits, self.key)
        second.getresponse.side_effect = TimeoutError('private detail')
        with self.assertRaises(OpenRouterError) as caught:
            self.provider.poll(self.settings)
        self.assertNotIn('private', str(caught.exception))
        first.close.assert_called_once()
        second.close.assert_called_once()

    def test_invalid_documents_and_amounts(self) -> None:
        for body in (b'{', b'[]', b'{"data":null}', b'{"data":{}}', self.credits + b' ' * 1048577,
                     b'{"data":{"total_credits":true,"total_usage":1}}',
                     b'{"data":{"total_credits":1,"total_usage":NaN}}',
                     b'{"data":{"total_credits":1e99999,"total_usage":0}}'):
            self.respond(body, self.key)
            with self.assertRaises(OpenRouterError):
                self.provider.poll(self.settings)
        self.respond(self.credits, b'{"data":{"usage":"private"}}')
        with self.assertRaises(OpenRouterError):
            self.provider.poll(self.settings)


class ActivityTests(TestCase):
    def test_click_across_local_midnight_and_spring_forward(self) -> None:
        def query(hour: int) -> dict[str, list[str]]:
            now = datetime(2026, 3, 8, hour, tzinfo=UTC)
            url = urlsplit(activity_url('America/Edmonton', 'demo_team-1', now=now))
            self.assertEqual(url.netloc, 'openrouter.ai')
            self.assertEqual(url.path, '/workspaces/demo_team-1/activity')
            return parse_qs(url.query)

        self.assertEqual(query(6)['start_date'], ['2026-03-07T07:00:00Z'])
        self.assertEqual(query(7)['start_date'], ['2026-03-08T07:00:00Z'])
        self.assertEqual(query(7)['end_date'], ['2026-03-09T05:59:59.999Z'])

    def test_default_workspace_and_untrusted_inputs(self) -> None:
        self.assertTrue(activity_url().startswith('https://openrouter.ai/workspaces/default/activity?'))
        for workspace in ('../path', 'x?bad', 'team/other', 'sk-example'):
            with self.assertRaises(OpenRouterError):
                activity_url('UTC', workspace)
        with self.assertRaises(OpenRouterError):
            activity_url('Not/AZone')

    def test_fall_back_day_includes_repeated_hour(self) -> None:
        now = datetime(2025, 11, 2, 15, tzinfo=UTC)
        query = parse_qs(urlsplit(activity_url('America/Edmonton', now=now)).query)
        self.assertEqual(query['start_date'], ['2025-11-02T06:00:00Z'])
        self.assertEqual(query['end_date'], ['2025-11-03T06:59:59.999Z'])
