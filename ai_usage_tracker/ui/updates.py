from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import NotRequired, Protocol, TypedDict

from gi.repository import Gtk

from ..readings import LocalTime
from ..updates.versions import order
from .markdown import NotesView, render_notes


@dataclass(frozen=True, slots=True)
class InstallState:
    target: str | None = None
    busy: bool = False
    message: str = ''
    history: tuple[str, ...] = ()
    restore: str = ''
    setup: str = ''


class Installer(Protocol):
    def snapshot(self) -> InstallState: ...
    def subscribe(self, callback: Callable[[], None]) -> Callable[[], None]: ...
    def start(self, tag: str) -> bool: ...
    def setup(self, tag: str) -> bool: ...


class UpdateSnapshot(TypedDict):
    beta_unavailable: NotRequired[bool]
    channel: NotRequired[str]
    commit: NotRequired[str]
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
    def __init__(self, updates: Updates, clock: LocalTime, installer: Installer | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.controller = updates
        self.installer = installer
        self.confirmation: Gtk.MessageDialog | None = None
        self._offer: tuple[str, str, str] | None = None
        self._restore: tuple[str, str, str] | None = None
        self._setup: tuple[str, str, str] | None = None
        self._source = ''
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
        self.install = Gtk.Button(label='Update & Restart')
        self.install.connect('clicked', self._confirm)
        actions.add(self.install)
        self.add(actions)
        self.restore = Gtk.Button(label='Return to Stable', no_show_all=True, halign=Gtk.Align.START)
        self.restore.connect('clicked', self._confirm)
        self.add(self.restore)
        self.setup = Gtk.Button(label='Set Up Beta Recovery…', no_show_all=True, halign=Gtk.Align.START)
        self.setup.connect('clicked', self._confirm)
        self.add(self.setup)
        self.progress = Gtk.Label(xalign=0, wrap=True, no_show_all=True)
        self.add(self.progress)
        self.add(Gtk.Label(label='<b>Release notes</b>', use_markup=True, xalign=0))
        scroll = Gtk.ScrolledWindow(min_content_height=224, vexpand=True, shadow_type=Gtk.ShadowType.IN,
                                    hscrollbar_policy=Gtk.PolicyType.EXTERNAL)
        self.notes = NotesView()
        scroll.add(self.notes)
        self.add(scroll)
        self.reminders = Gtk.Box(spacing=8, no_show_all=True)
        self.reminders.add(self.skip)
        self.reminders.add(self.remind)
        self.add(self.reminders)
        for button in (self.install, self.view, self.skip, self.remind):
            button.set_no_show_all(True)
        self.history = Gtk.Label(xalign=0, wrap=True, selectable=True, visible=True)
        self.details = Gtk.Expander(label='Update history', no_show_all=True)
        self.details.add(self.history)
        self.add(self.details)
        if installer is not None:
            detach = installer.subscribe(self.refresh)
            self.connect('destroy', lambda _: detach())
        unsubscribe = updates.subscribe(self.refresh)
        self.connect('destroy', lambda _: unsubscribe())
        self.refresh()

    def _confirm(self, button: Gtk.Button) -> None:
        restoring = button is self.restore
        setup = button is self.setup
        offer = self._setup if setup else self._restore if restoring else self._offer
        if not offer or self.confirmation or not button.get_sensitive():
            return
        installed, tag, commit = offer
        dialog = Gtk.MessageDialog(transient_for=self.get_toplevel(), modal=True, destroy_with_parent=True,
                                   text=f'Update AI Usage Tracker from {installed} to {tag}?')
        warning = 'Leave Beta and restore the saved stable copy offline.\n' if restoring else ''
        if setup:
            dialog.props.text = f'Set up Beta recovery using Stable {tag}?'
            warning = ('Verify this release with GitHub and replace the recovery launcher once. '
                       'Your channel will not change.\n')
        if commit:
            warning = f'Beta builds may crash. Commit: {commit}\n'
        dialog.format_secondary_text(warning + 'AI Usage Tracker will restart. Unsaved preferences will be lost.')
        dialog.add_button('Cancel', Gtk.ResponseType.CANCEL)
        dialog.add_button('Set Up & Restart' if setup else f'Update & Restart to {tag}', Gtk.ResponseType.ACCEPT)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        self.confirmation = dialog

        def respond(prompt: Gtk.MessageDialog, response: int) -> None:
            if prompt is not self.confirmation:
                return
            self.confirmation = None
            prompt.destroy()
            self.refresh()
            current = self._setup if setup else self._restore if restoring else self._offer
            if response == Gtk.ResponseType.ACCEPT and offer == current and self.installer:
                button.set_sensitive(False)
                accepted = self.installer.setup(tag) if setup else self.installer.start(tag)
                self.refresh()
                if not accepted:
                    self.progress.set_text('Update could not start. See docs/UPDATES.md for manual steps.')
                    self.progress.show()

        dialog.connect('response', respond)
        dialog.show_all()

    def _availability(self, state: UpdateSnapshot, install: InstallState) -> None:
        tag = state['latest']
        installed = state['installed']
        eligible = state['available'] and state['status'].lower() == 'available' and not install.busy
        offer = None
        if eligible and tag and tag == install.target:
            try:
                commit = state.get('commit', '')
                beta = '-beta.' in tag
                if (order(tag) > order('v' + installed)
                        and (not beta or (state.get('channel') == 'beta' and commit))):
                    offer = (installed, tag, commit)
            except ValueError:
                offer = None
        restore = (installed, install.restore, '') if install.restore and not install.busy else None
        setup = ((installed, install.setup, '') if install.setup == 'v' + installed and not install.busy
                 and state['status'] not in ('busy', 'checking') else None)
        if self.confirmation and (self._offer != offer or self._restore != restore or self._setup != setup):
            self.confirmation.destroy()
            self.confirmation = None
        self._offer = offer
        self._restore = restore
        self._setup = setup
        self.setup.set_visible(bool(setup))
        self.setup.set_sensitive(bool(setup))
        self.restore.set_visible(bool(restore))
        self.restore.set_sensitive(bool(restore))
        self.install.set_visible(bool(offer))
        self.install.set_sensitive(bool(offer))
        message = install.message
        if install.busy:
            message = message or 'Updating AI Usage Tracker…'
        elif eligible and not offer and not setup:
            message = (message + ' See docs/UPDATES.md for manual update steps.').strip()
        self.progress.set_text(message)
        self.progress.set_visible(bool(message))
        self.history.set_text('\n'.join(install.history[:10]))
        self.details.set_visible(bool(install.history))

    def _check_now(self, button: Gtk.Button) -> None:
        if button.get_sensitive():
            self.controller.check_now()

    def _timestamp(self, stamp: float) -> str:
        return self.clock.display(stamp)

    def refresh(self) -> None:
        state = self.controller.snapshot()
        install = self.installer.snapshot() if self.installer else InstallState()
        self._availability(state, install)
        status = state['status'].lower()
        busy = status in ('busy', 'checking')
        fallback = 'Update available' if state['available'] else 'No update information yet'
        message = {
            'available': f"AI Usage Tracker {state['latest']} is available.",
            'offline': 'Offline — could not check for updates.',
            'error': 'Could not check for updates.',
            'current': 'AI Usage Tracker is up to date.',
            'skipped': 'This version was skipped.',
            'deferred': 'Reminder set for later.',
        }.get(status, fallback)
        if busy:
            message = 'Checking for updates…'
        elif not state['can_check'] and not install.busy:
            retry = state['retry_at']
            message += '\nRetry later.' if retry is None else f'\nRetry at {self._timestamp(retry)}.'
        if not busy and state.get('beta_unavailable'):
            if status == 'current':
                message = 'No newer Stable release.'
            message += '\nBeta unavailable. Showing Stable releases only.'
        self.status.set_text(message)
        label = 'Last known stable' if status in ('offline', 'error') else 'Latest stable'
        if state.get('commit'):
            label = 'Last known Beta' if status in ('offline', 'error') else 'Latest Beta'
        sha = state.get('commit', '')[:12]
        self.versions.set_text(f"Installed: {state['installed']}    {label}: {state['latest'] or 'Unknown'} {sha}".strip())
        stamp = state['last_checked']
        when = 'Never' if stamp is None else self._timestamp(stamp)
        self.checked.set_text(f'Last checked: {when}')
        source = state['notes'] or 'No release notes available.'
        if source != self._source:
            self.notes.set_buffer(render_notes(source))
            self._source = source
        ready = not busy and not install.busy
        self.check.set_sensitive(state['can_check'] and ready)
        available = state['available'] and ready
        self.reminders.set_visible(available)
        for button, visible in ((self.view, bool(state['url']) and ready), (self.skip, available),
                                (self.remind, available and state['can_remind'])):
            button.set_visible(visible)
            button.set_sensitive(visible)
