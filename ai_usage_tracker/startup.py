import subprocess


def set_login(enabled: bool) -> None:
    if type(enabled) is not bool:
        raise TypeError('Login preference must be a boolean')
    action = 'enable' if enabled else 'disable'
    try:
        subprocess.run(
            ['systemctl', '--user', action, 'ai-usage-tracker.service'],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            check=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError('Could not change login startup. Check the AI Usage Tracker user service.') from None
