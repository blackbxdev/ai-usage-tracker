"""Single-consumer notification policy. No desktop or provider access."""

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from math import isfinite
from pathlib import Path
from typing import assert_never

from .config import Config, ConfigError, Document, read_document, write_document
from .monitoring import Burn, History, Quota, Spending, analyze
from .paths import state_dir


@dataclass(frozen=True, slots=True)
class Alert:
    title: str
    body: str
    critical: bool = False
    recovery: bool = False


@dataclass(frozen=True, slots=True)
class _State:
    level: int
    last_sent: float

    @classmethod
    def parse(cls, key: str, data: Document) -> '_State':
        if key != 'openrouter-burn' and not re.fullmatch(
            r'codex:[0-9a-f]{16}:(?:exhausted|window:[1-9][0-9]{0,8})', key
        ):
            raise ConfigError('Invalid alert key')
        level, sent = data.get('level'), data.get('last_sent')
        if type(level) is not int or not 0 <= level <= 3:
            raise ConfigError('Invalid alert level')
        if not (type(sent) is int or type(sent) is float) or not 0 <= sent < 1e12:
            raise ConfigError('Invalid alert time')
        return cls(level, sent)


class AlertMonitor:
    """Call once per accepted result, never from a provider polling worker.

    Pass a synchronous deliver(Alert) callback; raise OSError on delivery failure.
    Use an isolated path for tests or demos. Only cooldowns survive restarts.
    """

    def __init__(self, deliver: Callable[[Alert], None], path: Path | None = None) -> None:
        self._deliver = deliver
        self._path = path if path is not None else state_dir() / 'alerts.json'
        self._history = History()
        self._states: dict[str, _State] = {}
        self.warning: str | None = None
        try:
            for key, record in read_document(self._path).items():
                if not isinstance(record, dict):
                    raise ConfigError('Invalid alert state')
                self._states[key] = _State.parse(key, record)
        except FileNotFoundError:
            return
        except (ConfigError, OSError):
            self._states.clear()
            self.warning = 'Saved alert state is unreadable; starting fresh.'

    def __call__(self, result: Spending | Quota, config: Config) -> Burn | None:
        """Return burn statistics even when notification delivery is muted."""
        before = self._states.copy()
        burn = None
        match result:
            case Spending():
                router = config['providers']['openrouter']
                if not router['enabled']:
                    self._history = History()
                    return None
                self._history, burn = analyze(self._history, result, router)
                if (burn and config['notifications']['enabled'] and router['alerts_enabled']
                        and burn.per_minute >= Decimal(router['burn_alert_per_minute'])):
                    # A quiet interval must not rearm a burst inside the cooldown.
                    alert = Alert('OpenRouter: high spending rate', f'${burn.per_minute:.2f}/min.', True)
                    self._transition('openrouter-burn', _State(1, result.fetched_at),
                                     router['cooldown_seconds'], alert)
            case Quota():
                codex = config['providers']['codex']
                if (codex['enabled'] and codex['alerts_enabled'] and config['notifications']['enabled']
                        and isfinite(result.fetched_at)):
                    self._quota(result, config)
            case unreachable:
                assert_never(unreachable)
        if self._states != before:
            payload: Document = {key: {'level': state.level, 'last_sent': state.last_sent}
                                 for key, state in self._states.items()}
            try:
                write_document(self._path, payload, replace=True)
            except (OSError, ConfigError):
                self.warning = 'Cannot save cooldowns; using memory until restart.'
        return burn

    def _transition(self, key: str, current: _State, cooldown: int, alert: Alert | None) -> bool:
        previous = self._states.get(key, _State(0, 0))
        elapsed = current.last_sent - previous.last_sent
        if current.level == 0:
            if not previous.level:
                return False
        elif current.level <= previous.level and 0 <= elapsed < cooldown:
            self._states[key] = _State(current.level, previous.last_sent)
            return False
        if alert is not None:
            try:
                self._deliver(alert)
            except OSError:
                self.warning = 'Notification delivery failed; retrying on the next reading.'
                return False
        if current.level:
            self._states[key] = current
        else:
            self._states.pop(key)
        return alert is not None

    def _quota(self, sample: Quota, config: Config) -> None:
        settings = config['providers']['codex']
        cooldown = settings['cooldown_seconds']
        recovery = config['notifications']['recovery']
        # Preserve migrated 16-hex account fingerprints, never persist raw labels.
        scope = sample.scope
        if not re.fullmatch('[0-9a-f]{16}', scope):
            scope = hashlib.sha256(scope.encode()).hexdigest()[:16]
        prefix = f'codex:{scope}:'
        exhaustion_sent = recovered = False
        for window in sample.windows:
            if not 0 < window.duration < 10**9 or not 0 <= window.remaining <= 100:
                continue
            level = window.level(settings)
            name = {604800: 'weekly', 18000: 'session'}.get(window.duration, f'{window.duration}s')
            status = 'recovered' if not level else 'exhausted' if level == 3 else 'low'
            alert = Alert(f'Codex: {name} allowance {status}', f'{window.remaining:g}% remaining.',
                          critical=level >= 2, recovery=not level)
            if self._transition(f'{prefix}window:{window.duration}', _State(level, sample.fetched_at),
                                cooldown, alert if level or recovery else None):
                exhaustion_sent |= level == 3
                recovered |= alert.recovery

        if sample.allowed is None and sample.limit_reached is None:
            return
        reached = sample.allowed is False or sample.limit_reached is True
        global_alert = None
        if reached and not exhaustion_sent:
            global_alert = Alert('Codex: allowance exhausted', 'Requests are limited.', True)
        elif not reached and recovery and not recovered:
            global_alert = Alert('Codex: requests available again', 'Allowance recovered.', recovery=True)
        self._transition(prefix + 'exhausted', _State(int(reached), sample.fetched_at), cooldown, global_alert)
