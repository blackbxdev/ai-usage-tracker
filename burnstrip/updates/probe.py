import atexit
from ctypes import CDLL, c_char_p
from os import fsencode
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

from .dependencies import Dependencies, TYPE


def load_panel(deps: Dependencies) -> None:
    """Load only the requested namespace and named libraries, not global search paths."""
    import gi
    from PIL import Image
    gi.require_version('Gtk', '3.0')
    from gi.repository import Gtk

    panel = load_native(deps)
    if not all((Gtk, Image, panel.Indicator.new)):
        raise ImportError


def load_native(deps: Dependencies):
    import gi
    types, libraries = deps.panel()
    for path in libraries:
        CDLL(str(path))
    repo = gi.Repository.get_default()
    if libraries:
        # GI can defer symbol resolution until the first call. Expose only
        # validated SONAMEs, never the user's entire library directory.
        scoped = TemporaryDirectory(dir=Path.home())
        atexit.register(scoped.cleanup)
        for path in libraries:
            name, _, suffix = path.name.partition('.so.')
            (Path(scoped.name) / f'{name}.so.{suffix.split(".")[0]}').symlink_to(path)
        if hasattr(repo, 'prepend_library_path'):
            repo.prepend_library_path(scoped.name)
        else:
            # Ubuntu 24.04's PyGObject does not expose this GIRepository 1.0 API.
            prepend = CDLL('libgirepository-1.0.so.1').g_irepository_prepend_library_path
            prepend.argtypes = [c_char_p]
            prepend.restype = None
            prepend(fsencode(scoped.name))
    if types:
        # Only expose this one file, even when the local directory also ships GTK.
        with TemporaryDirectory(dir=Path.home()) as tmp:
            (Path(tmp) / TYPE).symlink_to(types / TYPE)
            repo.prepend_search_path(tmp)
            repo.require('AyatanaAppIndicator3', '0.1')
            if Path(repo.get_typelib_path('AyatanaAppIndicator3')).resolve() != types / TYPE:
                raise ImportError
            gi.require_version('AyatanaAppIndicator3', '0.1')
            from gi.repository import AyatanaAppIndicator3
    else:
        gi.require_version('AyatanaAppIndicator3', '0.1')
        from gi.repository import AyatanaAppIndicator3
    return AyatanaAppIndicator3


if __name__ == '__main__':
    load_panel(Dependencies.decode(sys.stdin.buffer.read()))
