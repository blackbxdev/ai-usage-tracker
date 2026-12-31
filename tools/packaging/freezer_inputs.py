import json
import re
import stat
import sys
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Final, TypedDict

from tools.packaging.preflight import PreflightError, artifact_name

REPORT: Final = 'freezer-inputs.json'
Inputs = list[tuple[str, str, str]]


class Entry(TypedDict):
    name: str
    kind: str


def _entries(rows: Inputs, base: str) -> list[Entry]:
    if type(rows) is not list or not 1 <= len(rows) <= 10000:
        raise PreflightError('Invalid freezer input count')
    kinds = (base, base + '-1', base + '-2')
    seen: set[str] = set()
    entries: list[Entry] = []
    for row in rows:
        if type(row) is not tuple or len(row) != 3 or any(type(field) is not str for field in row):
            raise PreflightError('Invalid freezer input record')
        name, source, kind = row
        if (kind not in kinds or not 1 <= len(source) <= 8192 or '\0' in source
                or len(name) > 255 or not name.isascii() or not all(part.isidentifier() for part in name.split('.'))
                or name.lower() in seen or name.lower() == 'frozen_probe'):
            raise PreflightError('Invalid or ambiguous freezer input')
        seen.add(name.lower())
        entries.append({'name': name, 'kind': kind})
    return entries


@dataclass(frozen=True, slots=True)
class Build:
    target: str
    tag: str

    def encode(self, pure: Inputs, scripts: Inputs) -> bytes:
        artifact = artifact_name(self.target, self.tag)
        version = metadata.version('PyInstaller')
        if not re.fullmatch(r'[0-9]{1,5}(?:\.[0-9]{1,5}){2}', version):
            raise PreflightError('Invalid freezer version')
        modules = sorted(_entries(pure, 'PYMODULE'), key=lambda entry: entry['name'])
        ordered = _entries(scripts, 'PYSOURCE')
        if ordered[-1]['name'] != 'launcher' or len(modules) + len(ordered) > 10000:
            raise PreflightError('Unexpected desktop freezer inputs')
        report = {
            'schema': 1, 'role': 'desktop-freezer-inputs', 'target': self.target, 'tag': self.tag,
            'artifact': artifact, 'python': '.'.join(map(str, sys.version_info[:3])), 'pyinstaller': version,
            'counts': {'pyz': len(modules), 'scripts': len(ordered)}, 'pyz': modules, 'scripts': ordered,
        }
        return (json.dumps(report, sort_keys=True, separators=(',', ':')) + '\n').encode('ascii')


def publish(work: Path, dist: Path, report: bytes) -> None:
    if not work.is_absolute() or dist.name != 'dist' or work != dist.parent / 'work/desktop':
        raise PreflightError('Unexpected freezer workspace')
    try:
        for directory in (work, *work.parents, dist):
            info = directory.lstat()
            if (not stat.S_ISDIR(info.st_mode) or '..' in directory.parts
                    or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise PreflightError('Unsafe freezer workspace')
        with NamedTemporaryFile(dir=work, delete_on_close=False) as stream:
            stream.write(report)
            stream.flush()
            (work / REPORT).hardlink_to(stream.name)
    except OSError:
        raise PreflightError('Cannot publish freezer inputs') from None
