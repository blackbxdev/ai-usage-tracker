import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Final, Never, TypedDict

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ai_usage_tracker.version import VERSION
from tools.packaging import inventory, package_evidence, preflight
from tools.packaging.preflight import PreflightError


class Wheel(TypedDict):
    name: str
    version: str
    filename: str
    sha256: str


MACOS_15: Final = r'macosx_(?:10_(?:[4-9]|1[0-6])|1[1-5]_0)_'
PLATFORM: Final = {
    'windows-x64': ('AMD64', 'win_amd64'),
    'macos-x64': ('x86_64', MACOS_15 + r'(?:universal2|x86_64)'),
    'macos-arm64': ('arm64', MACOS_15 + r'universal2|macosx_1[1-5]_0_arm64'),
}


def invalid_number(_: str) -> Never:
    raise PreflightError('Unexpected JSON number')


def read(path: Path, limit: int) -> bytes:
    before = package_evidence._input(path)
    if before.st_size > limit:
        raise PreflightError('Oversize report')
    with path.open('rb') as stream:
        if not os.path.samestat(before, os.fstat(stream.fileno())):
            raise PreflightError('Replaced report')
        raw = stream.read(limit + 1)
    after = package_evidence._input(path)
    if (not os.path.samestat(before, after) or before.st_mtime_ns != after.st_mtime_ns
            or before.st_size != len(raw) or after.st_size != len(raw)):
        raise PreflightError('Changed report')
    return raw


def normalized(name: str) -> str:
    if not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9._-]{0,98}[A-Za-z0-9])?', name):
        raise PreflightError('Invalid package name')
    return re.sub('[-_.]+', '-', name).lower()


def pins(target: str) -> dict[str, str]:
    platform = preflight.PLATFORMS[target.split('-')[0]]
    required = {}
    for file in ('tools/packaging/requirements-freeze.txt', 'tools/ci/desktop.txt'):
        for line in (preflight.ROOT / file).read_text(encoding='utf-8').splitlines():
            pin = preflight.PIN.fullmatch(line.strip())
            if pin and pin['platform'] in (None, platform):
                required[pin['package']] = line.split('==')[1].split(';')[0].split('#')[0].strip()
    return required


def downloads(raw: bytes, target: str) -> list[Wheel]:
    data = json.loads(raw.decode(), object_pairs_hook=package_evidence._unique,
                      parse_constant=invalid_number, parse_float=invalid_number)
    if not isinstance(data, dict) or data['version'] != '1' or not isinstance(data['install'], list):
        raise PreflightError('Invalid pip report')
    machine, wheel_platform = PLATFORM[target]
    environment = data.get('environment')
    if (not isinstance(environment, dict) or environment.get('python_version') != '3.12'
            or environment.get('sys_platform') != preflight.PLATFORMS[target.split('-')[0]]
            or environment.get('platform_machine') != machine):
        raise PreflightError('Resolver environment mismatch')
    if not 1 <= len(data['install']) <= 128:
        raise PreflightError('Unexpected wheel count')
    wheels: dict[str, Wheel] = {}
    hashes: set[str] = set()
    for item in data['install']:
        metadata = item['metadata']
        name = normalized(metadata['name'])
        version = metadata['version']
        download = item['download_info']
        archive = download['archive_info']
        digest = archive['hashes']['sha256']
        if (not re.fullmatch('[0-9a-f]{64}', digest) or digest in hashes or name in wheels
                or archive.get('hash', 'sha256=' + digest) != 'sha256=' + digest
                or item.get('is_direct', False) is not False
                or 'dir_info' in download or 'vcs_info' in download):
            raise PreflightError('Ambiguous archive')
        url = download['url']
        if len(url) > 2048 or not re.fullmatch(
                r'https://files\.pythonhosted\.org/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_.-]{1,255}', url):
            raise PreflightError('Unexpected download location')
        filename = url.rsplit('/', 1)[1]
        fields = filename.removesuffix('.whl').split('-')
        if (not filename.endswith('.whl') or len(fields) != 5 or normalized(fields[0]) != name
                or fields[1] != version or not re.fullmatch(r'[0-9]+(?:\.[0-9]+)*(?:\.post[0-9]+)?', version)
                or not re.fullmatch(r'(?:py2\.py3|py3|py312)-none|cp3(?:[789]|1[012])-abi3|cp312-cp312',
                                    '-'.join(fields[2:4]))
                or not re.fullmatch('any|' + wheel_platform, fields[4])
                or (fields[4] == 'any' and fields[3] != 'none')):
            raise PreflightError('Unexpected wheel identity')
        wheels[name] = Wheel(name=name, version=version, filename=filename, sha256=digest)
        hashes.add(digest)
    return [wheels[key] for key in sorted(wheels)]


def record(target: str, root: Path) -> None:
    if root.resolve(strict=True) != root or target not in PLATFORM:
        raise PreflightError('Invalid job')
    names = [entry.name for entry in root.iterdir()]
    for key in ('inventory.json', 'pip-report.json', 'wheel-evidence.json'):
        expected = [] if key == 'wheel-evidence.json' else [key]
        if [n for n in names if n.casefold() == key] != expected:
            raise PreflightError('Unexpected report paths')
    run, attempt = os.environ['GITHUB_RUN_ID'], os.environ['GITHUB_RUN_ATTEMPT']
    if not all(re.fullmatch('[1-9][0-9]{0,19}', value) for value in (run, attempt)):
        raise PreflightError('Invalid run')
    raw = read(root / 'inventory.json', 16 << 20)
    manifest = json.loads(raw.decode(), object_pairs_hook=package_evidence._unique,
                          parse_constant=invalid_number, parse_float=invalid_number)
    revision = inventory.revision()
    tag = 'v' + VERSION
    required = pins(target)
    if (type(manifest['schema']) is not int or manifest['schema'] != 1 or manifest['target'] != target
            or manifest['revision'] != revision or manifest['tag'] != tag
            or manifest['intended_artifact'] != preflight.artifact_name(target, tag)
            or not isinstance(manifest['entries'], list) or not manifest['entries']
            or not required or manifest['build_inputs'] != required):
        raise PreflightError('Inventory mismatch')
    wheels = downloads(read(root / 'pip-report.json', 8 << 20), target)
    versions = {wheel['name']: wheel['version'] for wheel in wheels}
    if any(versions.get(normalized(name)) != version for name, version in required.items()):
        raise PreflightError('Missing pinned wheel')
    report = dict(schema=1, target=target, revision=revision, run_id=run, run_attempt=attempt,
                  inventory_sha256=hashlib.sha256(raw).hexdigest(), pip_reported_wheels=wheels)
    with (root / 'wheel-evidence.json').open('xb') as stream:
        stream.write((json.dumps(report, sort_keys=True, indent=2) + '\n').encode())


if __name__ == '__main__':
    try:
        _, job = sys.argv
        record(job, Path(os.environ['RUNNER_TEMP']))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
        sys.exit('Wheel evidence validation failed')
