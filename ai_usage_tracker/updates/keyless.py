"""Fixed Sigstore public-good policy. Never resolve tools or roots from a release."""

import hashlib
import io
import os
import subprocess
import tempfile
import zipfile
from pathlib import Path

ISSUER = 'https://token.actions.githubusercontent.com'
IDENTITY = 'https://github.com/blackbxdev/ai-usage-tracker/.github/workflows/release.yml@refs/heads/main'
BETA_IDENTITY = 'https://github.com/blackbxdev/ai-usage-tracker/.github/workflows/beta.yml@refs/heads/develop'
COSIGN = '318a99ade4156a0c4113aa983b46c0a0830fa7896a096c63121ee47b610a94c6'
WHEEL = 'df10bc2b87b821df0922405377305b875894e6ce6007175b3eddb3bcc9b23cfa'
ROOT_ENTRY = 'sigstore/_store/https%3A%2F%2Ftuf-repo-cdn.sigstore.dev/trusted_root.json'
POLICY = f'sigstore-v1\n{ISSUER}\n{IDENTITY}\n{COSIGN}\n{WHEEL}\n'.encode()
LIMIT = 65536


class Unavailable(ValueError):
    def __str__(self) -> str:
        return ('Check Cosign 3.1.6 linux-amd64 and Sigstore 4.6.0 wheel in '
                '~/.local/share/ai-usage-tracker-verifier (docs/UPDATES.md).')


def dependencies() -> tuple[Path, bytes]:
    base = Path.home() / '.local/share/ai-usage-tracker-verifier'
    binary = base / 'cosign'
    wheel = base / 'sigstore.whl'
    try:
        for path in (base, binary, wheel):
            info = path.lstat()
            if path.resolve() != path or info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise Unavailable
        if (not binary.is_file() or not os.access(binary, os.X_OK) or binary.stat().st_size > 256 << 20
                or not wheel.is_file() or wheel.stat().st_size > 4 << 20):
            raise Unavailable
        with binary.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != COSIGN:
                raise Unavailable
        data = wheel.read_bytes()
        if hashlib.sha256(data).hexdigest() != WHEEL:
            raise Unavailable
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            return binary, package.read(ROOT_ENTRY)
    except (OSError, KeyError, zipfile.BadZipFile) as exc:
        raise Unavailable from exc


def verify(manifest: bytes, proof: bytes, *, commit: str | None = None) -> None:
    if not 0 < len(manifest) <= 4096 or not 0 < len(proof) <= LIMIT:
        raise ValueError('Invalid Sigstore input length')
    _verify(manifest, proof, commit, beta=False)


def verify_beta(data: bytes, proof: bytes, commit: str) -> None:
    import re
    if not re.fullmatch('[0-9a-f]{40}', commit) or not data or not 0 < len(proof) <= LIMIT:
        raise ValueError('Invalid beta proof')
    _verify(data, proof, commit, beta=True)


def _verify(manifest: bytes, proof: bytes, commit: str | None, *, beta: bool) -> None:
    binary, root = dependencies()
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        (directory / 'manifest').write_bytes(manifest)
        (directory / 'bundle.json').write_bytes(proof)
        (directory / 'root.json').write_bytes(root)
        command = [str(binary), 'verify-blob', '--bundle', 'bundle.json', '--trusted-root', 'root.json',
                   '--certificate-identity', BETA_IDENTITY if beta else IDENTITY, '--certificate-oidc-issuer', ISSUER,
                   '--certificate-github-workflow-ref', 'refs/heads/develop' if beta else 'refs/heads/main',
                   '--certificate-github-workflow-repository', 'blackbxdev/ai-usage-tracker',
                   '--certificate-github-workflow-trigger', 'push' if beta else 'workflow_dispatch']
        if commit:
            command.extend(['--certificate-github-workflow-sha', commit])
        try:
            subprocess.run([*command, 'manifest'], cwd=directory, env={'HOME': tmp, 'PATH': '/usr/bin:/bin'},
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           check=True, timeout=15)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError('Sigstore verification failed') from exc
