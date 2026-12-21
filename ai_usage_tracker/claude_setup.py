"""Consent-driven, reversible edits to Claude Code's user status line."""

import fcntl
import json
import os
import shlex
import sys
from collections.abc import Callable
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Final

from .claude_permissions import Plan, SettingsChanged, UnsafeSettings, apply_permissions, inspect
from .config import ConfigError, Document
from .updates.helper import ROOT

type Monitor = Callable[[bool], None]
CHECKOUT: Final = Path(__file__).resolve().parents[1]
FLAG: Final = '--claude-statusline'


def command(root: Path) -> str:
    location = ROOT / 'current' if root.parent == ROOT / 'releases' else root
    python = '/usr/bin/python3' if location != root else sys.executable
    if (not location.is_absolute() or not str(location).isprintable() or not Path(python).is_absolute()
            or not python.isprintable() or '..' in location.parts):
        raise ConfigError('Invalid installation path')
    return f'cd {shlex.quote(str(location))} && {shlex.quote(python)} -B -E -s -m ai_usage_tracker {FLAG}'


def _wrap(renderer: str) -> str:
    # Only Claude Code runs this. Tee in the original cwd; wait for capture,
    # but return the renderer's exit status even when capture fails.
    script = (f'exec 3> >( ({command(CHECKOUT)}) >/dev/null 2>&1 ); pid=$!; '
              '/usr/bin/tee -p /dev/fd/3 | /bin/bash -c "$1" 3>&-; '
              'rc=$?; exec 3>&-; wait "$pid"; exit "$rc"')
    return shlex.join(['/bin/bash', '-c', script, 'ai-usage-tracker', renderer])


def _read(path: Path, approved: Plan | None = None) -> Document | None:
    plan = inspect(path)
    if approved is not None and plan != approved:
        raise SettingsChanged()
    if plan.affected:
        raise UnsafeSettings('Claude Code settings allow group writes.')
    return plan.document()


def _line(data: Document) -> str | None:
    if 'statusLine' not in data:
        return None
    line = data['statusLine']
    if not isinstance(line, dict) or line.get('type') != 'command':
        raise ConfigError('Unsupported status line')
    padding = line.get('padding', 0)
    if type(padding) is not int or padding < 0:
        raise ConfigError('Invalid status line padding')
    text = line.get('command')
    if not isinstance(text, str) or not text.strip() or '\x00' in text or len(text.encode()) > 32000:
        raise ConfigError('Invalid status command')
    return text


def _original(text: str) -> str | None:
    if text == command(CHECKOUT):  # Includes the direct v2.1 installation.
        return None
    args = shlex.split(text)
    if len(args) == 5 and text == _wrap(args[-1]) and args[-1].strip() and FLAG not in args[-1]:
        return args[-1]
    raise ConfigError('Status command changed')


def settings_path() -> Path:
    return Path(os.getenv('CLAUDE_CONFIG_DIR') or Path.home() / '.claude') / 'settings.json'


def preview() -> tuple[Plan, str | None]:
    plan = inspect(settings_path())
    data = plan.document() or {}
    if plan.affected:
        after = _edit(data, True)
        if after != data and len(json.dumps(after, indent=2)) >= 1_048_576:
            raise ConfigError('Settings too large')
    text = _line(data)
    if text and FLAG in text:
        _original(text)
    return plan, text


def repair(plan: Plan) -> Plan:
    if settings_path() != plan.path:
        raise SettingsChanged()
    return apply_permissions(plan)


def status_command(*, disconnecting: bool = False) -> str | None:
    data = _read(settings_path()) or {}
    text = _line(data)
    if text and FLAG in text:
        _original(text)
        if disconnecting and _edit(data, False) == data:
            raise ConfigError('Status line has additional preferences')
    return text


def _edit(data: Document, enabled: bool) -> Document:
    result = data.copy()
    text = _line(data)
    if text is None:
        if enabled:
            result['statusLine'] = {'type': 'command', 'command': command(CHECKOUT)}
        return result
    line = data['statusLine']
    assert isinstance(line, dict)
    if FLAG in text:
        renderer = _original(text)
        if enabled:
            return result
        if renderer is None:
            if len(line) == 2:
                del result['statusLine']
            return result
        result['statusLine'] = {**line, 'command': renderer}
    elif enabled:
        if 'ai-usage-tracker' in text and '/dev/fd/3' in text:
            raise ConfigError('Status command changed')
        result['statusLine'] = {**line, 'command': _wrap(text)}
        _line(result)
    return result


def _guard(path: Path, expected: Document) -> None:
    try:
        current = _read(path)
    except (OSError, ValueError, RuntimeError):
        raise SettingsChanged('Cannot verify Claude Code settings') from None
    if json.dumps(current) != json.dumps(expected):
        raise SettingsChanged('Claude Code settings changed')


def _publish(path: Path, expected: Document | None, replacement: Document) -> None:
    payload = json.dumps(replacement, indent=2, allow_nan=False) + '\n'
    if len(payload) > 1_048_576:
        raise ConfigError('Settings too large')
    stream = NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False)
    try:
        with stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        if expected is None:
            try:
                os.link(stream.name, path)
            except FileExistsError:
                raise SettingsChanged('Claude Code settings created') from None
        else:
            _guard(path, expected)
            os.replace(stream.name, path)
    finally:
        Path(stream.name).unlink(missing_ok=True)


def configure(enabled: bool, monitor: Monitor, approved: Plan | None = None) -> None:
    """Commit only the connection. Roll back on tracker save failure unless edited."""
    path = settings_path()
    before = _read(path, approved)
    after = _edit(before or {}, enabled)
    if after == (before or {}):
        monitor(enabled)
        return
    path.parent.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(path.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _publish(path, before, after)
        try:
            monitor(enabled)
        except (OSError, ValueError, RuntimeError):
            if before is None:
                _guard(path, after)
                path.unlink()
            else:
                _publish(path, after, before)
            raise
    finally:
        os.close(fd)
