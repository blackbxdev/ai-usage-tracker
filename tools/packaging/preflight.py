"""Check PyInstaller source inputs for NSIS or DMG packaging, without building."""

import argparse
import re
import sys
from pathlib import Path
from typing import Final

ROOT: Final = Path(__file__).resolve().parents[2]
if __name__ == '__main__':
    # Use this tool's parser, never import code from a supplied --root.
    sys.path.insert(0, str(ROOT))

from ai_usage_tracker.updates.versions import order
from tools.packaging import notices

TARGETS: Final = {'windows-x64': 'exe', 'macos-arm64': 'dmg', 'macos-x64': 'dmg'}
DEPENDENCIES: Final = {'windows': 'pywin32', 'macos': 'pyobjc-framework-Cocoa'}
PLATFORMS: Final = {'windows': 'win32', 'macos': 'darwin'}
PIN: Final = re.compile(
    r'(?P<package>[a-zA-Z0-9](?:[a-zA-Z0-9._-]*[a-zA-Z0-9])?)'
    r'[ \t]*==[ \t]*[0-9]+(?:\.[0-9]+)*'
    r'''(?:[ \t]*;[ \t]*sys_platform[ \t]*==[ \t]*(?P<quote>['"])(?P<platform>win32|darwin)(?P=quote))?'''
    r'(?:[ \t]+#.*)?'
)
VERSION_FILE: Final = 'ai_usage_tracker/version.py'


class PreflightError(ValueError):
    """One or more desktop source inputs are unsuitable."""


def artifact_name(target: str, tag: str) -> str:
    """Name a prospective artifact without asserting source readiness."""
    if target not in TARGETS:
        raise PreflightError(f'Unsupported target; choose from {", ".join(TARGETS)}')
    try:
        order(tag)
    except ValueError as exc:
        raise PreflightError('Expected a stable or beta tag, e.g. v3.0.0 or v3.0.0-beta.1') from exc
    return f'ai-usage-tracker-{tag}-{target}.{TARGETS[target]}'


def _manifest_error(text: str, package: str, platform: str) -> str | None:
    found = False
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        pin = PIN.fullmatch(line)
        if not pin:
            return f'line {number}: expected a numeric == pin with optional sys_platform equality'
        if pin['package'].lower() == package.lower() and pin['platform'] in (None, platform):
            found = True
    if not found:
        return f'expected a pinned {package} requirement for {platform}'
    return None


def preflight(root: Path, target: str, tag: str) -> str:
    """Return the artifact name or raise PreflightError listing source problems."""
    artifact = artifact_name(target, tag)
    shell = target.partition('-')[0]
    requirements = {'requirements-qt.txt': 'PySide6-Essentials',
                    f'requirements-{shell}.txt': DEPENDENCIES[shell]}
    inputs = (VERSION_FILE, 'ai_usage_tracker/qtapp/__main__.py',
              f'ai_usage_tracker/{shell}/__init__.py', *requirements,
              'assets/ai-usage-tracker.png', 'assets/providers/balance.png',
              'assets/providers/quota.png', 'assets/providers/claude.png', 'LICENSE', 'NOTICE')
    errors: list[str] = []
    for name in inputs:
        path = root / name
        try:
            if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
                errors.append(f'{name}: missing or not a regular checkout file')
                continue
            if name.endswith('.png'):
                data = path.read_bytes()
                if not (data.startswith(b'\x89PNG\r\n\x1a\n\0\0\0\rIHDR') and
                        b'IDAT' in data and data.endswith(b'IEND\xaeB`\x82')):
                    errors.append(f'{name}: expected a PNG image')
                continue
            text = path.read_text(encoding='utf-8').strip()
        except (OSError, UnicodeError) as exc:
            errors.append(f'{name}: cannot read file ({exc})')
            continue
        if not text:
            errors.append(f'{name}: empty file')
        elif name == VERSION_FILE and text != f"VERSION = '{tag[1:]}'":
            errors.append(f"{name}: expected VERSION = '{tag[1:]}'")
        elif name in requirements:
            problem = _manifest_error(text, requirements[name], PLATFORMS[shell])
            if problem:
                errors.append(f'{name}: {problem}')
    if issue := notices.problem(root, shell == 'macos'):
        errors.append(issue)
    if errors:
        raise PreflightError('\n'.join(errors))
    return artifact


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', choices=tuple(TARGETS))
    parser.add_argument('tag', help='vMAJOR.MINOR.PATCH or vMAJOR.MINOR.PATCH-beta.N')
    parser.add_argument('--root', type=Path, default=ROOT, help='source checkout to inspect')
    args = parser.parse_args()
    try:
        print(preflight(args.root, args.target, args.tag))
    except PreflightError as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
