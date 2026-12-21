from time import time

from gi.repository import GLib, Gtk

from ..claude_setup import FLAG, Monitor, SettingsChanged, configure, status_command
from ..providers.claude import ClaudeProvider


class Connection(Gtk.Button):
    def __init__(self, switch: Gtk.Switch, monitor: Monitor):
        super().__init__()
        self.switch = switch
        self.monitor = monitor
        self.retained = False
        self.status = Gtk.Label(xalign=0, wrap=True, max_width_chars=48)
        self.connect('clicked', self._confirm)
        self.refresh()
        timer = GLib.timeout_add_seconds(5, self.refresh)
        self.connect('destroy', lambda _: GLib.source_remove(timer))

    def refresh(self) -> bool:
        active = self.switch.get_active()
        self.set_label('Disconnect' if active else 'Connect Claude Code')
        if not active:
            self.status.set_text('Disconnected. Your status line is unchanged. The tracker ignores new usage.'
                                 if self.retained else 'Disconnected. Sign in through Claude Code with your subscription.')
            return True
        try:
            linked = status_command()
            sample = ClaudeProvider().poll({}).observation
            now = time()
            if not linked:
                message = 'Status line missing. Disconnect and reconnect to restore it.'
            elif sample is None:
                message = 'Waiting for the first response. Send a message in Claude Code.'
            elif sample.fresh(now) and any(w and w.reset > now for w in sample.windows):
                message = 'Receiving usage from Claude Code.'
            else:
                message = 'Stale limits. Check sign-in and send a message in Claude Code.'
            if linked and FLAG not in linked:
                message = 'Custom status line. ' + (message if sample else 'Check that it forwards usage.')
        except (OSError, ValueError, RuntimeError):
            message = 'Check Claude Code settings and local usage file permissions.'
        self.status.set_text(message)
        return True

    def _confirm(self, _: Gtk.Button) -> None:
        enabled = not self.switch.get_active()
        action = 'Connect' if enabled else 'Disconnect'
        keep_settings = False
        try:
            previous = status_command(disconnecting=not enabled)
        except (OSError, ValueError, RuntimeError):
            if enabled:
                self.get_toplevel().error.set_text('Check Claude Code settings and file permissions, then try again.')
                return
            previous = None
            keep_settings = True
        dialog = Gtk.MessageDialog(transient_for=self.get_toplevel(), modal=True, destroy_with_parent=True,
                                   text=f'{action} Claude Code?')
        dialog.format_secondary_text(
            'Allow AI Usage Tracker to update your Claude Code status line and start monitoring now? '
            'Your custom display stays in place. Only usage limits and times are saved locally. '
            'Claude Code handles sign-in.' if enabled else
            'Stop monitoring now? The tracker removes only its own status line changes. '
            'Your history and Claude Code sign-in stay in place.')
        manual = Gtk.CheckButton(label='My custom status line already sends usage to this tracker')
        if keep_settings:
            dialog.format_secondary_text('Stop monitoring and leave your status line unchanged? '
                                         'Claude Code may still run the tracker, but it will ignore new usage.')
        if enabled and previous and FLAG not in previous:
            dialog.get_message_area().add(manual)
        dialog.add_button('Cancel', Gtk.ResponseType.CANCEL)
        dialog.add_button(action, Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)

        def respond(window: Gtk.Dialog, response: int) -> None:
            forwarding = manual.get_active()
            window.destroy()
            if response != Gtk.ResponseType.OK:
                return
            try:
                if keep_settings:
                    self.monitor(False)
                elif previous != status_command(disconnecting=not enabled):
                    self.get_toplevel().error.set_text('The Claude Code status line changed. Please try again.')
                    return
                elif forwarding:
                    self.monitor(True)
                else:
                    configure(enabled, self.monitor)
            except SettingsChanged:
                self.get_toplevel().error.set_text(
                    'Claude Code settings changed during setup. Finish editing them, then try again.')
                return
            except (OSError, ValueError, RuntimeError):
                self.get_toplevel().error.set_text(
                    'Could not update the connection. Check Claude Code settings, the status line and file '
                    'permissions, then reopen Settings.')
                return
            self.retained = keep_settings
            self.switch.set_active(enabled)
            self.refresh()

        dialog.connect('response', respond)
        dialog.show_all()
