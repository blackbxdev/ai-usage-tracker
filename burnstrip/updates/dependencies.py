"""Translate a small subset of legacy unit data, never a service environment."""
import os
import re
import stat
import subprocess
import sysconfig
from dataclasses import dataclass
from pathlib import Path

from .release import private_file
from .transaction_store import UnsafeLayout

CODEX = '20-codex-path.conf'
PANEL = '30-ayatana.conf'
TYPE = 'AyatanaAppIndicator3-0.1.typelib'
APP = 'libayatana-appindicator3.so.1'
SYSTEM = ('/usr/local/bin', '/usr/bin', '/bin', '/usr/local/sbin', '/usr/sbin', '/sbin', '/snap/bin')
BIN = r'(?:bin|\.local/(?:burnstrip-codex/)?bin|\.npm-global/bin|\.local/share/pnpm|\.cargo/bin|\.nvm/versions/node/v[0-9.]+/bin)'
LIB = r'\.local/(?:(?:opt/)?ayatana/(?:usr/)?|usr/)?lib(?:/' + re.escape(sysconfig.get_config_var('MULTIARCH')) + ')?'


def owned(path: Path) -> None:
    """Require physical, user-controlled components from HOME down."""
    home = Path.home()
    if not path.is_relative_to(home) or '..' in path.parts or home.resolve(strict=True) != home:
        raise UnsafeLayout('Use physical directories under home')
    for part in (*reversed(path.parents), path):
        if not part.is_relative_to(home):
            continue
        info = part.lstat()
        if info.st_uid != os.getuid() or stat.S_ISLNK(info.st_mode):
            raise UnsafeLayout('Use physical user-owned paths')
        if info.st_mode & 0o022:
            raise UnsafeLayout('Remove group/world write only after verifying ownership and contents')


def local_file(path: Path) -> Path:
    owned(path.parent)
    target = path.resolve(strict=True)
    owned(target)
    if not target.is_file() or target.stat().st_nlink != 1:
        raise UnsafeLayout('Expected a regular dependency file')
    return target


def directory(text: str, pattern: str) -> Path:
    prefix = str(Path.home()) + '/'
    if not text.startswith(prefix) or not re.fullmatch(pattern, text[len(prefix):]):
        raise UnsafeLayout('Use a supported local bin or Ayatana layout (docs/UPDATES.md)')
    path = Path(text)
    owned(path)
    if not path.is_dir():
        raise UnsafeLayout('Missing local dependency directory')
    return path


@dataclass(frozen=True, slots=True)
class Dependencies:
    bins: str = ''
    types: str = ''
    libraries: str = ''

    def encode(self) -> bytes:
        return '\n'.join((self.bins, self.types, self.libraries)).encode('ascii')

    @classmethod
    def decode(cls, data: bytes) -> 'Dependencies':
        bins, types, libraries = data.decode('ascii').split('\n')
        return cls(bins, types, libraries)

    def codex(self) -> str:
        if not self.bins:
            return 'codex'
        found = None
        for entry in self.bins.split(':'):
            if entry in SYSTEM:
                continue
            try:
                candidate = directory(entry, BIN) / 'codex'
            except (OSError, UnsafeLayout) as exc:
                raise UnsafeLayout('Codex PATH directory missing, unsupported or unsafe (ownership/group/world write); '
                                   'use a private installation outside NVM (docs/UPDATES.md)') from exc
            if found is None and os.path.lexists(candidate):
                try:
                    found = local_file(candidate)
                except (OSError, RuntimeError, UnsafeLayout) as exc:
                    raise UnsafeLayout('Codex executable target or parent missing or unsafe (ownership/group/world write); '
                                       'install a verified private binary outside NVM (docs/UPDATES.md)') from exc
                if candidate.parent == Path.home() / '.local/burnstrip-codex/bin' and found != candidate:
                    raise UnsafeLayout('Use a standalone Codex binary, not a symlink, in the dedicated directory')
                if found.relative_to(Path.home()).parts[0] not in ('bin', '.local', '.npm-global', '.nvm', '.cargo'):
                    raise UnsafeLayout('Keep Codex symlink targets in a supported installation tree')
                if not os.access(found, os.X_OK):
                    raise UnsafeLayout('Make the local Codex CLI executable')
        if not found:
            raise UnsafeLayout('Install Codex in a supported local bin directory')
        return str(found)

    def panel(self) -> tuple[Path | None, tuple[Path, ...]]:
        types = None
        if self.types:
            types = directory(self.types, rf'(?:{LIB}|\.local/share)/girepository-1.0')
            owned(types / TYPE)
            if not (types / TYPE).is_file() or (types / TYPE).stat().st_nlink != 1:
                raise UnsafeLayout('Use a regular Ayatana typelib')
        lib = directory(self.libraries, LIB) if self.libraries else None
        if not lib and types and types.parent != Path.home() / '.local/share':
            lib = types.parent
        files = []
        if lib:
            for name in ('libdbusmenu-glib.so.4', 'libdbusmenu-gtk3.so.4', 'libayatana-ido3-0.4.so.0',
                         'libayatana-indicator3.so.7', APP):
                if os.path.lexists(lib / name):
                    target = local_file(lib / name)
                    if target.parent != lib or not re.fullmatch(re.escape(name) + r'(?:\.[0-9]+)*', target.name):
                        raise UnsafeLayout('Keep Ayatana libraries in the selected directory')
                    files.append(target)
            if self.libraries and not (lib / APP).is_file():
                raise UnsafeLayout('Missing local AyatanaAppIndicator3 library')
        return types, tuple(files)

    def check_paths(self) -> None:
        problems = []
        for label, check in (('Codex', self.codex), ('Ayatana typelib/library', self.panel)):
            try:
                check()
            except UnsafeLayout as exc:
                problems.append(f'{label}: {exc}')
            except (OSError, RuntimeError):
                problems.append(f'{label}: check missing files, permissions and links (docs/UPDATES.md)')
        if problems:
            raise UnsafeLayout('\n'.join(problems))

    def probe(self) -> None:
        self.check_paths()
        try:
            subprocess.run(['/usr/bin/python3', '-EsB', '-m', 'burnstrip.updates.probe'],
                           input=self.encode(), check=True, timeout=10, capture_output=True,
                           env={'HOME': str(Path.home()), 'PATH': '/usr/bin:/bin'})
        except (OSError, subprocess.SubprocessError) as exc:
            raise UnsafeLayout('Panel probe failed: check GTK, Pillow and Ayatana typelib/shared libraries') from exc


