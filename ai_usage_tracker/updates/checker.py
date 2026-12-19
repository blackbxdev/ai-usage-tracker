import http.client
import json
import math
import time
from contextlib import closing
from dataclasses import dataclass
from email.message import Message
from email.utils import parsedate_to_datetime

from .versions import parse

_MAX_BYTES = 256 * 1024


@dataclass(frozen=True, slots=True)
class Release:
    tag: str
    notes: str
    url: str


class UpdateError(Exception):
    """Failed check with a server-requested minimum delay in seconds."""

    def __init__(self, retry_after: int = 0) -> None:
        super().__init__('Could not check for updates')
        self.retry_after = retry_after


def _retry_delay(headers: Message) -> int:
    now = time.time()
    reset = headers.get('X-RateLimit-Reset', '').strip()
    retry = headers.get('Retry-After', '').strip()
    delay = 0
    if reset.isdecimal() and len(reset) <= 12:
        delay = max(0, math.ceil(int(reset) - now))
    if retry.isdecimal() and len(retry) <= 12:
        return max(delay, int(retry))
    if retry:
        try:
            deadline = parsedate_to_datetime(retry)
            if deadline.tzinfo is not None:
                return max(delay, math.ceil(deadline.timestamp() - now))
        except (ValueError, OverflowError, OSError):
            return delay
    return delay


def _release(raw: bytes) -> Release:
    if len(raw) > _MAX_BYTES:
        raise UpdateError()
    data = json.loads(raw.decode('utf-8'))
    if not isinstance(data, dict) or data.get('draft') is not False or data.get('prerelease') is not False:
        raise UpdateError()
    tag = data.get('tag_name')
    if not isinstance(tag, str):
        raise UpdateError()
    parse(tag)
    notes = data.get('body')
    if notes is None:
        notes = ''
    if not isinstance(notes, str) or '\x00' in notes:
        raise UpdateError()
    notes.encode('utf-8')  # Reject unpaired JSON surrogates before GTK or persistence.
    return Release(tag, notes, f'https://github.com/blackbxdev/ai-usage-tracker/releases/tag/{tag}')


def fetch_latest() -> Release:
    """Fetch stable metadata once. The controller compares the tag to the installed version."""
    try:
        with closing(http.client.HTTPSConnection('api.github.com', timeout=5)) as connection:
            connection.request(
                'GET', '/repos/blackbxdev/ai-usage-tracker/releases/latest',
                headers={'User-Agent': 'AI Usage Tracker', 'Accept': 'application/vnd.github+json'},
            )
            with closing(connection.getresponse()) as response:
                if response.status != 200:
                    raise UpdateError(_retry_delay(response.headers))
                return _release(response.read(_MAX_BYTES + 1))
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        raise UpdateError() from None
