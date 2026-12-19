import atexit
from ctypes import CDLL, c_char_p
from os import fsencode
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType
import sys

from .dependencies import Dependencies, TYPE


def load_panel(deps: Dependencies) -> ModuleType:
    """Load only the requested namespace and named libraries, not global search paths."""
    import gi
    from PIL import Image
    gi.require_version('Gtk', '3.0')
    from gi.repository import Gtk

    panel = load_native(deps)
    if not all((Gtk, Image, panel.Indicator.new)):
        raise ImportError
    return panel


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
        _prepend('prepend_library_path', scoped.name)
    if types:
        # Only expose this one file, even when the local directory also ships GTK.
        with TemporaryDirectory(dir=Path.home()) as tmp:
            (Path(tmp) / TYPE).symlink_to(types / TYPE)
            _prepend('prepend_search_path', tmp)
            repo.require('AyatanaAppIndicator3', '0.1')
            if Path(repo.get_typelib_path('AyatanaAppIndicator3')).resolve() != types / TYPE:
                raise ImportError
            gi.require_version('AyatanaAppIndicator3', '0.1')
            from gi.repository import AyatanaAppIndicator3
    else:
        gi.require_version('AyatanaAppIndicator3', '0.1')
        from gi.repository import AyatanaAppIndicator3
    return AyatanaAppIndicator3


def _prepend(method: str, directory: str) -> None:
    import gi
    bound = getattr(gi.Repository.get_default(), method, None)
    if bound is not None:
        bound(directory)
        return
    # Ubuntu 24.04's PyGObject omits both GIRepository 1.0 path setters.
    prepend = getattr(CDLL('libgirepository-1.0.so.1'), 'g_irepository_' + method)
    prepend.argtypes = [c_char_p]
    prepend.restype = None
    prepend(fsencode(directory))


if __name__ == '__main__':
    load_panel(Dependencies.decode(sys.stdin.buffer.read()))
