import argparse
import sys


def main() -> int:
    from .version import VERSION
    parser = argparse.ArgumentParser(prog='ai-usage-tracker', allow_abbrev=False)
    parser.add_argument('--version', action='version', version=f'AI Usage Tracker {VERSION}')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--demo', action='store_true', help='Use offline samples and temporary settings')
    modes.add_argument('--claude-statusline', action='store_true', help='Read Claude Code quota from stdin')
    args = parser.parse_args()
    if args.claude_statusline:
        from .providers.claude import capture
        return capture(sys.stdin.buffer)

    from gi.repository import GLib
    GLib.set_prgname('dev.blackbx.AIUsageTracker')
    if GLib.get_application_name() != 'AI Usage Tracker':
        GLib.set_application_name('AI Usage Tracker')
    from .app import Runtime, Gtk
    from .config import ConfigError

    if not Gtk.init_check()[0]:
        print('AI Usage Tracker requires a graphical display.', file=sys.stderr)
        return 1
    try:
        if args.demo:
            Runtime(demo=True).run()
        else:
            from .desktop import Desktop, StartupError, instance
            with instance() as acquired:
                if acquired:
                    import os
                    from pathlib import Path
                    from .updates.helper import Independent, ROOT, TAG, ready
                    managed = None
                    if (os.environ.get('NOTIFY_SOCKET') and Path.cwd() == ROOT / 'releases' / TAG
                            and Path(__file__).resolve().parents[1] == Path.cwd()
                            and (ROOT / 'current').resolve() == Path.cwd()):
                        managed = Independent(ROOT)
                        GLib.idle_add(ready)
                    try:
                        desktop = Desktop(managed=managed)
                    except StartupError as exc:
                        print(f'Cannot start AI Usage Tracker. {exc} See docs/UPDATES.md.', file=sys.stderr)
                        return 1
                    desktop.run()
    except ConfigError:
        print('Cannot load AI Usage Tracker settings. Check the configuration file.', file=sys.stderr)
        return 1
    except (ImportError, ValueError, OSError):
        print('Cannot start AI Usage Tracker. Check desktop dependencies and file permissions.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
