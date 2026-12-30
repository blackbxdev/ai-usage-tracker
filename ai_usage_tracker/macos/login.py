import os
import plistlib
import stat
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile
from typing import Final
from uuid import uuid4
from xml.parsers.expat import ExpatError

from ..portable import LoginTransaction, ServiceUnavailable

LABEL: Final = 'com.blackbxdev.ai-usage-tracker'
LIMIT: Final = 16384


@dataclass(frozen=True, slots=True)
class _Job:
    data: bytes
    device: int
    inode: int
    modified: int
    mode: int

    @classmethod
    def read(cls, path: Path) -> '_Job | None':
        if path.parent.is_symlink() or path.parent.parent.is_symlink():
            raise ServiceUnavailable('Unexpected login directory link')
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(info.st_mode) or info.st_size > LIMIT or info.st_nlink != 1:
            raise ServiceUnavailable('Unexpected login item')
        with path.open('rb') as stream:
            data = stream.read(LIMIT + 1)
        return cls(data, info.st_dev, info.st_ino, info.st_mtime_ns, info.st_mode)


def _publish(path: Path, expected: _Job | None, staged: Path | None) -> Path | None:
    if expected is None:
        if staged is not None:
            os.link(staged, path)
        return None

    # Check the file actually claimed, not just what was at this path before rename.
    claimed = path.with_name(f'.{LABEL}-{uuid4()}')
    path.rename(claimed)
    try:
        if _Job.read(claimed) != expected:
            raise ServiceUnavailable('Login item changed during save')
        if staged is not None:
            os.link(staged, path)
    except OSError:
        try:
            os.link(claimed, path, follow_symlinks=False)
        except FileExistsError:
            raise
        except OSError:
            if _Job.read(claimed) != expected:
                raise
            with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'wb') as stream:
                stream.write(expected.data)
        claimed.unlink()
        raise
    return claimed


def _install(path: Path, expected: _Job | None, data: bytes | None) -> tuple[_Job | None, Path | None]:
    if data is None:
        return None, _publish(path, expected, None)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        staged = Path(stream.name)
        try:
            stream.write(data)
            stream.close()
            result = _Job.read(staged)
            return result, _publish(path, expected, staged)
        finally:
            with suppress(OSError):
                staged.unlink()


@dataclass(frozen=True, slots=True)
class Login:
    home: Path
    command: tuple[str, ...]
    working_directory: Path | None = None

    @property
    def path(self) -> Path:
        return self.home / 'Library' / 'LaunchAgents' / f'{LABEL}.plist'

    def _data(self) -> bytes:
        job = {'Label': LABEL, 'ProgramArguments': list(self.command),
               'LimitLoadToSessionType': 'Aqua', 'RunAtLoad': True}
        if self.working_directory:
            job['WorkingDirectory'] = str(self.working_directory)
        return plistlib.dumps(job)

    def _relocated(self, data: bytes) -> bool:
        if not data.startswith(b'<?xml'):
            return False
        try:
            job = plistlib.loads(data)
        except (ValueError, plistlib.InvalidFileException, ExpatError, OverflowError):
            return False
        match job:
            case {'ProgramArguments': [str(executable)]} if len(self.command) == 1:
                old = PurePosixPath(executable)
                if not (old.is_absolute() and old.parent.parts[-2:] == ('Contents', 'MacOS')
                        and old.parent.parent.parent.suffix == '.app'
                        and old.name == PurePosixPath(self.command[0]).name):
                    return False
                previous = Login(self.home, (executable,))
            case {'ProgramArguments': [str(python), '-m', 'ai_usage_tracker.qtapp'],
                  'WorkingDirectory': str(directory)} if self.working_directory:
                if not PurePosixPath(directory).is_absolute() or python != self.command[0]:
                    return False
                previous = Login(self.home, self.command, Path(directory))
            case _:
                return False
        return previous._data() == data

    def __call__(self, enabled: bool) -> None:
        self.change(enabled).commit()

    def change(self, enabled: bool) -> LoginTransaction:
        path = self.path
        before = _Job.read(path)
        current = self._data()
        if before and before.data != current and not self._relocated(before.data):
            raise ServiceUnavailable('Different login item already exists')
        original = before.data if before else None
        desired = current if enabled else None
        if desired == original:
            return LoginTransaction(lambda: None, lambda: None)
        after, backup = _install(path, before, desired)

        def discard() -> None:
            if backup is not None:
                with suppress(OSError):
                    if _Job.read(backup) == before:
                        backup.unlink()

        def undo() -> None:
            try:
                if _Job.read(path) != after:
                    discard()
                    return
                if backup is not None and _Job.read(backup) != before:
                    raise ServiceUnavailable('Saved login item changed')
                removed = _publish(path, after, backup)
            except (FileExistsError, ServiceUnavailable):
                discard()
                return
            for item in (removed, backup):
                if item is not None:
                    item.unlink()

        return LoginTransaction(undo, discard)