def configured(root: Path) -> Dependencies:
    bootstrap = root / 'bootstrap/burnstrip'
    legacy = private_file(bootstrap / 'version.py') == b"VERSION = '1.3.0'\n"
    record = root / 'dependencies'
    backups = {name for name in (CODEX, PANEL) if os.path.lexists(root / name)}
    try:
        record.lstat()
    except FileNotFoundError:
        if legacy and not backups and not os.path.lexists(bootstrap / 'updates/dependencies.py'):
            return Dependencies()
        raise UnsafeLayout('Missing managed dependencies; restore the original migration data') from None
    deps = Dependencies.decode(private_file(record))
    if (legacy or bool(deps.bins) != (CODEX in backups)
            or bool(deps.types or deps.libraries) != (PANEL in backups)):
        raise UnsafeLayout('Dependency record does not match the original installation')
    return deps


def inspect_dropins(unit: Path, reported: str) -> tuple[Dependencies, dict[Path, bytes]]:
    folder = unit.with_suffix('.service.d')
    paths = []
    if os.path.lexists(folder):
        try:
            owned(folder.parent)
            if not stat.S_ISDIR(folder.lstat().st_mode):
                raise UnsafeLayout('Use a physical directory')
        except (OSError, UnsafeLayout) as exc:
            raise UnsafeLayout('Check drop-in directory and parents: use physical user-owned directories '
                               'without group/world write') from exc
        problems = []
        try:
            owned(folder)
        except UnsafeLayout as exc:
            problems.append(f'Burnstrip drop-in directory: {exc}')
        for name in (CODEX, PANEL):
            path = folder / name
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                    or info.st_size > 4096 or info.st_mode & 0o022):
                problems.append(f'{path.name}: restore a small user-owned regular file without group/world write')
        if problems:
            problems.append('Codex and Ayatana paths not checked. Review private Codex outside NVM and '
                            'Ayatana typelib setup in docs/UPDATES.md; rerun preflight.')
            raise UnsafeLayout('\n'.join(problems))
        paths = sorted(p for p in folder.iterdir() if p.name.endswith('.conf'))
    if reported.split() != list(map(str, paths)) or any(p.name not in (CODEX, PANEL) for p in paths):
        raise UnsafeLayout('Unsupported or stale systemd overrides; review DropInPaths before migrating')
    originals = {}
    values = {}
    for path in paths:
        owned(path)
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 4096:
            raise UnsafeLayout('Use small regular dependency drop-ins')
        originals[path] = raw = path.read_bytes()
        error = UnsafeLayout(f'Check {path.name}: only documented [Service] Environment assignments supported')
        if not re.fullmatch(rb'[\x20-\x7e\t\n]+', raw):
            raise error
        lines = [s.strip(' \t') for s in raw.decode('ascii').split('\n')]
        lines = [s for s in lines if s and not s.startswith(('#', ';'))]
        if len(lines) < 2 or lines[0] != '[Service]' or b'\\' in raw:
            raise error
        allowed = ('PATH',) if path.name == CODEX else ('GI_TYPELIB_PATH', 'LD_LIBRARY_PATH')
        for line in lines[1:]:
            match = re.fullmatch(r'''Environment\s*=\s*(["']?)([A-Z_]+)=([%a-zA-Z0-9_./:-]+)\1''', line)
            if not match or match[2] not in allowed or match[2] in values:
                raise error
            values[match[2]] = ':'.join(str(Path.home()) + p[2:] if p.startswith('%h/') else p
                                        for p in match[3].split(':'))
    deps = Dependencies(values.get('PATH', ''), values.get('GI_TYPELIB_PATH', ''), values.get('LD_LIBRARY_PATH', ''))
    if len(deps.encode()) > 8192:
        raise UnsafeLayout('Shorten dependency paths')
    return deps, originals
