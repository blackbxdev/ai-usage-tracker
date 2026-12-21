"""Bind a Claude Code connection prompt to verified, owner-controlled targets."""

import json
import os
import stat
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from pathlib import Path

from .config import ConfigError, Document, _unique


class SettingsChanged(ConfigError):
    pass


class UnsafeSettings(ConfigError):
    """Only fixed, user-facing messages belong here."""


@dataclass(frozen=True, slots=True)
class Target:
    device: int
    inode: int
    changed: int
    mode: int

    @classmethod
    def checked(cls, info: os.stat_result, directory: bool) -> 'Target':
        mode = stat.S_IMODE(info.st_mode)
        name = 'Claude Code folder' if directory else 'settings.json'
        if info.st_uid != os.getuid():
            raise UnsafeSettings(f'You must own the {name} to connect.')
        if mode & stat.S_IWOTH:
            raise UnsafeSettings(f'Anyone can write to the {name}. Use private Claude Code settings.')
        if directory:
            if not stat.S_ISDIR(info.st_mode):
                raise UnsafeSettings('Use a writable Claude Code folder, not a link.')
        elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or mode & 0o600 != 0o600:
            raise UnsafeSettings('Use a readable, writable settings.json file without links.')
        return cls(info.st_dev, info.st_ino, info.st_ctime_ns, mode)


@dataclass(frozen=True, slots=True)
class Plan:
    path: Path
    targets: tuple[Target, ...]
    raw: bytes | None = field(repr=False)

    @property
    def affected(self) -> tuple[Path, ...]:
        return tuple(path for path, target in zip((self.path.parent, self.path), self.targets)
                     if target.mode & stat.S_IWGRP)

    def document(self) -> Document | None:
        if self.raw is None:
            return None
        data = json.loads(self.raw.decode('utf-8'), object_pairs_hook=_unique)
        if not isinstance(data, dict):
            raise ConfigError('Expected a JSON object')
        json.dumps(data, allow_nan=False, ensure_ascii=False).encode()
        return data


def _open(path: Path, stack: ExitStack) -> tuple[Plan, tuple[int, ...]]:
    if (path.anchor != '/' or '..' in path.parts or path.parent == Path('/')
            or not str(path).isprintable() or path.name != 'settings.json'):
        raise UnsafeSettings('Use an absolute Claude Code folder path without parent references.')
    parent = None
    trusted = True
    for part in path.parent.parts:
        if parent is not None:
            ancestor = os.fstat(parent)
            if ancestor.st_uid not in (0, os.getuid()) or (
                    ancestor.st_mode & 0o022 and not ancestor.st_mode & stat.S_ISVTX):
                trusted = False
        try:
            fd = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_PATH, dir_fd=parent)
        except FileNotFoundError:
            return Plan(path, (), None), ()
        except NotADirectoryError:
            raise UnsafeSettings('Use a Claude Code folder without symbolic links.') from None
        stack.callback(os.close, fd)
        parent = fd
    folder = os.open('.', os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    stack.callback(os.close, folder)
    directory = Target.checked(os.fstat(folder), True)
    try:
        info = os.stat(path.name, dir_fd=folder, follow_symlinks=False)
    except FileNotFoundError:
        info = None
    expected = Target.checked(info, False) if info else None
    if directory.mode & stat.S_IWGRP or (expected and expected.mode & stat.S_IWGRP):
        if not trusted:
            raise UnsafeSettings('Use a Claude Code folder inside a private parent folder.')
        if directory.mode & 0o7700 != 0o700 or (expected and expected.mode & 0o7000):
            raise UnsafeSettings('Use a writable Claude Code folder and settings without special permissions.')
    if expected is None:
        return Plan(path, (directory,), None), (folder,)
    file = os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=folder)
    stream = stack.enter_context(os.fdopen(file, 'rb'))
    if Target.checked(os.fstat(file), False) != expected:
        raise SettingsChanged()
    raw = stream.read(1_048_577)
    if len(raw) > 1_048_576:
        raise ConfigError('Settings too large')
    return Plan(path, (directory, expected), raw), (folder, file)


def inspect(path: Path) -> Plan:
    with ExitStack() as stack:
        plan, _ = _open(path, stack)
        return plan


def apply_permissions(plan: Plan) -> Plan:
    """Recheck the complete set before each change. Never restore shared write access."""
    with ExitStack() as stack:
        current, descriptors = _open(plan.path, stack)
        if current != plan:
            raise SettingsChanged()
        for index, fd in enumerate(descriptors):
            target = current.targets[index]
            if not target.mode & stat.S_IWGRP:
                continue
            if inspect(plan.path) != current or Target.checked(os.fstat(fd), index == 0) != target:
                raise SettingsChanged()
            mode = target.mode & ~stat.S_IWGRP
            os.fchmod(fd, mode)
            updated = Target.checked(os.fstat(fd), index == 0)
            if updated != replace(target, mode=mode, changed=updated.changed):
                raise SettingsChanged()
            targets = list(current.targets)
            targets[index] = updated
            current = replace(current, targets=tuple(targets))
        if inspect(plan.path) != current:
            raise SettingsChanged()
        return current
