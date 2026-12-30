"""Canonical desktop installer metadata. Parsing does not authenticate an index."""

import json
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from types import MappingProxyType
from typing import Final, Literal

from .versions import order

REPOSITORY: Final = 'blackbxdev/ai-usage-tracker'
MAX_INDEX_BYTES: Final = 4096
MAX_ASSET_BYTES: Final = 512 * 1024**2
_EXTENSIONS: Final = MappingProxyType({'windows-x64': 'exe', 'macos-arm64': 'dmg', 'macos-x64': 'dmg'})


class DesktopIndexError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Asset:
    name: str
    size: int
    sha256: str

    def __post_init__(self) -> None:
        if type(self.name) is not str:
            raise DesktopIndexError('Invalid asset name')
        if type(self.size) is not int or not 1 <= self.size <= MAX_ASSET_BYTES:
            raise DesktopIndexError('Invalid asset size')
        if type(self.sha256) is not str or not re.fullmatch('[0-9a-f]{64}', self.sha256):
            raise DesktopIndexError('Invalid asset digest')


@dataclass(frozen=True, slots=True)
class DesktopIndex:
    tag: str
    commit: str
    assets: Mapping[str, Asset]

    def __post_init__(self) -> None:
        order(self.tag)
        if type(self.commit) is not str or not re.fullmatch('[0-9a-f]{40}', self.commit):
            raise DesktopIndexError('Invalid commit')
        if not isinstance(self.assets, Mapping):
            raise DesktopIndexError('Expected assets by target')
        assets = dict(self.assets)
        if assets.keys() != _EXTENSIONS.keys():
            raise DesktopIndexError('Expected exactly three desktop targets')
        for target, extension in _EXTENSIONS.items():
            expected = f'ai-usage-tracker-{self.tag}-{target}.{extension}'
            asset = assets[target]
            if type(asset) is not Asset or asset.name != expected:
                raise DesktopIndexError('Asset does not match tag and target')
        object.__setattr__(self, 'assets', MappingProxyType(assets))

    @property
    def channel(self) -> Literal['stable', 'beta']:
        return 'beta' if '-beta.' in self.tag else 'stable'

    @property
    def ref(self) -> str:
        return 'refs/heads/develop' if self.channel == 'beta' else 'refs/heads/main'

    @property
    def name(self) -> str:
        return f'ai-usage-tracker-{self.tag}-desktop.json'

    @property
    def proof_name(self) -> str:
        return self.name + '.sigstore.json'


def encode(index: DesktopIndex) -> bytes:
    """Return compact, key-sorted schema 1 UTF-8 without a trailing newline."""
    data = {'schema': 1, 'repository': REPOSITORY, 'channel': index.channel, 'ref': index.ref,
            'tag': index.tag, 'commit': index.commit,
            'assets': {target: asdict(asset) for target, asset in index.assets.items()}}
    return json.dumps(data, sort_keys=True, separators=(',', ':')).encode('utf-8')


def parse(raw: bytes) -> DesktopIndex:
    """Accept only canonical schema 1 bytes; raise ValueError on invalid input."""
    if type(raw) is not bytes or not 1 <= len(raw) <= MAX_INDEX_BYTES:
        raise DesktopIndexError('Invalid desktop index length or type')
    try:
        data = json.loads(raw.decode('utf-8'))
        entries = data['assets']
        if not isinstance(entries, dict):
            raise DesktopIndexError('Expected assets by target')
        assets = {target: Asset(**entry) for target, entry in entries.items()}
        index = DesktopIndex(data['tag'], data['commit'], assets)
    except DesktopIndexError:
        raise
    except (KeyError, TypeError, RecursionError, ValueError) as exc:
        raise DesktopIndexError('Invalid desktop index structure') from exc
    # Exact bytes enforce all derived fields and rule out duplicate keys at
    # every depth, extra fields, alternate escapes and noncanonical ordering.
    if raw != encode(index):
        raise DesktopIndexError('Expected canonical desktop index')
    return index
