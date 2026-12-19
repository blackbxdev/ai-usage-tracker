import json
import shlex
import sys
from pathlib import Path

from gi.repository import Gdk, Gtk

from ..updates.helper import ROOT


def command(root: Path) -> str:
    location = ROOT / 'current' if root.parent == ROOT / 'releases' else root
    python = '/usr/bin/python3' if location != root else sys.executable
    return f'cd {shlex.quote(str(location))} && {shlex.quote(python)} -B -E -s -m ai_usage_tracker --claude-statusline'


def setup(parent: Gtk.Window) -> None:
    dialog = Gtk.Dialog(title='Claude Code status line', transient_for=parent, modal=True,
                        destroy_with_parent=True)
    dialog.add_button('Close', Gtk.ResponseType.CLOSE)
    box = dialog.get_content_area()
    box.set_border_width(16)
    box.set_spacing(12)
    box.add(Gtk.Label(xalign=0, selectable=True, label=(
        '1. Run claude auth login and choose your Claude subscription.\n'
        '2. Enable Claude here and save. Edit ~/.claude/settings.json yourself.\n'
        '3. If statusLine is absent, merge the JSON below. Keep other settings.\n'
        'Already have a status line? Keep it. In your Bash script, before reading\n'
        'stdin, add the wrapper below to forward input and keep your output.')))
    cmd = command(Path(__file__).resolve().parents[2])
    snippet = json.dumps({'statusLine': {'type': 'command', 'command': cmd}})
    wrapper = f'exec < <(tee -p >( ({cmd}) >/dev/null ))'
    for title, text in [('JSON', snippet), ('Command', cmd), ('Bash wrapper', wrapper)]:
        row = Gtk.Box(spacing=8)
        entry = Gtk.Entry(text=text, editable=False, hexpand=True)
        entry.get_accessible().set_name(title)
        row.add(entry)
        button = Gtk.Button(label='Copy ' + title)
        button.connect('clicked', lambda _, value=text: Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(value, -1))
        row.add(button)
        box.add(row)
    box.add(Gtk.Label(xalign=0, label=(
        'After a normal response, check Analytics → Claude. No activity for 15 min\n'
        'marks readings stale. To stop, disable Claude and restore your status line.\n'
        'Before switching accounts, quit and move claude.json and claude-history.json\n'
        'out of the tracker state folder. No account identities are recorded.')))
    dialog.connect('response', lambda *_: dialog.destroy())
    dialog.show_all()
