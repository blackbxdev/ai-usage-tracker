import os
import sys
import unittest
from unittest.mock import Mock, patch

from ai_usage_tracker.credentials import CredentialError, get_key, save_key


class CredentialTests(unittest.TestCase):
    def setUp(self) -> None:
        self.gi = Mock()
        self.secret = self.gi.repository.Secret
        self.service = self.secret.Service.get_sync.return_value
        self.enterContext(patch.dict(sys.modules, {'gi': self.gi, 'gi.repository.Secret': self.secret}))
        self.enterContext(patch.object(os, 'environ', {'OPENROUTER_API_KEY': 'synthetic-env'}))

    def test_environment_is_explicit_and_not_cached(self) -> None:
        self.assertEqual(get_key('environment'), 'synthetic-env')
        os.environ['OPENROUTER_API_KEY'] = 'rotated-fixture'
        self.assertEqual(get_key('environment'), 'rotated-fixture')
        self.gi.require_version.assert_not_called()

    def test_missing_environment_never_tries_keyring(self) -> None:
        os.environ.clear()
        with self.assertRaisesRegex(CredentialError, 'OPENROUTER_API_KEY'):
            get_key('environment')
        self.gi.require_version.assert_not_called()

    def test_unknown_source_does_not_select_any_backend(self) -> None:
        with self.assertRaises(CredentialError) as caught:
            get_key('untrusted-source')
        self.assertNotIn('untrusted-source', str(caught.exception))
        self.gi.require_version.assert_not_called()

    def test_manual_save_and_lookup_use_one_ai_usage_tracker_item(self) -> None:
        self.service.store_sync.return_value = True
        self.assertIsNone(save_key('manual-fixture'))
        self.service.lookup_sync.assert_not_called()
        self.assertEqual(os.environ['OPENROUTER_API_KEY'], 'synthetic-env')
        schema, attributes, collection, label, item, _ = self.service.store_sync.call_args.args
        self.assertEqual(attributes, {'provider': 'openrouter'})
        self.assertIsNone(collection)
        self.assertIn('AI Usage Tracker', label)
        self.assertNotIn('manual-fixture', label)
        self.secret.Value.new.assert_called_once_with('manual-fixture', -1, 'text/plain')
        self.assertIs(item, self.secret.Value.new.return_value)
        item.get_text.return_value = 'manual-fixture'
        self.service.lookup_sync.return_value = item
        self.assertEqual(get_key('keyring'), 'manual-fixture')
        self.service.lookup_sync.assert_called_once_with(schema, attributes, None)
        self.assertEqual(self.service.store_sync.call_count, 1)

    def test_missing_or_malformed_item_never_falls_back_to_environment(self) -> None:
        self.service.lookup_sync.return_value = None
        with self.assertRaises(CredentialError):
            get_key('keyring')
        self.service.lookup_sync.return_value = Mock()
        self.service.lookup_sync.return_value.get_text.return_value = 'invalid\nfixture'
        with self.assertRaises(CredentialError):
            get_key('keyring')
        self.service.store_sync.assert_not_called()

    def test_reject_invalid_keys_before_accessing_service(self) -> None:
        for value in ('', ' ', 'a b', 'a\n', 'a\x00b', 'é', 'x' * 1025):
            os.environ['OPENROUTER_API_KEY'] = value
            with self.assertRaises(CredentialError):
                get_key('environment')
            with self.assertRaises(CredentialError):
                save_key(value)
        self.secret.Service.get_sync.assert_not_called()

    def test_missing_optional_dependency_only_blocks_keyring(self) -> None:
        with patch.dict(sys.modules, {'gi': None}):
            self.assertEqual(get_key('environment'), 'synthetic-env')
            with self.assertRaisesRegex(CredentialError, 'libsecret'):
                get_key('keyring')
            with self.assertRaisesRegex(CredentialError, 'libsecret'):
                save_key('manual-fixture')

    def test_backend_exceptions_do_not_escape_even_as_context(self) -> None:
        self.service.lookup_sync.side_effect = RuntimeError('private-fixture')
        self.service.store_sync.side_effect = RuntimeError('private-fixture')
        for operation, argument in ((get_key, 'keyring'), (save_key, 'private-fixture')):
            with self.assertRaises(CredentialError) as caught:
                operation(argument)
            self.assertNotIn('private-fixture', str(caught.exception))
            self.assertIsNone(caught.exception.__context__)
            self.assertIsNone(caught.exception.__cause__)

    def test_declined_write_is_not_success(self) -> None:
        self.service.store_sync.return_value = False
        with self.assertRaises(CredentialError):
            save_key('manual-fixture')
