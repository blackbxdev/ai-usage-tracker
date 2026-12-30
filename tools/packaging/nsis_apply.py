import errno
import hashlib
import os
import platform
import re
import shutil
import stat
import sys
from contextlib import ExitStack, suppress
from pathlib import Path
from typing import Final
from uuid import uuid4

NAME: Final = 'AI Usage Tracker'
KEY: Final = r'Software\Microsoft\Windows\CurrentVersion\Uninstall\blackbxdev.AIUsageTracker'
MANIFEST: Final = 'files.sha256'
REMOVE: Final = 'Uninstall.exe'
APP: Final = NAME + '.exe'


def present(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise OSError('Redirected installation path')
    return True


def digest(path: Path) -> str:
    if not present(path) or not path.is_file() or path.stat().st_nlink != 1:
        raise OSError('Expected an ordinary file')
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verified(root: Path, expected: str) -> list[Path]:
    manifest = root / MANIFEST
    if digest(manifest) != expected:
        raise OSError('Unrecognized inventory')
    result = [Path(MANIFEST), Path(REMOVE)]
    seen = {p.name.casefold() for p in result}
    for row in manifest.read_text(encoding='utf-8').splitlines():
        checksum, name = row.split('\t')
        if (not name.isprintable() or ':' in name or '\\' in name or name.casefold() in seen
                or any(not part or part.endswith((' ', '.')) for part in name.split('/'))):
            raise OSError('Invalid inventory path')
        seen.add(name.casefold())
        relative = Path(name)
        for directory in reversed(relative.parents):
            present(root / directory)
        if digest(root / relative) != checksum:
            raise OSError('Modified or incomplete payload')
        result.append(relative)
    if not {Path(APP), Path('_internal/LICENSE'), Path('_internal/NOTICE')} <= set(result):
        raise OSError('Incomplete desktop')
    return result


def registration() -> dict[str, str] | None:
    if sys.platform != 'win32':
        raise OSError('Windows required')
    import winreg
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY)
    except FileNotFoundError:
        return None
    with key:
        children, count, _ = winreg.QueryInfoKey(key)
        if children or count != 7:
            raise OSError('Foreign uninstall entry')
        values: dict[str, str] = {}
        for index in range(count):
            name, value, kind = winreg.EnumValue(key, index)
            if kind != winreg.REG_SZ:
                raise OSError('Unexpected value type')
            values[name] = value
        return values


def register(values: dict[str, str] | None) -> None:
    if sys.platform != 'win32':
        raise OSError('Windows required')
    import winreg
    if values is None:
        with suppress(FileNotFoundError):
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, KEY)
        return
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, KEY) as key:
        for name, value in values.items():
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)


def move(source: Path, target: Path, undo: ExitStack) -> None:
    if present(target):
        raise FileExistsError(target)
    source.rename(target)
    undo.callback(target.rename, source)


