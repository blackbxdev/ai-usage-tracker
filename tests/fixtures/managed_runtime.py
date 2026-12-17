import http.client
import io
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock


home = Path.home()
sys.path.extend(os.environ.get('PYTHONPATH', '').split(os.pathsep))


class Commands(subprocess.Popen):
    def __init__(self, args, *rest, **options):
        if Path(args[0]).name in ('systemctl', 'systemd-run'):
            args = [sys.executable, '-B', os.environ['FAKE_MANAGER'], *args]
        super().__init__(args, *rest, **options)


class Asset(io.BytesIO):
    status = 200
    length = None

    def getheader(self, name):
        return None


class LocalGitHub:
    def __init__(self, host, timeout):
        assert host == 'github.com'

    def request(self, method, path, headers):
        assert method == 'GET' and headers == {'User-Agent': 'Burnstrip'}
        self.path = home / 'assets' / Path(path).name

    def getresponse(self):
        return Asset(self.path.read_bytes())

    def close(self):
        return None


subprocess.Popen = Commands
http.client.HTTPSConnection = LocalGitHub

if os.environ.get('TEST_DESKTOP'):
    import gi
    import gi.repository
    from gi.repository import GLib

    require = gi.require_version

    def require_version(name, version):
        if name != 'AyatanaAppIndicator3':
            return require(name, version)
        if os.environ.get('NO_INDICATOR') and sys.argv[-1].startswith('v'):
            raise ValueError('No indicator')
        assert version == '0.1'

    gi.require_version = require_version
    gi.repository.AyatanaAppIndicator3 = Mock()

    def confirm():
        from threading import Thread
        from burnstrip.updates.helper import Independent, ROOT
        Thread(target=Independent(ROOT).run, args=('v9.0.0', print), daemon=True).start()
        return False

    if os.environ.get('CONFIRM'):
        GLib.idle_add(confirm, priority=GLib.PRIORITY_LOW)
