from __future__ import annotations

from collections.abc import Callable
from typing import Protocol, TypedDict

from gi.repository import Gtk

from ..readings import LocalTime


class UpdateSnapshot(TypedDict):
    installed: str
    latest: str | None
    notes: str
    url: str | None
    status: str
    last_checked: float | None
    can_check: bool
    can_remind: bool
    retry_at: float | None
    available: bool


class Updates(Protocol):
    def snapshot(self) -> UpdateSnapshot: ...
    def subscribe(self, callback: Callable[[], None]) -> Callable[[], None]: ...
    def check_now(self) -> None: ...
    def view_release(self) -> None: ...
    def skip(self) -> None: ...
    def remind_later(self) -> None: ...


class UpdatesPage(Gtk.Box):
    def __init__(self, updates: Updates, clock: LocalTime) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.controller = updates
        self.clock = clock
        self.status = Gtk.Label(xalign=0, wrap=True)
        self.versions = Gtk.Label(xalign=0, wrap=True, selectable=True)
        self.checked = Gtk.Label(xalign=0)
        self.add(self.status)
        self.add(self.versions)
        self.add(self.checked)
        self.check = Gtk.Button(label='Check Now', tooltip_text='Check GitHub once without saving preferences.')
        self.view = Gtk.Button(label='View Release', tooltip_text='Open the release on GitHub in your browser.')
        self.skip = Gtk.Button(label='Skip This Version', tooltip_text='Stop notifications for this version.')
        self.remind = Gtk.Button(label='Remind Me Later', tooltip_text='Remind me in 24 hours.')
        self.check.connect('clicked', self._check_now)
        self.view.connect('clicked', lambda _: updates.view_release())
        self.skip.connect('clicked', lambda _: updates.skip())
        self.remind.connect('clicked', lambda _: updates.remind_later())
        actions = Gtk.Box(spacing=8)
        actions.add(self.check)
        actions.add(self.view)
        self.add(actions)
        self.add(Gtk.Label(label='<b>Release notes</b>', use_markup=True, xalign=0))
        scroll = Gtk.ScrolledWindow(min_content_height=112, shadow_type=Gtk.ShadowType.IN,
                                    hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.notes = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                  left_margin=8, right_margin=8, top_margin=8, bottom_margin=8)
        self.notes.get_accessible().set_name('Release notes')
        scroll.add(self.notes)
        self.add(scroll)
        reminders = Gtk.Box(spacing=8)
        reminders.add(self.skip)
        reminders.add(self.remind)
        self.add(reminders)
        unsubscribe = updates.subscribe(self.refresh)
        self.connect('destroy', lambda _: unsubscribe())
        self.refresh()

    def _check_now(self, button: Gtk.Button) -> None:
        if button.get_sensitive():
            self.controller.check_now()

    def _timestamp(self, stamp: float) -> str:
        return self.clock.at(stamp).strftime('%Y-%m-%d ' + self.clock.fmt)

    def refresh(self) -> None:
        state = self.controller.snapshot()
        status = state['status'].lower()
        busy = status in ('busy', 'checking')
        fallback = 'Update available' if state['available'] else 'No update information yet'
        message = {
            'offline': 'Offline — could not check for updates.',
            'error': 'Could not check for updates.',
            'current': 'Burnstrip is up to date.',
            'skipped': 'This version was skipped.',
            'deferred': 'Reminder set for later.',
        }.get(status, fallback)
        if busy:
            message = 'Checking for updates…'
        elif not state['can_check']:
            retry = state['retry_at']
            message += '\nRetry later.' if retry is None else f'\nRetry at {self._timestamp(retry)}.'
        self.status.set_text(message)
        self.versions.set_text(f"Installed: {state['installed']}    Latest stable: {state['latest'] or 'Unknown'}")
        stamp = state['last_checked']
        when = 'Never' if stamp is None else self._timestamp(stamp)
        self.checked.set_text(f'Last checked: {when}')
        self.notes.get_buffer().set_text((state['notes'] or 'No release notes available.').replace('\x00', ''))
        self.check.set_sensitive(state['can_check'] and not busy)
        self.view.set_sensitive(bool(state['url']) and not busy)
        self.skip.set_sensitive(state['available'] and not busy)
        self.remind.set_sensitive(state['can_remind'])
