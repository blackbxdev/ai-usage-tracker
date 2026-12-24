"""Run python3 -m tests.upgrade_220 from a checkout containing the 2.2.0 base commit."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from ai_usage_tracker.updates import release, verification
from tools import beta

BASE = '94b053aa150c048e05d993488ea5acaaf40986a5'
COMMON = '''
from pathlib import Path
from unittest.mock import Mock, patch
from ai_usage_tracker import config
from ai_usage_tracker.updates import helper, keyless, release
from ai_usage_tracker.updates.transaction import Health
root = helper.ROOT
assert Path(helper.__file__).resolve().parents[2] == Path.cwd()
service = Mock(spec=helper.UserService)
service.clean.side_effect = helper.UserService(root).clean
service.dependencies.return_value = True
service.start.side_effect = lambda timeout: Health(helper.before_start(root).name, True)
'''


def exercise(home: Path) -> None:
    root = home / '.local/share/ai-usage-tracker-managed'
    old = root / 'releases/v2.2.0'
    bootstrap = root / 'bootstrap'
    with patch.object(release, 'VERSION', '2.2.0'):
        legacy = release.source_files(BASE)
    assert 'ai_usage_tracker/updates/recovery.py' not in legacy
    for path in (root, old.parent, old, bootstrap):
        path.mkdir(mode=0o700, parents=True)
    for path in (old, bootstrap):
        verification._stage(bytearray(release.archive(legacy)), path)
    (root / 'current').symlink_to(old.relative_to(root))
    files = {name: Path(name).read_bytes() for name in legacy}
    files.update({str(p): p.read_bytes() for p in Path('ai_usage_tracker').rglob('*.py')})
    with patch.object(release, 'source_files', side_effect=lambda _: files.copy()), patch.object(
            release, 'git', return_value=b'Offline upgrade'):
        build, data = beta.package('a' * 40, '10')
    (home / 'feed').write_text(json.dumps([beta.encode(build.encode()), beta.encode(b'proof')]))
    (home / 'preview').write_bytes(data)
    assert files['ai_usage_tracker/version.py'] == b"VERSION = '2.3.0'\n"
    (home / 'stable').write_bytes(release.archive(files))

    def run(cwd: Path, code: str) -> None:
        subprocess.run([sys.executable, '-EsB', '-c', COMMON + code], cwd=cwd, check=True, timeout=30,
                       env={'HOME': str(home), 'PATH': '/usr/bin:/bin', 'TMPDIR': str(home)})

    run(old, '''
from ai_usage_tracker.updates import manage, download
assert helper.TAG == 'v2.2.0'
helper.seal(Path.cwd())
manage.replace(root / 'policy', keyless.POLICY)
config.save_config({'version': 1, 'appearance': {'font_size': 17}})
payload = (Path.home() / 'stable').read_bytes()
assets = [release.manifest_bytes('v2.3.0', payload), b'proof', payload]
with patch.object(download, 'fetch', side_effect=assets), patch.object(keyless, 'verify') as verify:
    assert helper.execute(root, service, 'v2.3.0').outcome == 'installed'
    assert verify.called
''')
    run(bootstrap, '''
assert helper.TAG == 'v2.2.0' and helper.before_start(root).name == 'v2.3.0'
''')
    stable = root / 'releases/v2.3.0'
    run(stable, '''
from ai_usage_tracker.updates import manage, recovery, beta, download
assert not recovery.supported(root)
with patch.object(download, 'fetch', return_value=b'proof'), patch.object(keyless, 'verify') as verify, \
     patch.object(manage, 'ctl', side_effect=lambda *args: '123' if 'MainPID' in args else 'inactive'), \
     patch.object(manage, 'UserService', return_value=service):
    manage.refresh_bootstrap(pid='123')
    verify.assert_called_once_with(release.manifest_bytes(helper.TAG, (Path.home() / 'stable').read_bytes()), b'proof')
    service.stop.assert_called_once()
    service.start.assert_called_once()
assert recovery.supported(root)
settings = config.load_config()
settings['updates']['channel'] = 'beta'
config.save_config(settings)
assets = [(Path.home() / 'feed').read_bytes(), (Path.home() / 'preview').read_bytes(), b'proof']
with patch.object(beta, 'fetch', side_effect=assets), patch.object(keyless, 'verify_beta') as verify:
    assert helper.execute(root, service, 'v2.4.0-beta.10', commit='a'*40).outcome == 'installed'
    assert verify.call_count == 2
''')
    run(bootstrap, '''
from ai_usage_tracker.updates import recovery, beta
active = helper.before_start(root)
assert helper.TAG == 'v2.3.0' and active.name == 'v2.4.0-beta.10'
(active / 'ai_usage_tracker/__main__.py').unlink()
with patch.object(beta, 'fetch', side_effect=AssertionError('offline')):
    assert recovery.restore(root, service, helper.TAG).outcome == 'installed'
assert helper.before_start(root).name == helper.TAG
settings = config.load_config()
assert settings['appearance']['font_size'] == 17 and settings['updates']['channel'] == 'stable'
print((root / 'transaction.log').read_text())
''')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as directory:
        exercise(Path(directory).resolve())
