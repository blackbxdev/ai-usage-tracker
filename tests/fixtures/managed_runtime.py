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
        if args[-1] == 'ai_usage_tracker.updates.probe':
            assert options['env'] == {'HOME': str(home), 'PATH': '/usr/bin:/bin'}
            options['env'].update(os.environ, TEST_DESKTOP='1', PROBE='1')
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
        assert method == 'GET' and headers == {'User-Agent': 'AI Usage Tracker'}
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
        if os.environ.get('NO_INDICATOR') and (sys.argv[-1].startswith('v') or os.getenv('PROBE')):
            raise ValueError('No indicator')
        if os.getenv('LOCAL_TEST'):
            lib = home / '.local/lib'
            library.assert_called_with(str(lib / 'libayatana-appindicator3.so.1'))
            repository.require.assert_called_once_with(name, '0.1')
        assert version == '0.1'

    gi.require_version = require_version
    gi.repository.AyatanaAppIndicator3 = Mock()
    if os.getenv('LOCAL_TEST'):
        import ctypes
        real_library = ctypes.CDLL
        library = Mock()
        ctypes.CDLL = lambda path, *a, **kw: library(path) if path and str(path).startswith(str(home)) else real_library(path, *a, **kw)
        gi.require_version('Gtk', '3.0')
        from gi.repository import Gtk
        repository = Mock(wraps=gi.Repository.get_default())
        repository.require = Mock()
        repository.prepend_search_path = Mock()
        repository.prepend_search_path.side_effect = lambda tmp: setattr(
            repository.get_typelib_path, 'return_value', str(Path(tmp) / 'AyatanaAppIndicator3-0.1.typelib'))
        gi.Repository = Mock(get_default=Mock(return_value=repository))
        if os.getenv('NOTIFY_SOCKET') and sys.argv[-1] != 'launch':
            from ai_usage_tracker import desktop
            from ai_usage_tracker.providers import openrouter

            desktop.get_key = lambda source: 'fixture'
            openrouter._read = lambda endpoint, key: {'total_credits': '50', 'total_usage': '7.25', 'usage': '2'}

            def dispatch(self, work, complete):
                complete(work())

            desktop.Desktop._dispatch = dispatch
            activate = desktop.Desktop._activate

            def exercise(self):
                app = self
                activate(app)
                app.scheduler.tick(force=True)
                app._refresh_views()
                views = app.scheduler.views()
                assert views['codex'].strip.text == '74%'
                assert views['openrouter'].strip.text == '$42.75'
                assert gi.repository.AyatanaAppIndicator3.Indicator.new.return_value.set_icon_full.called
                app.open_analytics()
                assert app.analytics_window.get_visible()
                (home / f'checked-{os.getpid()}').touch()

            desktop.Desktop._activate = exercise

    def confirm():
        from threading import Thread
        from ai_usage_tracker.updates.helper import Independent, ROOT
        Thread(target=Independent(ROOT).run, args=(os.getenv('TEST_TARGET', 'v9.0.0'), print), daemon=True).start()
        return False

    if os.environ.get('CONFIRM'):
        GLib.idle_add(confirm, priority=GLib.PRIORITY_LOW)
