import hashlib
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Final, Never

from ai_usage_tracker.updates import desktop_index
from ai_usage_tracker.updates.desktop_asset import verify_asset
from tools.packaging import package_evidence
from tools.packaging.preflight import TARGETS, PreflightError, artifact_name


MAX_REPORT_BYTES: Final = 4096
MAX_INVENTORY_BYTES: Final = 16 * 1024**2


def _reject_constant(value: str) -> Never:
    raise PreflightError('Invalid JSON number')


def _read(path: Path, limit: int) -> bytes:
    size = package_evidence._input(path).st_size
    if size > limit:
        raise PreflightError('Oversized desktop metadata')
    with path.open('rb') as stream:
        raw = stream.read(size + 1)
    if len(raw) != size:
        raise PreflightError('Desktop metadata changed')
    return raw


def _metadata(raw: bytes, identity: Mapping[str, str]) -> Mapping[str, object]:
    try:
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=package_evidence._unique,
                          parse_constant=_reject_constant)
    except RecursionError as exc:
        raise PreflightError('Excessive JSON nesting') from exc
    if (not isinstance(data, dict) or type(data.get('schema')) is not int or data['schema'] != 1
            or any(data.get(key) != value for key, value in identity.items())):
        raise PreflightError('Desktop metadata does not match the expected build')
    return data


def _asset(directory: Path, filename: str, identity: Mapping[str, str]) -> desktop_index.Asset:
    if not isinstance(directory, Path) or directory.resolve(strict=True) != directory:
        raise PreflightError('Expected a canonical absolute staging directory')
    if {p.name for p in directory.iterdir()} != {'package-evidence.json', 'inventory.json', filename}:
        raise PreflightError('Expected exactly two reports and the named installer')

    report = _metadata(_read(directory / 'package-evidence.json', MAX_REPORT_BYTES), identity)
    if (report.keys() != {*identity, 'schema', 'filename', 'installer_bytes', 'installer_sha256', 'inventory_sha256'}
            or report['filename'] != filename):
        raise PreflightError('Invalid package evidence fields or filename')
    size, digest = report['installer_bytes'], report['installer_sha256']
    if type(size) is not int or type(digest) is not str:
        raise PreflightError('Invalid installer metadata')
    asset = desktop_index.Asset(filename, size, digest)

    raw = _read(directory / 'inventory.json', MAX_INVENTORY_BYTES)
    if report['inventory_sha256'] != hashlib.sha256(raw).hexdigest():
        raise PreflightError('Inventory digest mismatch')
    inventory = _metadata(raw, identity)
    entries = inventory.get('entries')
    if (inventory.get('intended_artifact') != filename or not isinstance(entries, list) or not entries
            or not all(isinstance(entry, dict) for entry in entries)):
        raise PreflightError('Invalid installer inventory')

    installer = directory / filename
    package_evidence._input(installer)
    with installer.open('rb') as stream:
        verify_asset(stream, asset.size, asset.sha256)
    return asset


def assemble(expected_tag: str, expected_revision: str, stages: Mapping[str, Path]) -> bytes:
    """Return canonical unsigned index bytes for an independently supplied tag and commit.

    Map each target to a caller-controlled, quiescent absolute directory containing
    only package-evidence.json, inventory.json and the final installer. This checks
    consistency only, not authentication, release approval or licensing.
    """
    if type(expected_revision) is not str or not re.fullmatch('[0-9a-f]{40}', expected_revision):
        raise PreflightError('Expected a full lowercase Git revision')
    if not isinstance(stages, Mapping) or stages.keys() != TARGETS.keys():
        raise PreflightError('Expected exactly three desktop targets')
    assets = {}
    for target in TARGETS:
        name = artifact_name(target, expected_tag)
        identity = {'target': target, 'tag': expected_tag, 'revision': expected_revision}
        assets[target] = _asset(stages[target], name, identity)
    return desktop_index.encode(desktop_index.DesktopIndex(expected_tag, expected_revision, assets))
