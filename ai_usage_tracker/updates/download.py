import io
from contextlib import closing
from http.client import HTTPSConnection, HTTPException
from time import monotonic
from urllib.parse import urlsplit

from . import keyless
from .verification import ReleaseBundle, _signed_artifact
from .versions import parse


def fetch(name: str, limit: int) -> bytes:
    tag = name.removeprefix('ai-usage-tracker-').split('.tar')[0]
    parse(tag)
    host = 'github.com'
    path = f'/blackbxdev/ai-usage-tracker/releases/download/{tag}/{name}'
    return _transfer(host, path, limit)


def _transfer(host: str, path: str, limit: int) -> bytes:
    deadline = monotonic() + 35
    for hop in range(2):
        with closing(HTTPSConnection(host, timeout=5)) as connection:
            connection.request('GET', path, headers={'User-Agent': 'AI Usage Tracker'})
            with connection.getresponse() as response:
                if host == 'github.com' and not hop and response.status in (302, 303, 307):
                    location = response.getheader('Location', '')
                    url = urlsplit(location)
                    if (len(location) > 8192 or not location.isascii() or '\\' in location
                            or any(ord(c) <= 32 or ord(c) == 127 for c in location)
                            or url.scheme != 'https' or url.netloc != 'release-assets.githubusercontent.com'
                            or not url.path.startswith('/github-production-release-asset/') or url.fragment):
                        raise ValueError('Invalid CDN handoff')
                    host = url.netloc
                    path = url.path + ('?' + url.query if url.query else '')
                    continue
                if response.status != 200 or response.getheader('Content-Encoding'):
                    raise OSError('Asset unavailable')
                data = bytearray()
                while monotonic() < deadline and len(data) <= limit:
                    chunk = response.read1(min(65536, limit + 1 - len(data)))
                    if not chunk:
                        if response.length not in (None, 0):
                            raise OSError('Truncated asset')
                        return bytes(data)
                    data.extend(chunk)
    raise OSError('Asset exceeded limits')


def bundle(tag: str, pin: bytes) -> ReleaseBundle:
    parse(tag)
    name = f'ai-usage-tracker-{tag}.tar'
    try:
        suffix, limit = ('.sigstore.json', keyless.LIMIT) if pin == keyless.POLICY else ('.sig', 64)
        metadata = ReleaseBundle(fetch(name + '.json', 4096), fetch(name + suffix, limit), name, io.BytesIO())
        size, _ = _signed_artifact(tag, metadata, pin)
        return ReleaseBundle(metadata.manifest, metadata.signature, name, io.BytesIO(fetch(name, size)))
    except HTTPException as exc:
        raise OSError('Asset transfer failed') from exc
