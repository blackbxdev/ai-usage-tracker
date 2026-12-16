from gi.repository import GdkPixbuf, GLib

from ..contracts import StripValue
from .strip import StripRenderer


def render(data: dict, high_spend: bool) -> GdkPixbuf.Pixbuf:
    providers = data['providers']
    remaining = 74 if providers['codex']['metric'] == 'weekly' else 38
    samples = {
        'openrouter': StripValue(f"${42.75:.{providers['openrouter']['decimals']}f}", 'Balance', high_spend),
        'codex': StripValue(f"{remaining:.{providers['codex']['decimals']}f}%", 'Allowance remaining'),
    }
    enabled = {key: value for key, value in samples.items() if providers[key]['enabled']}
    image = StripRenderer().render(enabled or samples, data['appearance'])
    return GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(image.tobytes()), GdkPixbuf.Colorspace.RGB,
                                          True, 8, image.width, image.height, image.width * 4)
