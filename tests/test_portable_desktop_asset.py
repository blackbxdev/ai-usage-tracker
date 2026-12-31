import hashlib
import unittest
from io import BytesIO
from unittest.mock import Mock, call

from ai_usage_tracker.updates.desktop_asset import DesktopAssetError, verify_asset


class DesktopAssetTests(unittest.TestCase):
    def test_binary_from_current_position_leaves_stream_open(self) -> None:
        with BytesIO(b'prefix\xff') as stream:
            stream.read(6)
            verify_asset(stream, 1, hashlib.sha256(b'\xff').hexdigest())
            self.assertEqual(stream.tell(), 7)

    def test_bounded_reads_and_short_chunks(self) -> None:
        block = bytes(range(256)) * 256
        parts = [b'\x00', block, b'ab', b'c']
        data = b''.join(parts)
        stream = Mock(spec=['read'])
        stream.read.side_effect = [*parts, b'']
        verify_asset(stream, len(data), hashlib.sha256(data).hexdigest())
        self.assertEqual(stream.read.call_args_list, [call(65536), call(65536), call(3), call(1), call(1)])

    def test_maximum_size_reaches_reader(self) -> None:
        stream = Mock(spec=['read'])
        stream.read.side_effect = OSError()
        with self.assertRaises(OSError):
            verify_asset(stream, 512 * 1024**2, '0' * 64)
        stream.read.assert_called_once_with(65536)

    def test_invalid_expectations_never_read(self) -> None:
        stream = Mock(spec=['read'])
        for size in (True, False, 0, -1, 512 * 1024**2 + 1, 1.0, '1', None):
            with self.subTest(size=size), self.assertRaises(DesktopAssetError):
                verify_asset(stream, size, '0' * 64)
        for digest in (None, b'a' * 64, 'a' * 63, 'a' * 65, 'A' * 64, 'g' * 64, '０' * 64, 'a' * 64 + '\n'):
            with self.subTest(digest=digest), self.assertRaises(DesktopAssetError):
                verify_asset(stream, 1, digest)
        stream.read.assert_not_called()

    def test_invalid_read_results_including_eof_probe(self) -> None:
        for result in (None, '', 0, bytearray(), bytearray(b'x'), memoryview(b'x'), b'xx'):
            for prefix in ([], [b'x']):
                stream = Mock(spec=['read'])
                stream.read.side_effect = [*prefix, result, b'']
                with self.subTest(result=result, prefix=prefix), self.assertRaises(DesktopAssetError):
                    verify_asset(stream, 1, hashlib.sha256(b'x').hexdigest())
                self.assertEqual(stream.read.call_count, len(prefix) + 1)

    def test_read_error_during_content_or_eof_probe(self) -> None:
        for size in (1, 2):
            stream = Mock(spec=['read'])
            stream.read.side_effect = [b'x', OSError()]
            with self.subTest(size=size), self.assertRaises(OSError):
                verify_asset(stream, size, hashlib.sha256(b'x').hexdigest())

    def test_truncation_even_when_prefix_digest_matches(self) -> None:
        for data in (b'', b'a'):
            with self.subTest(data=data), self.assertRaises(DesktopAssetError):
                verify_asset(BytesIO(data), 2, hashlib.sha256(data).hexdigest())

    def test_equal_length_wrong_content(self) -> None:
        with self.assertRaises(DesktopAssetError):
            verify_asset(BytesIO(b'abd'), 3, hashlib.sha256(b'abc').hexdigest())

    def test_trailing_data_consumes_only_one_extra_byte(self) -> None:
        with BytesIO(b'abc\x00rest') as stream:
            with self.assertRaises(DesktopAssetError):
                verify_asset(stream, 3, hashlib.sha256(b'abc').hexdigest())
            self.assertEqual(stream.read(), b'rest')
