import argparse
import getpass
import hashlib
import io
import json
import os
import stat
import subprocess
import tarfile
import tempfile
from collections.abc import Mapping
from pathlib import Path

from ..version import VERSION
from .verification import _stage, _MAX_BYTES
from .versions import parse


def archive(files: Mapping[str, bytes]) -> bytes:
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode='w', format=tarfile.USTAR_FORMAT) as tar:
        for name, data in sorted(files.items()):
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            entry.mode = 0o600
            tar.addfile(entry, io.BytesIO(data))
    if output.tell() > _MAX_BYTES:
        raise ValueError('Release too large')
    return output.getvalue()


def git(*args: str) -> bytes:
    return subprocess.check_output(['/usr/bin/git', '--no-optional-locks', '--no-replace-objects',
                                    *args], timeout=15)


def package(tag: str) -> bytes:
    parse(tag)
    if len(tag) > 128 or tag != 'v' + VERSION or Path.cwd() != Path(__file__).resolve().parents[2]:
        raise ValueError('Expected the release checkout root and matching version')
    commit = git('rev-parse', '--verify', f'refs/tags/{tag}^{{commit}}').decode().strip()
    if git('rev-parse', 'HEAD').decode().strip() != commit or git('status', '--porcelain', '-uall'):
        raise ValueError('Expected a clean exact tag')
    return archive(source_files(commit))


def source_files(commit: str) -> dict[str, bytes]:
    files = {}
    for line in git('ls-tree', '-rz', commit, '--', 'ai_usage_tracker', 'assets/providers',
                    'assets/ai-usage-tracker.png', 'LICENSE', 'NOTICE', 'docs/UPDATES.md').split(b'\0')[:-1]:
        metadata, name = line.decode('ascii').split('\t')
        mode, kind, oid = metadata.split()
        if mode not in ('100644', '100755') or kind != 'blob':
            raise ValueError('Expected regular files')
        files[name] = git('cat-file', 'blob', oid)
    if files['ai_usage_tracker/version.py'] != f"VERSION = '{VERSION}'\n".encode():
        raise ValueError('Unexpected version file')
    return files


def private_file(path: Path) -> bytes:
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
            or info.st_mode & 0o077 or info.st_size > 8192):
        raise ValueError('Expected private user-owned file')
    return path.read_bytes()


def manifest_bytes(tag: str, data: bytes) -> bytes:
    return json.dumps(dict(repository='blackbxdev/ai-usage-tracker', tag=tag, artifact=f'ai-usage-tracker-{tag}.tar',
                           size=len(data), sha256=hashlib.sha256(data).hexdigest()),
                      sort_keys=True, separators=(',', ':')).encode()


def sign(tag: str, data: bytes, secret: Path, output: Path) -> None:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    parse(tag)
    if secret.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        raise ValueError('Keep the private key outside the repository')
    with tempfile.TemporaryDirectory() as tmp:
        _stage(bytearray(data), Path(tmp))
        if (Path(tmp) / 'ai_usage_tracker/version.py').read_bytes() != f"VERSION = '{tag[1:]}'\n".encode():
            raise ValueError('Tag mismatch')
    encrypted = private_file(secret)
    if not encrypted.startswith(b'-----BEGIN ENCRYPTED PRIVATE KEY-----'):
        raise ValueError('Encrypted PKCS8 PEM required')
    key = serialization.load_pem_private_key(encrypted, getpass.getpass().encode())
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError('Expected Ed25519')
    name = f'ai-usage-tracker-{tag}.tar'
    manifest = manifest_bytes(tag, data)
    output.mkdir(0o700)
    (output / name).write_bytes(data)
    (output / (name + '.json')).write_bytes(manifest)
    (output / (name + '.sig')).write_bytes(key.sign(manifest))
    public = key.public_key()
    saved = (output / (name + '.json')).read_bytes()
    public.verify((output / (name + '.sig')).read_bytes(), saved)
    if saved != manifest or (output / name).read_bytes() != data:
        raise OSError('Output mismatch')
    print(public.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex())


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('tag')
    parser.add_argument('secret', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    sign(args.tag, package(args.tag), args.secret, args.output)
