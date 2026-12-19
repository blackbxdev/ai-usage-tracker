import os
import stat
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw

from ..config import valid_icon_path
from ..paths import config_dir

ROOT = Path(__file__).resolve().parents[2] / 'assets' / 'providers'
ICONS = {'openrouter': 'balance.png', 'codex': 'quota.png', 'claude': 'claude.png'}
MAX_BYTES = 1024 * 1024
MAX_SIDE = 1024


def load_png(path: Path, size: int) -> Image.Image | None:
    if not valid_icon_path(str(path)):
        return None
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return None
        flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
        with os.fdopen(os.open(path, flags), 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_BYTES:
                return None
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES or not raw.startswith(b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR'):
            return None
        if any(not 0 < int.from_bytes(raw[i:i + 4], 'big') <= MAX_SIDE for i in (16, 20)):
            return None
        with Image.open(BytesIO(raw), formats=['PNG']) as check:
            if getattr(check, 'is_animated', False) or max(check.size) > MAX_SIDE:
                return None
            check.verify()
        with Image.open(BytesIO(raw), formats=['PNG']) as source:
            width, height = (max(1, round(n * size / max(source.size))) for n in source.size)
            resized = source.convert('RGBA').resize((width, height), Image.Resampling.LANCZOS)
    except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError):
        return None
    if not resized.getbbox():
        return None
    result = Image.new('RGBA', (size, size))
    result.alpha_composite(resized, ((size - width) // 2, (size - height) // 2))
    return result


def resolve_icon(key: str, selected: str | None, bundled: Path | None, size: int) -> tuple[Image.Image, str]:
    if key in ICONS:
        if selected and valid_icon_path(selected):
            custom = load_png(Path(selected), size)
            if custom is not None:
                return custom, 'Custom'
        local = load_png(config_dir() / 'icons' / f'{key}.png', size)
        if local is not None:
            return local, 'Local default'
    if bundled is not None:
        image = load_png(bundled, size)
        if image is not None:
            return image, 'Built-in'
    image = Image.new('RGBA', (size, size))
    if key == 'claude':
        ImageDraw.Draw(image).arc((0, 0, size - 1, size - 1), 40, 320, fill='#ef986f', width=max(1, size // 4))
        return image, 'Built-in'
    ImageDraw.Draw(image).ellipse((0, 0, size - 1, size - 1), outline='white', width=max(1, size // 6))
    return image, 'Fallback'
