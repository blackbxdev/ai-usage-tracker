from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

from . import config
from .analytics import Analytics
from .contracts import Provider, Snapshot
from .demo import SampleCodex, SampleOpenRouter, demo_config
from .paths import config_path
from .registry import Registry
from .scheduler import Complete, Scheduler, Work
from .ui import OnboardingDialog, SettingsDialog
from .ui.analytics import AnalyticsWindow
from .ui.compact_menu import compact_rows
from .ui.fields import PROVIDERS
from .ui.preview import render
from .updates.controller import Controller
from gi.repository import GdkPixbuf, GLib, Gtk

type Renderer = Callable[[config.Config, Mapping[str, Snapshot]], GdkPixbuf.Pixbuf]


class Runtime:
    def __init__(self, *, demo: bool = False, adapters: Iterable[Provider] = (),
                 tests: Mapping[str, Callable[[], bool]] | None = None,
                 renderer: Renderer | None = None) -> None:
        self.demo = demo
        self.analytics = Analytics(demo=demo)
        self.analytics_window: AnalyticsWindow | None = None
        self.updates: Controller | None = None
        self.first_launch = not demo and not config_path().exists()
        self.current = demo_config() if demo else config.load_config()
        self._active_providers = deepcopy(self.current['providers'])
        self.renderer = renderer
        self.tests = {} if demo else dict(tests or {})
        registry = Registry()
        for adapter in (SampleOpenRouter(), SampleCodex()) if demo else adapters:
            registry.register(adapter)
        self.available = {p.provider_id for p in registry.ordered(())}
        self.scheduler = Scheduler(registry, self._dispatch, accept=self._accept, on_failure=self._poll_failed)
        self.pool = ThreadPoolExecutor(max_workers=2)
        self.loop = GLib.MainLoop()
        self.closed = False
        self.timer = 0
        self.window = Gtk.Window(title='AI Usage Tracker Demo' if demo else 'AI Usage Tracker')
        self.window.connect('destroy', self._stop)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, margin=20)
        self.window.add(body)
        if demo:
            body.add(Gtk.Label(label='Offline demo · Sample data only\nChanges last until you quit.'))
        self.strip = Gtk.Image()
        css = Gtk.CssProvider()
        css.load_from_data(b'image { background: #202124; padding: 10px; }')
        self.strip.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.strip.set_no_show_all(True)
        body.add(self.strip)
        self.details = Gtk.Label(xalign=0)
        body.add(self.details)
        actions = Gtk.Box(spacing=8, homogeneous=True)
        body.add(actions)
        self.refresh = Gtk.Button(label='Refresh now')
        self.refresh.connect('clicked', lambda *_: self.scheduler.tick(force=True))
        actions.add(self.refresh)
        if demo:
            self.analytics_button = Gtk.Button(label='Open Analytics')
            self.analytics_button.connect('clicked', lambda _: self.open_analytics())
            actions.add(self.analytics_button)
        settings = Gtk.Button(label='Settings')
        settings.connect('clicked', lambda *_: self.settings())
        actions.add(settings)
        quit_button = Gtk.Button(label='Quit')
        quit_button.connect('clicked', lambda *_: self.window.destroy())
        actions.add(quit_button)

    def _accept(self, sample: Snapshot) -> Snapshot:
        self.analytics.accept(sample)
        return sample

    def open_url(self, url: str) -> None:
        """Only the desktop subclass can launch provider links."""

    def open_analytics(self) -> None:
        if self.closed:
            return
        if self.analytics_window is None:
            self.analytics_window = AnalyticsWindow(self.analytics, self.current, self.open_url)
            self.analytics_window.connect('destroy', self._analytics_closed)
            self.analytics_window.show_all()
        else:
            self.analytics_window.refresh(self.current)
        self.analytics_window.present()

    def _analytics_closed(self, _window: Gtk.Window) -> None:
        self.analytics_window = None

    def _refresh_views(self) -> None:
        if self.analytics_window is not None:
            self.analytics_window.refresh(self.current)
        self._draw()

    def _onboard(self) -> OnboardingDialog:
        dialog = OnboardingDialog(dict(self.current), self.apply, self.tests)
        for key in dialog.status:
            if key not in self.available:
                dialog.status[key].set_text('Integration unavailable')
        return dialog

    def run(self) -> None:
        if self.first_launch:
            dialog = self._onboard()
            dialog.connect('destroy', self._onboarding_closed)
            dialog.show_all()
        else:
            self._activate()
        self.loop.run()

    def _onboarding_closed(self, _dialog: Gtk.Dialog) -> None:
        if self.first_launch:
            self.window.destroy()

    def settings(self) -> SettingsDialog:
        dialog = SettingsDialog(dict(self.current), self.apply)
        dialog.set_transient_for(self.window)
        dialog.set_destroy_with_parent(True)
        if self.demo:
            dialog.set_title('Demo settings (temporary)')
        dialog.show_all()
        return dialog

    def apply(self, data: config.Document | config.Config) -> None:
        checked = config.validate_config(data)
        if not self.demo:
            config.save_config(checked)
        self.current = checked
        self.first_launch = False
        self._activate()

    def _activate(self) -> None:
        if self.updates is not None:
            self.updates.configure(self.current)
        self.scheduler.configure(self.current)
        previous = self._active_providers
        current = self.current['providers']
        for key in ('openrouter', 'codex'):
            if (previous[key]['enabled'] and not current[key]['enabled']
                    or previous[key]['credential_source'] != current[key]['credential_source']
                    or previous[key].get('workspace_id') != current[key].get('workspace_id')):
                self.analytics.invalidate(key)
        self._active_providers = deepcopy(current)
        self._refresh_views()
        self._tick()
        if not self.timer:
            self.timer = GLib.timeout_add_seconds(1, self._tick)

    def _tick(self) -> bool:
        self.scheduler.tick()
        if self.updates is not None:
            self.updates.tick()
        if self.analytics_window is not None:
            self.analytics_window.tick()
        return True

    def _poll_failed(self, key: str) -> None:
        if key == 'openrouter' or key == 'codex':
            self.analytics.invalidate(key)
        self._refresh_views()

    def _dispatch(self, work: Work, complete: Complete) -> None:
        def deliver(result: Snapshot | None) -> None:
            if not self.closed and complete(result) and result is not None:
                self._refresh_views()

        def worker() -> None:
            GLib.idle_add(deliver, work())

        self.pool.submit(worker)

    def _draw(self) -> None:
        self.window.show_all()
        views = self.scheduler.views()
        self.refresh.set_sensitive(bool(views))
        sections = []
        for key, snapshot in views.items():
            if self.demo:
                sections.append('\n'.join(compact_rows(key, snapshot, self.current)))
                continue
            value = snapshot.strip
            sections.append('\n'.join([f'{value.description}: {value.text}',
                                       *(line.text for line in snapshot.menu)]))
        if not sections:
            sections.append('No active providers. Choose providers in Settings.')
        for key, name in PROVIDERS.items():
            if key not in self.available and (key != 'claude' or self.current['providers']['claude']['enabled']):
                sections.append(f'{name} integration unavailable in this build.')
        self.details.set_text('\n\n'.join(sections))
        self.strip.hide()
        if not views:
            return
        if self.renderer:
            image = self.renderer(self.current, views)
        elif self.demo and all(view.strip.text not in ('$--.--', '--%', '!') for view in views.values()):
            image = render(dict(self.current), False)
        else:
            return
        self.strip.set_from_pixbuf(image)
        self.strip.get_accessible().set_name(self.details.get_text())
        self.strip.show()

    def _stop(self, _window: Gtk.Window) -> None:
        self.closed = True
        if self.analytics_window is not None:
            self.analytics_window.destroy()
        if self.updates is not None:
            self.updates.close()
        if self.timer:
            GLib.source_remove(self.timer)
        self.scheduler.configure({})
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.loop.quit()
