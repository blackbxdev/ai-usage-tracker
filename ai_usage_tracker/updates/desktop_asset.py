"""Check desktop asset content, not provenance or permission to install."""

import hashlib
import re
from typing import BinaryIO, Final

MAX_ASSET_BYTES: Final = 512 * 1024**2
_CHUNK_BYTES: Final = 64 * 1024


class DesktopAssetError(ValueError):
    """Invalid expectations, malformed stream data or an integrity mismatch."""


def verify_asset(stream: BinaryIO, expected_size: int, expected_sha256: str) -> None:
    """Check from the current position through EOF against independently authenticated metadata.

    The caller owns the stream. Read errors propagate unchanged.
    """
    if type(expected_size) is not int or not 1 <= expected_size <= MAX_ASSET_BYTES:
        raise DesktopAssetError('Invalid asset size')
    if type(expected_sha256) is not str or not re.fullmatch('[0-9a-f]{64}', expected_sha256):
        raise DesktopAssetError('Invalid asset digest')

    digest = hashlib.sha256()
    remaining = expected_size
    while remaining:
        limit = min(remaining, _CHUNK_BYTES)
        chunk = stream.read(limit)
        if type(chunk) is not bytes or len(chunk) > limit:
            raise DesktopAssetError('Invalid asset read')
        if not chunk:
            raise DesktopAssetError('Truncated asset')
        digest.update(chunk)
        remaining -= len(chunk)

    extra = stream.read(1)
    if type(extra) is not bytes or extra:
        raise DesktopAssetError('Expected end of asset')
    if digest.hexdigest() != expected_sha256:
        raise DesktopAssetError('Asset digest mismatch')