def apply(root: Path, link: Path, version: str | None) -> list[Path]:
    payload = Path(sys.executable).parent / 'payload'
    shortcut = payload.parent / 'app.lnk'
    fixed = {'DisplayName': NAME, 'InstallLocation': str(root), 'UninstallString': f'"{root / REMOVE}"'}
    old = registration()
    for parent in reversed(link.parents):
        if present(parent) and not parent.is_dir():
            raise NotADirectoryError(parent)
    has_link = present(link)
    owned: list[Path] = []
    if present(root):
        if old is None or not fixed.items() <= old.items() or 'DisplayVersion' not in old:
            raise OSError('Foreign install directory')
        if digest(root / REMOVE) != old['Uninstaller'] or (has_link and digest(link) != old['Shortcut']):
            raise OSError('Changed installation metadata')
        owned = verified(root, old['Inventory'])
    elif old is not None or has_link or version is None:
        raise OSError('Conflicting install state')

    incoming: list[Path] = []
    new = None
    if version is not None:
        new = dict(fixed, DisplayVersion=version, Inventory=digest(payload / MANIFEST),
                   Uninstaller=digest(payload / REMOVE), Shortcut=digest(shortcut))
        incoming = verified(payload, new['Inventory'])
        for path in incoming:
            for directory in reversed(path.parents):
                present(root / directory)
            if present(root / path) and path not in owned:
                raise FileExistsError(path)

    backup = root.with_name('.aut-' + uuid4().hex)
    saved_link = link.with_name(backup.name + '.lnk')
    with ExitStack() as undo:
        if owned:
            backup.mkdir()
            undo.callback(backup.rmdir)
            if has_link:
                move(link, saved_link, undo)
            for path in owned:
                for directory in reversed(path.parents):
                    if not present(backup / directory):
                        (backup / directory).mkdir()
                        undo.callback((backup / directory).rmdir)
                move(root / path, backup / path, undo)
        else:
            root.mkdir()
            undo.callback(root.rmdir)
        if new:
            for path in [*incoming, None]:
                dest = root / path if path else link
                source = payload / path if path else shortcut
                for directory in reversed(dest.parents):
                    if not present(directory):
                        directory.mkdir()
                        undo.callback(directory.rmdir)
                with source.open('rb') as src, dest.open('xb') as dst:
                    undo.callback(dest.unlink)
                    shutil.copyfileobj(src, dst)
            verified(root, new['Inventory'])
            if digest(link) != new['Shortcut'] or digest(root / REMOVE) != new['Uninstaller']:
                raise OSError('Incomplete install metadata')
        undo.callback(register, old)
        register(new)
        undo.pop_all()
    leftovers: list[Path] = []
    files = [backup / path for path in owned]
    if has_link:
        files.insert(0, saved_link)
    for file in files:
        try:
            file.unlink(missing_ok=True)
        except OSError:
            leftovers.append(file)
    active = {p for path in incoming for p in path.parents}
    for directory in sorted({p for path in owned for p in path.parents}, reverse=True):
        for base in (backup, root):
            if base == root and directory in active:
                continue
            try:
                (base / directory).rmdir()
            except FileNotFoundError:
                continue
            except OSError as exc:
                if base == backup or (exc.errno != errno.ENOTEMPTY and getattr(exc, 'winerror', None) != 145):
                    leftovers.append(base / directory)
    return leftovers


def cleanup_status(programs: Path, leftovers: list[Path]) -> int:
    if not leftovers:
        return 0
    report = programs / f'AI Usage Tracker-cleanup-{uuid4().hex}.txt'
    with suppress(OSError, UnicodeError):
        with report.open('x', encoding='utf-8') as stream:
            stream.write('Operation completed. Close apps using these paths. Remove only listed backup files '
                         'and empty folders. Keep unrelated files.\n')
            for path in leftovers:
                stream.write(f'{path}\n')
    return 3


def main() -> int:
    if sys.platform != 'win32':
        raise OSError('Windows required')
    from win32com.shell import shell, shellcon
    _, mode, version = sys.argv
    if (platform.machine().lower() not in ('amd64', 'x86_64') or mode not in ('install', 'uninstall')
            or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+(?:-beta\.[0-9]+)?', version)):
        raise OSError('Unsupported installer')
    programs = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_LOCAL_APPDATA, 0, 0)) / 'Programs'
    menu = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAMS, 0, 0))
    if not programs.is_absolute() or not menu.is_absolute():
        raise OSError('Missing user profile')
    present(programs)
    present(menu)
    programs.mkdir(exist_ok=True)
    lock = programs / '.blackbxdev-ai-usage-tracker.lock'
    with open(lock, 'xb', opener=lambda path, flags: os.open(path, flags | os.O_TEMPORARY)):
        leftovers = apply(programs / NAME, menu / (NAME + '.lnk'), version if mode == 'install' else None)
        return cleanup_status(programs, leftovers)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError):
        sys.exit(2)
