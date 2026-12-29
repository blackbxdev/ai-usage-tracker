"""Local Claude Code status line bridge. Never retain the input envelope."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
import json
import os
from dataclasses import dataclass
from time import monotonic, sleep, time
from typing import BinaryIO, Final

from ..config import ConfigError, Document, Json, _unique, load_config, read_document, write_document
from ..contracts import Settings, Snapshot, StripValue
from ..paths import state_dir

LIMIT: Final = 65536
STALE: Final = 900
WINDOWS: Final = (('five_hour', 'Session (5h)'), ('seven_day', 'Weekly (7d)'))


@dataclass(frozen=True, slots=True)
class Window:
    used: float
    reset: int

    @property
    def left(self) -> float:
        return 100 - self.used


@dataclass(frozen=True, slots=True)
class Observation:
    at: float
    windows: tuple[Window | None, ...]

    def document(self) -> Document:
        result: Document = {'observed_at': self.at}
        for (key, _), window in zip(WINDOWS, self.windows):
            if window:
                result[key] = {'used_percentage': window.used, 'resets_at': window.reset}
        return result

    def fresh(self, now: float) -> bool:
        return 0 <= now - self.at < STALE

    def deadline(self, now: float) -> float:
        times = [self.at + STALE, *(w.reset for w in self.windows if w)]
        return min((t for t in times if t > now), default=float('inf'))


def parse(data: Json, now: float) -> Observation | None:
    if not isinstance(data, dict):
        return None
    at = data.get('observed_at')
    if not ((type(at) is int or type(at) is float) and 0 < at <= now):
        return None
    windows: list[Window | None] = []
    for key, _ in WINDOWS:
        window = None
        item = data.get(key)
        if isinstance(item, dict):
            used, reset = item.get('used_percentage'), item.get('resets_at')
            if ((type(used) is int or type(used) is float) and 0 <= used <= 100
                    and type(reset) is int and at < reset < 100_000_000_000):
                window = Window(float(used), reset)
        windows.append(window)
    return Observation(float(at), tuple(windows)) if any(windows) else None


@contextmanager
def _locked(folder: Path) -> Iterator[None]:
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == 'nt':
        if folder.is_symlink() or folder.is_junction():
            raise ConfigError('Expected a real app directory')
        lock = folder / 'claude.lock'
        deadline = monotonic() + 2
        while True:
            try:
                fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_TEMPORARY, 0o600)
                break
            except (FileExistsError, PermissionError):
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise TimeoutError('Claude capture busy') from None
                sleep(min(0.01, remaining))
        try:
            yield
        finally:
            os.close(fd)
        return
    import fcntl
    directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        yield
    finally:
        os.close(directory)


def _publish(sample: Observation) -> None:
    path = state_dir() / 'claude.json'
    with _locked(path.parent):
        now = time()
        try:
            previous = parse(read_document(path), now)
        except (FileNotFoundError, ConfigError):
            previous = None
        if previous:
            active = tuple(w if w and w.reset > now else None for w in previous.windows)
            if previous.at >= sample.at or active == sample.windows:
                return
        write_document(path, sample.document(), replace=True)


def capture(stream: BinaryIO) -> int:
    try:
        raw = stream.read(LIMIT + 1)
        if len(raw) > LIMIT:
            return 1
        if not load_config()['providers']['claude']['enabled']:
            return 0
        payload = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique)
        limits = payload.get('rate_limits') if isinstance(payload, dict) else None
        if not isinstance(limits, dict):
            return 0
        now = time()
        sample = parse({**limits, 'observed_at': now}, now)
        if sample:
            _publish(sample)
            print(' · '.join(f'{name} {w.left:g}% left' for (_, name), w in zip(WINDOWS, sample.windows) if w))
        return 0
    except (OSError, ValueError, RecursionError):
        return 1


@dataclass(frozen=True, slots=True, kw_only=True)
class ClaudeSnapshot(Snapshot):
    observation: Observation | None


class ClaudeProvider:
    provider_id = 'claude'
    placeholder = StripValue('--%', 'Waiting for Claude Code')

    def poll(self, settings: Settings) -> ClaudeSnapshot:
        try:
            observation = parse(read_document(state_dir() / 'claude.json'), time())
            if not observation:
                raise ConfigError('Invalid Claude observation')
        except FileNotFoundError:
            observation = None
        return ClaudeSnapshot(self.placeholder, observation=observation)
