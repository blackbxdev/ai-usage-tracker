import json
from ..version import VERSION
import os
import signal
from collections.abc import Generator, Iterator, Mapping
from contextlib import closing, suppress
from selectors import DefaultSelector, EVENT_READ
from subprocess import DEVNULL, PIPE, Popen, TimeoutExpired
from errno import EAGAIN, EINVAL
from time import monotonic, sleep

type Message = Mapping[str, object]
_ENV_KEYS = ('PATH', 'HOME', 'CODEX_HOME', 'LANG', 'TMPDIR', 'XDG_CONFIG_HOME',
             'XDG_DATA_HOME', 'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR',
             'DBUS_SESSION_BUS_ADDRESS')


class CodexError(RuntimeError):
    def __init__(self) -> None:
        super().__init__('Codex usage unavailable')


def _pipe_chunks(fd: int, deadline: float) -> Iterator[bytes]:
    os.set_blocking(fd, False)
    budget = 256 * 1024
    while budget and monotonic() < deadline:
        try:
            chunk = os.read(fd, min(8192, budget))
        except OSError as error:
            if error.errno != EAGAIN and not (os.name == 'nt' and error.errno == EINVAL):
                raise CodexError from None
            sleep(min(0.01, max(0, deadline - monotonic())))
            continue
        if not chunk:
            break
        budget -= len(chunk)
        yield chunk
    raise CodexError


def _selected_chunks(fd: int, deadline: float) -> Generator[bytes, None, None]:
    budget = 256 * 1024
    with DefaultSelector() as selector:
        selector.register(fd, EVENT_READ)
        while budget > 0:
            remaining = deadline - monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise CodexError
            chunk = os.read(fd, min(8192, budget))
            if not chunk:
                raise CodexError
            budget -= len(chunk)
            yield chunk
    raise CodexError


def _decode(chunks: Iterator[bytes], deadline: float) -> Generator[Message, None, None]:
    pending = bytearray()
    for chunk in chunks:
        pending.extend(chunk)
        while (end := pending.find(b'\n')) >= 0:
            frame = json.loads(pending[:end].decode('utf-8'))
            del pending[:end + 1]
            if not isinstance(frame, dict) or monotonic() >= deadline:
                raise CodexError
            yield frame
    raise CodexError


def _result(frames: Iterator[Message], request_id: int) -> Message:
    for frame in frames:
        if 'method' in frame or type(frame.get('id')) is not int or frame['id'] != request_id:
            continue
        result = frame.get('result')
        if 'error' in frame or not isinstance(result, dict):
            raise CodexError
        return result
    raise CodexError


def read_limits(executable: str, timeout: float, search_path: str = '') -> Message:
    deadline = monotonic() + timeout
    env = {key: os.environ[key] for key in _ENV_KEYS if key in os.environ}
    windows = os.name == 'nt'
    if windows:
        env.update({k: os.environ[k] for k in ('SYSTEMROOT', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA',
                                               'TEMP', 'TMP', 'PATHEXT') if k in os.environ})
    if search_path:
        env['PATH'] = search_path
    try:
        with Popen([executable, 'app-server', '--listen', 'stdio://'], stdin=PIPE,
                   stdout=PIPE, stderr=DEVNULL, process_group=None if windows else 0, bufsize=0, env=env) as child:
            try:
                assert child.stdin is not None and child.stdout is not None
                chunks = _pipe_chunks if windows else _selected_chunks
                with closing(_decode(chunks(child.stdout.fileno(), deadline), deadline)) as frames:
                    client = {'name': 'ai-usage-tracker', 'title': 'AI Usage Tracker', 'version': VERSION}
                    request = {'id': 1, 'method': 'initialize', 'params': {'clientInfo': client}}
                    child.stdin.write((json.dumps(request) + '\n').encode())
                    _result(frames, 1)
                    child.stdin.write(b'{"method":"initialized"}\n'
                                      b'{"id":2,"method":"account/rateLimits/read","params":null}\n')
                    result = _result(frames, 2)
                child.stdin.close()
                with suppress(TimeoutExpired):
                    if child.wait(timeout=min(0.25, max(0, deadline - monotonic()))) != 0:
                        raise CodexError
                return result
            finally:
                if child.returncode is None:
                    with suppress(ProcessLookupError):
                        if windows:
                            child.kill()
                        else:
                            os.killpg(child.pid, signal.SIGKILL)
    except (OSError, ValueError, RecursionError):
        raise CodexError from None
