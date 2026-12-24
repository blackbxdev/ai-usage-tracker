from collections import deque
from collections.abc import Mapping
from pathlib import Path
from tempfile import NamedTemporaryFile

from PIL import Image, ImageDraw, ImageFont

from ..config import Appearance
from ..contracts import StripValue
from ..paths import cache_dir
from ..version import VERSION
from .icons import ICONS, ROOT, resolve_icon

HEIGHT = 22
FONTS = ('/usr/share/fonts/truetype/ubuntu/Ubuntu-R.ttf',
         '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')


def _font(paths: tuple[str, ...], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in paths:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


class StripRenderer:
    def __init__(self, *, assets: Mapping[str, Path] | None = None, fonts: tuple[str, ...] = FONTS):
        self.assets = {key: ROOT / name for key, name in ICONS.items()}
        self.assets.update(assets or {})
        self.fonts = fonts

    def render(self, values: Mapping[str, StripValue], appearance: Appearance) -> Image.Image:
        image = self._render(values, appearance)
        if '-beta.' not in VERSION:
            return image
        font = _font(self.fonts, 12)
        left, top, right, bottom = font.getbbox('BETA')
        result = Image.new('RGBA', (image.width + 8 + right - left, HEIGHT))
        result.alpha_composite(image)
        ImageDraw.Draw(result).text((image.width + 8 - left, (HEIGHT - bottom - top) // 2), 'BETA',
                                    font=font, fill='#f6d32d')
        return result

    def _render(self, values: Mapping[str, StripValue], appearance: Appearance) -> Image.Image:
        if not values:
            image = Image.new('RGBA', (HEIGHT, HEIGHT))
            draw = ImageDraw.Draw(image)
            for x, top in ((4, 11), (10, 5), (16, 8)):
                draw.line((x, top, x, 17), fill='white', width=3)
            return image

        order = dict.fromkeys([*appearance['order'], *values])
        keys = [key for key in order if key in values]
        font = _font(self.fonts, min(HEIGHT, appearance['font_size']))
        size = min(HEIGHT, appearance['icon_size']) if appearance['show_icons'] else 0
        inset = size + appearance['icon_gap'] if size else 0
        gap = appearance['provider_gap']
        labels = [' '.join(values[key].text[:128].split()) or '--' for key in keys]
        boxes = [font.getbbox(text) for text in labels]
        width = sum(int(right - left) + inset for left, _, right, _ in boxes) + gap * (len(keys) - 1)
        image = Image.new('RGBA', (max(width, 1), HEIGHT))
        draw = ImageDraw.Draw(image)
        x = 0
        for key, text, box in zip(keys, labels, boxes, strict=True):
            if size:
                selected = appearance.get('icon_paths', {}).get(key)
                icon, _ = resolve_icon(key, selected, self.assets.get(key), size)
                image.alpha_composite(icon, (x, (HEIGHT - size) // 2))
            left, top, right, bottom = box
            amber = appearance['highlight_burn'] and values[key].highlight
            y = (HEIGHT - (bottom - top)) // 2 - top + (key == 'openrouter')
            draw.text((x + inset - left, y), text, font=font, fill='#f6d32d' if amber else 'white')
            x += inset + int(right - left) + gap
        return image


class IconCache:
    def __init__(self) -> None:
        self.paths: deque[Path] = deque()

    def save(self, image: Image.Image) -> Path:
        directory = cache_dir()
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if directory.is_symlink():
            raise OSError('Expected a real cache directory')
        with NamedTemporaryFile(dir=directory, prefix='ai-usage-tracker-', suffix='.png', delete=False) as stream:
            path = Path(stream.name)
            try:
                image.save(stream, format='PNG')
                stream.flush()
            except Exception:
                path.unlink(missing_ok=True)
                raise
        self.paths.append(path)
        while len(self.paths) > 8:
            self.paths.popleft().unlink(missing_ok=True)
        return path

    def close(self) -> None:
        while self.paths:
            self.paths.popleft().unlink(missing_ok=True)
