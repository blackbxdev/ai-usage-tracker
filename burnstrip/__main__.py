import argparse
import sys


def main() -> int:
    parser = argparse.ArgumentParser(prog='python3 -m burnstrip', allow_abbrev=False)
    parser.add_argument('--demo', action='store_true', help='Use offline samples and temporary settings')
    args = parser.parse_args()

    from .app import Runtime, Gtk
    from .config import ConfigError

    if not Gtk.init_check()[0]:
        print('Burnstrip requires a graphical display.', file=sys.stderr)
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
                    from gi.repository import GLib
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
                        print(f'Cannot start Burnstrip. {exc} See docs/UPDATES.md.', file=sys.stderr)
                        return 1
                    desktop.run()
    except ConfigError:
        print('Cannot load Burnstrip settings. Check the configuration file.', file=sys.stderr)
        return 1
    except (ImportError, ValueError, OSError):
        print('Cannot start Burnstrip. Check desktop dependencies and file permissions.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
