import os
import subprocess
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

from ai_usage_tracker import config
from ai_usage_tracker.providers import claude, codex_stdio


class PortableIO(unittest.TestCase):
    def test_windows_stdio_handshake(self) -> None:
        script = '''
import json, sys
assert json.loads(input())['method'] == 'initialize'
print(json.dumps({'id': 1, 'result': {}}), flush=True)
assert json.loads(input())['method'] == 'initialized'
assert json.loads(input())['method'] == 'account/rateLimits/read'
print(json.dumps({'id': 2, 'result': {'rateLimits': {}}}), flush=True)
'''
        with patch.object(codex_stdio, 'os', wraps=os) as system, patch.object(codex_stdio, 'Popen') as spawn:
            system.name = 'nt'
            system.environ = {k: os.environ[k] for k in ('SYSTEMROOT', 'PATH') if k in os.environ}
            spawn.side_effect = lambda args, **opts: subprocess.Popen([args[0], '-I', '-S', '-c', script], **opts)
            self.assertEqual(codex_stdio.read_limits(sys.executable, 5), {'rateLimits': {}})
            system.set_blocking.assert_called_once()

    def test_inherited_pipe_timeout_releases_reader(self) -> None:
        reader, writer = os.pipe()
        with os.fdopen(reader, 'rb', buffering=0) as source, os.fdopen(writer, 'wb') as target:
            with subprocess.Popen([sys.executable, '-I', '-S', '-c', 'import sys; sys.stdin.read()'],
                                  stdin=subprocess.PIPE, stdout=target) as holder:
                target.close()
                threads = set(threading.enumerate())
                start = monotonic()
                try:
                    with self.assertRaises(codex_stdio.CodexError):
                        next(codex_stdio._pipe_chunks(source.fileno(), start + 0.1))
                    source.close()
                    self.assertIsNone(holder.poll())
                    self.assertGreaterEqual(monotonic() - start, 0.09)
                    self.assertLess(monotonic() - start, 2)
                    self.assertFalse(set(threading.enumerate()) - threads)
                finally:
                    holder.communicate(timeout=5)

    def test_windows_busy_lock_has_deadline(self) -> None:
        folder = Path(self.enterContext(TemporaryDirectory()))
        with patch.object(claude, 'os', wraps=os) as system, patch.object(claude, 'monotonic', side_effect=[0, 3]):
            system.name = 'nt'
            system.O_TEMPORARY = getattr(os, 'O_TEMPORARY', 0)
            system.open.side_effect = PermissionError
            with self.assertRaises(TimeoutError), claude._locked(folder):
                self.fail('entered locked directory')
            system.open.assert_called_once()

    def test_windows_capture_contenders_recheck_timestamp(self) -> None:
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(claude, 'state_dir', return_value=folder))
        self.enterContext(patch.object(claude, 'time', return_value=300))
        attempted = threading.Event()
        real_open = os.open

        def open_lock(path: Path, flags: int, mode: int) -> int:
            try:
                return real_open(path, flags, mode)
            except (FileExistsError, PermissionError):
                attempted.set()
                raise

        with patch.object(claude, 'os', wraps=os) as system:
            system.name = 'nt'
            system.O_TEMPORARY = getattr(os, 'O_TEMPORARY', 0)
            system.O_CREAT, system.O_EXCL, system.O_WRONLY = os.O_CREAT, os.O_EXCL, os.O_WRONLY
            system.open.side_effect = open_lock
            if os.name != 'nt':
                def close_lock(fd: int) -> None:
                    os.close(fd)
                    (folder / 'claude.lock').unlink()
                system.close.side_effect = close_lock
            with ThreadPoolExecutor(max_workers=1) as pool:
                for first, second in ((100, 200), (250, 150)):
                    attempted.clear()
                    sample = claude.Observation(second, (claude.Window(20, 400), None))
                    with claude._locked(folder):
                        pending = pool.submit(claude._publish, sample)
                        self.assertTrue(attempted.wait(3))
                        current = claude.Observation(first, (claude.Window(10, 400), None))
                        config.write_document(folder / 'claude.json', current.document(), replace=True)
                    pending.result(timeout=4)
                    saved = config.read_document(folder / 'claude.json')
                    self.assertEqual(saved['observed_at'], max(first, second))
