import base64
import hashlib
import json
import re
from dataclasses import asdict, dataclass
from http.client import HTTPException

from . import download, keyless, verification
from .versions import order

REPO = 'blackbxdev/ai-usage-tracker'
FEED = f'/{REPO}/refs/heads/beta-feed/'


@dataclass(frozen=True, slots=True)
class Build:
    tag: str
    commit: str
    size: int
    sha256: str
    notes: str
    schema: int = 1
    channel: str = 'beta'
    repository: str = REPO
    ref: str = 'refs/heads/develop'

    def __post_init__(self) -> None:
        if (order(self.tag)[3] != 0 or self.channel != 'beta' or self.repository != REPO
                or self.ref != 'refs/heads/develop' or type(self.schema) is not int or self.schema != 1
                or type(self.size) is not int or not 0 < self.size <= verification._MAX_BYTES
                or not re.fullmatch('[0-9a-f]{40}', self.commit) or not re.fullmatch('[0-9a-f]{64}', self.sha256)
                or not isinstance(self.notes, str) or '\0' in self.notes or not 0 < len(self.notes.encode()) <= 8192):
            raise ValueError('Invalid beta manifest')

    @property
    def artifact(self) -> str:
        return f'{self.tag}-{self.commit}.tar'

    def encode(self) -> bytes:
        return json.dumps(asdict(self), sort_keys=True, ensure_ascii=False).encode()

    def verify(self, data: bytes, proof: bytes) -> None:
        if len(data) != self.size or hashlib.sha256(data).hexdigest() != self.sha256:
            raise ValueError('Beta archive mismatch')
        keyless.verify_beta(data, proof, self.commit)


def fetch(name: str, limit: int) -> bytes:
    try:
        return download._transfer('raw.githubusercontent.com', FEED + name, limit)
    except HTTPException as exc:
        raise OSError('Beta transfer failed') from exc


def latest() -> Build:
    raw = fetch('latest.json', 128 << 10)
    try:
        envelope = json.loads(raw)
        if not isinstance(envelope, list) or len(envelope) != 2 or not all(isinstance(x, str) for x in envelope):
            raise ValueError('Invalid beta envelope')
        manifest, proof = envelope
        data = base64.b64decode(manifest, validate=True)
        build = Build(**json.loads(data))
        if build.encode() != data:
            raise ValueError('Expected canonical manifest')
        keyless.verify_beta(data, base64.b64decode(proof, validate=True), build.commit)
        return build
    except (TypeError, RecursionError) as exc:
        raise ValueError('Invalid beta feed') from exc


def artifact(build: Build) -> bytearray:
    data = fetch(build.artifact, build.size)
    build.verify(data, fetch(build.artifact + '.sigstore.json', keyless.LIMIT))
    return bytearray(data)
