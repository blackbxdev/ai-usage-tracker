import hashlib
import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.packaging import inventory, nsis
from tools.packaging.preflight import PreflightError, artifact_name


DLL = f'python{sys.version_info.major}{sys.version_info.minor}.dll'
TAG = 'v3.0.0'


def fixture(extra: str = 'native\\example.pyd') -> bytes:
    toc = bytearray()
    payload = bytearray()
    for code, name in [('o', 'pyi-contents-directory _internal'), ('b', DLL), ('s', 'pyi_rth_inspect'),
                       ('s', 'nsis_apply'), ('z', 'PYZ.pyz'), ('x', 'base_library.zip'), ('b', extra)]:
        data = b'' if code == 'o' else b'opaque-content'
        length = (19 + len(name.encode()) + 15) & ~15
        toc.extend(struct.pack('!IIIIBc', length, len(payload), len(data), len(data), 0, code.encode()))
        toc.extend(name.encode().ljust(length - 18, b'\0'))
        payload.extend(data)
    cookie = struct.pack('!8sIIII64s', b'MEI\x0c\x0b\x0a\x0b\x0e', len(payload) + len(toc) + 88,
                         len(payload), len(toc), sys.version_info.major * 100 + sys.version_info.minor, DLL.encode())
    return b'MZstub' + payload + toc + cookie


class HelperInventory(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.work = root / 'build/compiler'
        self.work.mkdir(parents=True)
        self.helper = self.work / 'nsis_apply.exe'
        self.source = root / 'inventory.json'
        self.output = root / 'windows-helper-inventory.json'
        self.source.write_bytes(json.dumps({'schema': 1, 'target': nsis.TARGET, 'tag': TAG,
                                            'revision': 'a' * 40, 'entries': [{'path': 'desktop-only'}],
                                            'intended_artifact': artifact_name(nsis.TARGET, TAG)}).encode())
        self.enterContext(patch.dict(os.environ, {'ProgramFiles(x86)': str(root), 'WINDOWS_HELPER_INVENTORY': '1',
                                                  'GITHUB_RUN_ID': '123', 'GITHUB_RUN_ATTEMPT': '2',
                                                  'DESKTOP_INVENTORY': str(self.source)}))
        self.enterContext(patch.object(inventory, 'revision', return_value='a' * 40))
        self.enterContext(patch('importlib.metadata.version', return_value='6.19.0'))
        self.run_tool = self.enterContext(patch.object(nsis.subprocess, 'run'))

    def compile(self) -> None:
        nsis.compile_setup(self.work, TAG[1:])

    def test_external_stable_report(self) -> None:
        self.helper.write_bytes(fixture())
        self.compile()
        raw = self.output.read_bytes()
        report = json.loads(raw)
        self.assertEqual(report['sha256'], hashlib.sha256(fixture()).hexdigest())
        self.assertEqual(report['size'], len(fixture()))
        self.assertEqual(report['inventory_sha256'], hashlib.sha256(self.source.read_bytes()).hexdigest())
        self.assertEqual((report['run_id'], report['run_attempt']), ('123', '2'))
        self.assertEqual({m['role'] for m in report['members']},
                         {'option', 'interpreter', 'runtime-hook', 'script', 'archive', 'native'})
        self.assertIn(b'native/example.pyd', raw)
        for private in (b'opaque-content', b'desktop-only', self.work.parent.name.encode() + b'/compiler'):
            self.assertNotIn(private, raw)
        self.output.unlink()
        self.compile()
        self.assertEqual(raw, self.output.read_bytes())

    def test_missing_before_compiler(self) -> None:
        with self.assertRaises(PreflightError):
            self.compile()
        self.assertEqual(self.run_tool.call_count, 1)

    def test_disabled_needs_no_inputs(self) -> None:
        del os.environ['WINDOWS_HELPER_INVENTORY']
        self.source.unlink()
        self.compile()
        self.assertEqual(self.run_tool.call_count, 2)
        self.assertFalse(self.output.exists())

    def test_invalid_inputs(self) -> None:
        image = fixture()
        toc = image.index(b'pyi-contents-directory') - 18
        for data in (image[:-1], b'MZ', image.replace(b'MEI', b'bad'), image.replace(b'MZ', b'XX'),
                     image[:toc] + bytes(4) + image[toc + 4:],
                     image[:toc + 4] + b'\xff' * 4 + image[toc + 8:],
                     image.replace(b'snsis_apply', b'?nsis_apply'), image.replace(b'PYZ.pyz', b'BAD.pyz'),
                     *(fixture(name) for name in (DLL.upper(), '../x', 'C:\\home', 'x:ads', '/x', 'a//b',
                                                 'x\x00y', 'NUL.dll', 'x.', 'a\n', 'x' * 300))):
            self.helper.write_bytes(data)
            with self.assertRaises(PreflightError):
                self.compile()
        self.assertFalse(self.output.exists())

    def test_binary_tagged_base_archive(self) -> None:
        self.helper.write_bytes(fixture().replace(b'xbase_library.zip', b'bbase_library.zip'))
        self.compile()
        archive = next(m for m in json.loads(self.output.read_bytes())['members'] if m['name'] == 'base_library.zip')
        self.assertEqual((archive['type'], archive['role']), ('b', 'archive'))

    def test_wrong_revision(self) -> None:
        self.helper.write_bytes(fixture())
        self.source.write_bytes(self.source.read_bytes().replace(b'a' * 40, b'b' * 40))
        with self.assertRaises(PreflightError):
            self.compile()
        self.assertFalse(self.output.exists())

    def test_failed_compiler_does_not_publish(self) -> None:
        self.helper.write_bytes(fixture())
        self.run_tool.side_effect = [None, nsis.subprocess.CalledProcessError(1, 'makensis')]
        with self.assertRaises(nsis.subprocess.CalledProcessError):
            self.compile()
        self.assertFalse(self.output.exists())

    def test_changed_during_compilation(self) -> None:
        for change in ('replace', 'rewrite', 'inventory'):
            self.helper.write_bytes(fixture())

            def mutate() -> None:
                self.assertFalse(self.output.exists())
                if change == 'replace':
                    self.helper.rename(self.work / 'old')
                    self.helper.write_bytes(fixture())
                elif change == 'rewrite':
                    stamp = self.helper.stat().st_mtime_ns
                    self.helper.write_bytes(fixture().replace(b'stub', b'xxxx'))
                    os.utime(self.helper, ns=(stamp, stamp))
                else:
                    self.source.write_bytes(self.source.read_bytes() + b' ')

            actions = iter((lambda: None, mutate))
            self.run_tool.side_effect = lambda *a, **kw: next(actions)()
            with self.assertRaises(PreflightError):
                self.compile()
            self.assertFalse(self.output.exists())

    def test_create_only_external(self) -> None:
        self.helper.write_bytes(fixture())
        self.output.write_bytes(b'existing')
        with self.assertRaises(PreflightError):
            self.compile()
        self.assertEqual(self.output.read_bytes(), b'existing')
        internal = self.work.parent / 'freeze/dist/app/inventory.json'
        internal.parent.mkdir(parents=True)
        self.source.rename(internal)
        os.environ['DESKTOP_INVENTORY'] = str(internal)
        with self.assertRaises(PreflightError):
            self.compile()
        self.assertFalse(internal.with_name(self.output.name).exists())
