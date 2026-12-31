"""Choose desktop update metadata without fetching or installing anything."""

from collections.abc import Iterable

from .desktop_index import _EXTENSIONS, Asset, DesktopIndex, DesktopIndexError
from .versions import order


def select_update(
    indexes: Iterable[DesktopIndex], *, current: str, target: str, channel: str = 'stable',
) -> tuple[DesktopIndex, Asset] | None:
    """Return the newest strictly newer eligible index and exact asset, or None.

    Beta opts into previews in addition to stable releases. Invalid requests
    and conflicting indexes for any one tag raise ValueError. The caller must
    authenticate each index separately under its own release channel policy;
    selection never grants permission to install.
    """
    best = order(current)
    if type(target) is not str or target not in _EXTENSIONS:
        raise DesktopIndexError('Unknown desktop target')
    if type(channel) is not str or channel not in ('stable', 'beta'):
        raise DesktopIndexError('Unknown desktop channel')

    seen: dict[str, DesktopIndex] = {}
    selected: DesktopIndex | None = None
    for index in indexes:
        if type(index) is not DesktopIndex:
            raise DesktopIndexError('Expected a parsed desktop index')
        if seen.setdefault(index.tag, index) != index:
            raise DesktopIndexError('Conflicting desktop indexes for the same tag')
        if index.channel == 'beta' and channel != 'beta':
            continue
        version = order(index.tag)
        if version > best:
            best = version
            selected = index
    return None if selected is None else (selected, selected.assets[target])
