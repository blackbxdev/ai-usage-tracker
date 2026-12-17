import fcntl
import os
import stat
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from secrets import token_hex
from time import time_ns

from .versions import parse


class UnsafeLayout(ValueError):
    pass


class Busy(RuntimeError):
    pass


class Phase(StrEnum):
    PENDING = 'pending'
    INSTALLED = 'installed'
    RESTORING = 'restoring'
    ROLLED_BACK = 'rolled_back'
    FAILED = 'rollback_failed'


@dataclass(frozen=True, slots=True)
class Switch:
    old: str
    new: str

    def __post_init__(self) -> None:
        if parse(self.old) >= parse(self.new) or max(len(self.old), len(self.new)) > 128:
            raise UnsafeLayout


@dataclass(frozen=True, slots=True)
class Record:
    timestamp: int
    switch: Switch
    phase: Phase

    def line(self) -> str:
        return f'{self.timestamp} {self.switch.old} {self.switch.new} {self.phase}\n'


def _private_directory(path: Path) -> None:
    info = path.lstat()
    if info.st_uid != os.geteuid() or not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077:
        raise UnsafeLayout


def _history(path: Path) -> list[Record]:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return []
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid()
            or info.st_mode & 0o077 or not 0 < info.st_size <= 32768):
        raise UnsafeLayout
    records: list[Record] = []
    with path.open(encoding='ascii') as stream:
        for line in stream:
            stamp, old, new, phase = line.split()
            record = Record(int(stamp), Switch(old, new), Phase(phase))
            if record.line() != line or not 0 < record.timestamp < 2**64 or len(records) >= 64:
                raise UnsafeLayout
            records.append(record)
    return records


@dataclass(frozen=True, slots=True)
class Store:
    root: Path
    fd: int

    @property
    def current(self) -> str:
        link = self.root / 'current'
        target = os.readlink(link)
        tag = Path(target).name
        parse(tag)
        if target != f'releases/{tag}' or link.lstat().st_uid != os.geteuid():
            raise UnsafeLayout
        return tag

    def release(self, tag: str) -> Path:
        parse(tag)
        releases = self.root / 'releases'
        _private_directory(releases)
        path = releases / tag
        _private_directory(path)
        pending = [path]
        files = 0
        while pending:
            for child in pending.pop().iterdir():
                info = child.lstat()
                if child.name == '.git' or info.st_uid != os.geteuid() or info.st_mode & 0o6022:
                    raise UnsafeLayout
                if stat.S_ISDIR(info.st_mode):
                    pending.append(child)
                elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                    files += 1
                else:
                    raise UnsafeLayout
        if not files:
            raise UnsafeLayout
        return path

    def select(self, expected: str, target: str) -> None:
        link = self.root / ('.current-' + token_hex(12))
        link.symlink_to('releases/' + target)
        try:
            if self.current != expected:
                raise UnsafeLayout
            link.replace(self.root / 'current')
            os.fsync(self.fd)
        finally:
            link.unlink(missing_ok=True)

    def latest(self) -> Record | None:
        records = _history(self.root / 'transaction.log')
        if not records:
            return None
        last = records[-1]
        if last.phase == Phase.PENDING:
            try:
                _private_directory(self.root / '.restart-once')
            except FileNotFoundError:
                return Record(last.timestamp, last.switch, Phase.RESTORING)
        return last

    def begin(self, switch: Switch) -> None:
        self.disarm()
        self.record(switch, Phase.PENDING)
        (self.root / '.restart-once').mkdir(0o700)
        try:
            os.fsync(self.fd)
        except OSError:
            self.disarm()
            raise

    def disarm(self) -> None:
        """Consume restart permission without allocating a new journal on a full disk."""
        try:
            (self.root / '.restart-once').rmdir()
        except FileNotFoundError:
            return
        os.fsync(self.fd)

    def record(self, switch: Switch, phase: Phase) -> None:
        path = self.root / 'transaction.log'
        records = _history(path)[-63:]
        records.append(Record(time_ns(), switch, phase))
        with tempfile.NamedTemporaryFile(dir=self.root, delete=False) as stream:
            tmp = Path(stream.name)
            try:
                stream.write(''.join(item.line() for item in records).encode('ascii'))
                stream.flush()
                os.fsync(stream.fileno())
                tmp.replace(path)
                os.fsync(self.fd)
            finally:
                tmp.unlink(missing_ok=True)


@contextmanager
def opened(root: Path) -> Iterator[Store]:
    if os.geteuid() == 0 or os.getuid() != os.geteuid() or root != root.resolve(strict=True):
        raise UnsafeLayout
    _private_directory(root)
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        yield Store(root, fd)
    finally:
        os.close(fd)


@contextmanager
def locked(root: Path) -> Iterator[Store]:
    with opened(root) as store:
        try:
            fcntl.flock(store.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Busy from exc
        yield store
