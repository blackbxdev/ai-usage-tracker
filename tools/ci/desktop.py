import os
import platform
import re
import subprocess
import sys
import tempfile
from pathlib import Path


def baseline(root: Path) -> tuple[str, ...]:
    event = os.environ.get('GITHUB_EVENT_NAME', '')
    variable = {'push': 'PUSH_BEFORE', 'pull_request': 'PR_BASE'}.get(event)
    sha = os.environ.get(variable, '') if variable else ''
    if not re.fullmatch('[0-9a-f]{40}', sha) or sha == '0' * 40:
        raise RuntimeError('Missing or invalid desktop comparison baseline')
    try:
        kind = subprocess.check_output(['git', 'cat-file', '-t', sha], cwd=root,
                                       text=True, stderr=subprocess.PIPE, timeout=10)
        if kind.strip() != 'commit':
            raise RuntimeError('Desktop comparison baseline must be a commit')
        names = subprocess.check_output(
            ['git', 'ls-tree', '--name-only', f'{sha}:ai_usage_tracker'], cwd=root,
            text=True, timeout=10)
    except subprocess.SubprocessError as error:
        raise RuntimeError(f'Desktop comparison baseline unavailable: {sha}') from error
    return tuple(names.splitlines())


def phases(root: Path, shell: str, previous: tuple[str, ...] = ()) -> list[str]:
    """Allow not-yet-landed components, never broken or removed packages."""
    plan = ['backend']
    for package, name in (('qtapp', 'qt'), (shell, shell)):
        folder = root / 'ai_usage_tracker' / package
        if (folder / '__init__.py').is_file():
            plan.append(package)
            continue
        if (package in previous or folder.exists() or folder.with_suffix('.py').exists()
                or (root / f'requirements-{name}.txt').exists() or (root / 'tools' / name).exists()
                or any((root / 'tests').glob(f'test_portable_{name}*.py'))):
            raise FileNotFoundError(f'Expected candidate package: {package}')
    if 'qtapp' in plan and shell in plan:
        plan.append('combined')
    return plan


def run(worker: Path, phase: str, timeout: float = 45) -> None:
    """Require clean exit and positive completion after the event loop returns."""
    with tempfile.TemporaryDirectory() as home:
        keep = ('PATH', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATHEXT', 'LANG')
        env = {key: os.environ[key] for key in keep if key in os.environ}
        env.update(dict.fromkeys(('HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TMP', 'TEMP',
                                  'TMPDIR', 'XDG_CONFIG_HOME', 'XDG_STATE_HOME', 'XDG_CACHE_HOME',
                                  'XDG_DATA_HOME', 'CLAUDE_CONFIG_DIR'), home))
        result = subprocess.run([sys.executable, '-IB', str(worker.resolve()), phase],
                                cwd=home, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                check=True, timeout=timeout)
        steps = [b'render', b'settings', b'refresh', b'quit', b'teardown'] if phase == 'combined' else []
        if result.stdout.splitlines() != [*steps, f'completed {phase}'.encode()]:
            raise RuntimeError(f'{phase}: missing or unexpected completion evidence')
        if steps:
            print('Combined evidence:', b' -> '.join(steps).decode(), flush=True)


def main() -> None:
    machine = platform.machine().lower()
    arch = 'x64' if machine in ('amd64', 'x86_64') else machine
    shell = {'win32': 'windows', 'darwin': 'macos'}.get(sys.platform)
    if not shell or sys.argv[1:] != [arch] or sys.version_info[:2] != (3, 12):
        raise SystemExit(f'Unexpected runner: {sys.platform} {arch} {platform.python_version()}')
    root = Path(__file__).resolve().parents[2]
    plan = phases(root, shell, baseline(root))
    missing = sorted({'qtapp', shell}.difference(plan))
    if missing:
        print('::warning::PARTIAL coverage; not in candidate: ' + ', '.join(missing), flush=True)
    failures = []
    for phase in plan:
        print(f'Running {phase} on {shell} {arch}', flush=True)
        try:
            run(Path(__file__).with_name('desktop_worker.py'), phase)
        except (RuntimeError, subprocess.SubprocessError) as error:
            failures.append(error)
            print(f'::error::{phase} failed: {error}', flush=True)
        else:
            print(f'Passed: {phase}', flush=True)
    if failures:
        raise ExceptionGroup('Desktop checks failed', failures)
    if not missing:
        print('Qt host and native shell passed independent and combined smoke probes')


if __name__ == '__main__':
    main()
