"""Offline verification of a confirmed release. Never fetch, install or execute it."""

import ctypes
import hashlib
import json
import os
import re
import shutil
import tarfile
import tempfile
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Final

from ai_usage_tracker.version import VERSION

from . import keyless
from .versions import parse

# Bootstrap only through a trusted installation, never from release metadata.
_PUBLIC_KEY: Final[bytes | None] = None
_MAX_BYTES: Final = 32 * 1024 * 1024
_MAX_MEMBERS: Final = 2048
_BLOCK: Final = tarfile.BLOCKSIZE
_RENAME_NOREPLACE: Final = 1


class VerificationError(Exception):
    """The release could not be authenticated or safely staged."""


@dataclass(frozen=True, slots=True)
class ReleaseBundle:
    """Detached Ed25519 signature or Sigstore bundle; caller owns stream."""

    manifest: bytes
    signature: bytes
    artifact: str
    stream: BinaryIO


@dataclass(frozen=True, slots=True)
class VerifiedRelease:
    tag: str
    directory: Path


def has_pin() -> bool:
    return isinstance(_PUBLIC_KEY, bytes) and len(_PUBLIC_KEY) == 32


def _authenticate(bundle: ReleaseBundle, pin: bytes | None = None) -> None:
    trusted = _PUBLIC_KEY if pin is None else pin
    if pin == keyless.POLICY:
        try:
            return keyless.verify(bundle.manifest, bundle.signature)
        except (OSError, ValueError) as exc:
            raise VerificationError('Sigstore verification failed') from exc
    if not isinstance(trusted, bytes) or len(trusted) != 32:
        raise VerificationError('No trusted release key')
    if not 0 < len(bundle.manifest) <= 4096 or len(bundle.signature) != 64:
        raise VerificationError('Invalid manifest or signature length')
    try:
        from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        raise VerificationError('Ed25519 verification unavailable') from None
    try:
        key = Ed25519PublicKey.from_public_bytes(trusted)
        key.verify(bundle.signature, bundle.manifest)
    except (InvalidSignature, UnsupportedAlgorithm, ValueError):
        raise VerificationError('Release signature rejected') from None


def _signed_artifact(tag: str, bundle: ReleaseBundle, pin: bytes | None = None) -> tuple[int, str]:
    """Accept exactly one flat object with five distinct signed fields."""
    _authenticate(bundle, pin)
    try:
        from .versions import order
        parse(tag)  # Stable signatures never authorize a beta.
        newer = order(tag) > order('v' + VERSION)
        pairs = json.loads(bundle.manifest.decode('utf-8'), object_pairs_hook=tuple)
    except (ValueError, RecursionError):
        raise VerificationError('Invalid target or manifest') from None
    if not newer or bundle.artifact != f'ai-usage-tracker-{tag}.tar':
        raise VerificationError('Expected a newer stable release artifact')
    if not isinstance(pairs, tuple) or len(pairs) != 5:
        raise VerificationError('Invalid manifest fields')
    fields = dict(pairs)
    size = fields.get('size')
    digest = fields.get('sha256')
    if (fields.get('repository') != 'blackbxdev/ai-usage-tracker'
            or fields.get('tag') != tag or fields.get('artifact') != bundle.artifact
            or type(size) is not int or not 0 < size <= _MAX_BYTES
            or not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest)):
        raise VerificationError('Manifest does not match the confirmed release')
    return size, digest


def _verified_bytes(tag: str, bundle: ReleaseBundle, pin: bytes | None = None) -> bytearray:
    size, digest = _signed_artifact(tag, bundle, pin)
    data = bytearray()
    while len(data) < size:
        limit = min(65536, size - len(data))
        chunk = bundle.stream.read(limit)
        if not chunk or len(chunk) > limit:
            raise VerificationError('Invalid artifact length')
        data.extend(chunk)
    if bundle.stream.read(1) != b'' or hashlib.sha256(data).hexdigest() != digest:
        raise VerificationError('Artifact does not match signed manifest')
    return data


def _stage(data: bytearray, root: Path) -> None:
    # Decode one plain USTAR header at a time. No compression, sparse files,
    # extension records, archive-controlled permissions or link resolution.
    offset = 0
    seen: set[str] = set()
    has_file = False
    while offset + 2 * _BLOCK <= len(data):
        header = bytes(data[offset:offset + _BLOCK])
        if not any(header):
            if has_file and len(data) % _BLOCK == 0 and not any(memoryview(data)[offset:]):
                return
            break
        if len(seen) >= _MAX_MEMBERS or header[257:265] != tarfile.POSIX_MAGIC:
            raise VerificationError('Unsupported archive or too many members')
        member = tarfile.TarInfo.frombuf(header, 'ascii', 'strict')
        parts = member.name.split('/')
        if (member.type not in (tarfile.REGTYPE, tarfile.DIRTYPE) or member.linkname
                or member.name in seen or len(parts) > 16
                or any(not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.+-]*', p) for p in parts)):
            raise VerificationError('Unsafe archive member')
        seen.add(member.name)
        offset += _BLOCK
        end = offset + member.size
        if member.size < 0 or end > len(data) or (member.isdir() and member.size):
            raise VerificationError('Invalid archive member size')
        path = root.joinpath(*parts)
        if member.isdir():
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        else:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with path.open('xb') as output:
                os.fchmod(output.fileno(), 0o600)
                output.write(memoryview(data)[offset:end])
                output.flush()
                os.fsync(output.fileno())
            has_file = True
        offset = (end + _BLOCK - 1) // _BLOCK * _BLOCK
    raise VerificationError('Empty or malformed archive')


def _publish(parent_fd: int, temporary: Path, tag: str) -> None:
    def fail(error: OSError) -> None:
        raise error

    for _, _, _, fd in os.fwalk(temporary.name, topdown=False, onerror=fail, dir_fd=parent_fd):
        os.fchmod(fd, 0o700)
        os.fsync(fd)

    # Ordinary rename can overwrite an empty directory even after an existence check.
    try:
        rename = ctypes.CDLL(None).renameat2
    except AttributeError:
        raise VerificationError('Atomic no-replace publication unavailable') from None
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if rename(parent_fd, os.fsencode(temporary.name), parent_fd, os.fsencode(tag), _RENAME_NOREPLACE):
        raise VerificationError('Cannot publish release without replacing an existing target')


def verify_and_stage(confirmed_tag: str, bundle: ReleaseBundle, parent: Path, *, pin: bytes | None = None) -> VerifiedRelease:
    """Publish to a new <tag> directory under the trusted private releases parent."""
    return publish_verified(confirmed_tag, _verified_bytes(confirmed_tag, bundle, pin), parent)


def publish_verified(confirmed_tag: str, data: bytearray, parent: Path) -> VerifiedRelease:
    from .versions import order
    order(confirmed_tag)
    try:
        with ExitStack() as resources:
            fd = os.open(parent, os.O_DIRECTORY | os.O_NOFOLLOW)
            resources.callback(os.close, fd)
            info = os.fstat(fd)
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise VerificationError('Expected a private staging directory')
            with ExitStack() as cleanup:
                directory = Path(tempfile.mkdtemp(prefix='release-', dir=parent))
                cleanup.callback(shutil.rmtree, directory)
                _stage(data, directory)
                _publish(fd, directory, confirmed_tag)
                cleanup.pop_all()
            os.fsync(fd)
            return VerifiedRelease(confirmed_tag, parent / confirmed_tag)
    except (OSError, tarfile.TarError, ValueError):
        raise VerificationError('Could not read or stage release') from None
