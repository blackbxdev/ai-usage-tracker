"""Use the distribution's GModule as a synthetic native panel, without GTK mocks."""
import shutil
import struct
import subprocess
import sysconfig
import tempfile
import unittest
from pathlib import Path

from ai_usage_tracker.updates.dependencies import APP, TYPE, Dependencies


def fixture_typelib(source: Path) -> bytes:
    # GI v4 header offsets: size, namespace, version and shared-library name.
    # Keep the module's real function metadata and ABI, changing only its identity.
    data = bytearray(source.read_bytes())
    assert data[16] == 4 and struct.unpack_from('=I', data, 40)[0] == len(data)
    for field, value in ((44, b'AyatanaAppIndicator3'), (48, b'0.1'), (52, APP.encode())):
        struct.pack_into('=I', data, field, len(data))
        data.extend(value + b'\0')
        data.extend(bytes(-len(data) % 4))
    struct.pack_into('=I', data, 40, len(data))
    return bytes(data)


class NativePanel(unittest.TestCase):
    def test_local_only(self) -> None:
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        system = Path('/usr/lib') / sysconfig.get_config_var('MULTIARCH')
        lib = home / '.local/lib'
        types = lib / 'girepository-1.0'
        types.mkdir(parents=True)
        typelib = types / TYPE
        typelib.write_bytes(fixture_typelib(system / 'girepository-1.0/GModule-2.0.typelib'))
        library = lib / APP
        shutil.copyfile(system / 'libgmodule-2.0.so.0', library)
        deps = Dependencies(types=str(types), libraries=str(lib))

        def run():
            return subprocess.run(['/usr/bin/python3', '-EsB', '-c', '''
import os, sys
from pathlib import Path
from ai_usage_tracker.updates.dependencies import Dependencies, APP
from ai_usage_tracker.updates.probe import load_native
assert not {'LD_LIBRARY_PATH', 'GI_TYPELIB_PATH', 'PYTHONPATH'} & os.environ.keys()
deps = Dependencies.decode(sys.stdin.buffer.read())
panel = load_native(deps)
assert str(Path(deps.libraries) / APP) in Path('/proc/self/maps').read_text()
assert panel.Module.supported()
'''], input=deps.encode(), env={'HOME': str(home), 'PATH': '/usr/bin:/bin'}, capture_output=True, timeout=10)

        good = run()
        self.assertEqual(good.returncode, 0, good.stderr.decode())
        share = home / '.local/share/girepository-1.0'
        share.mkdir(parents=True)
        shutil.copyfile(typelib, share / TYPE)
        (share.parent / APP).write_bytes(b'not a library')
        deps = Dependencies(types=str(share), libraries=str(lib))
        shared = run()
        self.assertEqual(shared.returncode, 0, shared.stderr.decode())
        deps = Dependencies(types=str(types), libraries=str(lib))
        library.unlink()
        self.assertNotEqual(run().returncode, 0)
        shutil.copyfile(system / 'libgmodule-2.0.so.0', library)
        typelib.unlink()
        self.assertNotEqual(run().returncode, 0)
