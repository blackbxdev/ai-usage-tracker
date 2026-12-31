"""Synthetic base library directory evidence."""

import hashlib
import io
import os
from pathlib import Path
import stat
import struct
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from tools.packaging.base_library import BaseLibrary, Entry, inspect_base_library


def archive(*names: str, payload: bytes = b'opaque') -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as output:
        for name in names:
            output.writestr(zipfile.ZipInfo(name), payload)
    return buffer.getvalue()


class BaseLibraryTests(unittest.TestCase):
    def setUp(self) -> None:
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.path = Path(home.name).resolve() / 'base_library.zip'

    def inspect(self, data: bytes) -> BaseLibrary:
        self.path.write_bytes(data)
        return inspect_base_library(self.path, expected_size=len(data),
                                    expected_sha256=hashlib.sha256(data).hexdigest())

    def test_sorted_directory_without_member_access(self) -> None:
        data = archive('z.pyc', 'a/_x2.pyc', 'a/__init__.pyc')
        expected = BaseLibrary(len(data), hashlib.sha256(data).hexdigest(), 2, 1, (
            Entry('a', 'package'), Entry('a._x2', 'module'), Entry('z', 'module')))
        with patch.object(zipfile.ZipFile, 'open', side_effect=AssertionError), \
                patch.object(zipfile.ZipFile, 'read', side_effect=AssertionError):
            self.assertEqual(self.inspect(data), expected)
            self.assertEqual(self.inspect(data), expected)

    def test_requires_exact_size_and_digest(self) -> None:
        data = archive('a.pyc')
        self.path.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        for size, pin in ((len(data) + 1, digest), (len(data), '0' * 64),
                          (len(data), digest.upper()), (len(data), digest + '\n')):
            with self.subTest(size=size, pin=pin), self.assertRaises(ValueError):
                inspect_base_library(self.path, expected_size=size, expected_sha256=pin)

    def test_raw_names(self) -> None:
        for name in ('/a', '../x', 'a/./b', 'a//b', 'C:x', 'a.b', 'a-b', '0abc',
                     'class', 'é', '__init__', 'a' * 256, 'a.py', 'a/'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.inspect(archive(name if name.endswith(('.py', '/')) else name + '.pyc'))
        for replacement in (b'a\0b', b'a\\b'):
            with self.assertRaises(ValueError):
                self.inspect(archive('a/b.pyc').replace(b'a/b', replacement))

    def test_duplicates_and_namespace_collisions(self) -> None:
        with self.assertRaises(ValueError):
            self.inspect(archive('a.pyc', 'b.pyc').replace(b'b.pyc', b'a.pyc'))
        for names in (('a.pyc', 'A.pyc'), ('a.pyc', 'a/__init__.pyc'),
                      ('a/b.pyc', 'a.pyc'), ('a/x.pyc', 'A/y.pyc')):
            with self.subTest(names=names), self.assertRaises(ValueError):
                self.inspect(archive(*names))

    def test_malformed_or_unsupported_metadata(self) -> None:
        data = archive('a.pyc')
        central = data.index(b'PK\x01\x02')
        for bad in (b'', archive(), data[:-1], data + b'x', b'x' + data, data * 2,
                    data.replace(b'a.pyc', b'b.pyc', 1)):
            with self.assertRaises(ValueError):
                self.inspect(bad)
        for offset, value in ((0, 0), (6, 1), (central, 0), (central + 6, 45),
                              (central + 8, 1), (central + 10, 99), (central + 20, 0xffff),
                              (central + 30, 1), (central + 34, 1), (central + 38, 16),
                              (central + 40, stat.S_IFLNK), (central + 42, 1),
                              (-18, 1), (-16, 1), (-14, 2), (-12, 65535), (-2, 1)):
            bad_data = bytearray(data)
            struct.pack_into('<H', bad_data, offset, value)
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                self.inspect(bytes(bad_data))

    def test_archive_limit(self) -> None:
        size = 8 * 1024 * 1024
        payload = bytes(size - len(archive('a.pyc', payload=b'')))
        self.assertEqual(self.inspect(archive('a.pyc', payload=payload)).size, size)
        with self.assertRaises(ValueError):
            self.inspect(archive('a.pyc', payload=payload + b'x'))

    def test_directory_and_count_limits(self) -> None:
        # 46 fixed bytes plus 82 filename bytes per record = 256 KiB exactly.
        names = [f'm{i:077d}.pyc' for i in range(2048)]
        self.assertEqual(self.inspect(archive(*names)).module_count, 2048)
        with self.assertRaises(ValueError):
            self.inspect(archive(*names[1:], 'a' + names[0]))
        with self.assertRaises(ValueError):
            self.inspect(archive(*(f'm{i}.pyc' for i in range(2049))))

    def test_filesystem_and_diagnostics(self) -> None:
        data = archive('a.pyc')
        digest = hashlib.sha256(data).hexdigest()
        for path in (self.path, self.path.parent, Path('base_library.zip')):
            with self.assertRaises(ValueError) as caught:
                inspect_base_library(path, expected_size=len(data), expected_sha256=digest)
            self.assertNotIn(str(self.path.parent), str(caught.exception))
        self.path.write_bytes(data)
        if os.name == 'posix':
            alias = self.path.parent / 'alias'
            alias.symlink_to(self.path.parent, target_is_directory=True)
            link = self.path.parent / 'links' / self.path.name
            link.parent.mkdir()
            link.symlink_to(self.path)
            for path in (alias / self.path.name, link):
                with self.assertRaises(ValueError):
                    inspect_base_library(path, expected_size=len(data), expected_sha256=digest)
        self.path.with_suffix('.hard').hardlink_to(self.path)
        with self.assertRaises(ValueError):
            inspect_base_library(self.path, expected_size=len(data), expected_sha256=digest)

    def test_descriptor_mismatch(self) -> None:
        other = self.path.with_suffix('.other')
        other.write_bytes(archive('a.pyc'))
        with patch('os.fstat', return_value=other.stat()), self.assertRaises(ValueError):
            self.inspect(archive('a.pyc'))
