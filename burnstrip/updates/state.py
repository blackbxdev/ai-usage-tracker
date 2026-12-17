"""Private update cache. Never persist or accept a launch URL."""

from collections.abc import Callable
from dataclasses import asdict, dataclass, replace

from .. import config
from ..paths import state_dir

type Parse = Callable[[str], tuple[int, int, int]]
DAY = 86400


@dataclass(frozen=True, slots=True)
class State:
    last_checked: int | None = None
    last_success: int | None = None
    retry_at: int = 0
    tag: str = ''
    notes: str = ''
    notified: str = ''
    skipped: str = ''
    remind_at: int = 0
    reminded: str = ''

    def save(self) -> None:
        try:
            config.write_document(state_dir() / 'updates.json', asdict(self), replace=True)
        except (OSError, config.ConfigError):
            # A read-only state directory must not interrupt provider polling.
            return

    def adjusted(self, now: int) -> 'State':
        """Rebase future observations after a backwards wall-clock jump."""
        checked = self.last_checked
        result = self
        if checked is not None and checked > now:
            result = replace(self, last_checked=now,
                             last_success=min(now, self.last_success) if self.last_success is not None else None,
                             retry_at=now + self.retry_at - checked if self.retry_at else 0)
        if result.remind_at > now + DAY:
            result = replace(result, remind_at=now + DAY)
        return result


def load(parse: Parse) -> State:
    try:
        raw = config.read_document(state_dir() / 'updates.json')
        if raw.keys() != asdict(State()).keys():
            return State()

        def timestamp(key: str) -> int:
            value = raw[key]
            if type(value) is not int or not 0 <= value <= 253402300799:
                raise config.ConfigError('Invalid update timestamp')
            return value

        def tag(key: str) -> str:
            value = raw[key]
            if not isinstance(value, str):
                raise config.ConfigError('Invalid update tag')
            if value:
                parse(value)
            return value

        notes = raw['notes']
        if not isinstance(notes, str) or '\x00' in notes or len(notes.encode()) > 65536:
            return State()
        checked = timestamp('last_checked')
        success = timestamp('last_success') if raw['last_success'] is not None else None
        retry = timestamp('retry_at')
        latest = tag('tag')
        if (bool(latest) != (success is not None) or (success is not None and success > checked)
                or (retry and retry < checked + 3600) or (not retry and success != checked)):
            return State()
        return State(checked, success, retry, latest, notes, tag('notified'), tag('skipped'),
                     timestamp('remind_at'), tag('reminded'))
    except (OSError, ValueError):
        return State()
