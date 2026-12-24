from gi.repository import GdkPixbuf, GLib

from ..contracts import StripValue
from .strip import StripRenderer


def render(data: dict, high_spend: bool) -> GdkPixbuf.Pixbuf:
    providers = data['providers']
    remaining = 74 if providers['codex']['metric'] == 'weekly' else 38
    credits = ' · 13 cr' if providers['codex']['enabled'] and providers['codex']['show_credits'] else ''
    samples = {
        'openrouter': StripValue(f"${42.75:.{providers['openrouter']['decimals']}f}", 'Balance', high_spend),
        'codex': StripValue(f"{remaining:.{providers['codex']['decimals']}f}%{credits}", 'Allowance remaining'),
    }
    if providers.get('claude', {}).get('enabled'):
        left = 62 if providers['claude']['metric'] == 'session' else 85
        samples['claude'] = StripValue(f"{left:.{providers['claude']['decimals']}f}%", 'Claude remaining')
    enabled = {key: value for key, value in samples.items() if providers[key]['enabled']}
    image = StripRenderer().render(enabled or samples, data['appearance'])
    return GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(image.tobytes()), GdkPixbuf.Colorspace.RGB,
                                          True, 8, image.width, image.height, image.width * 4)
