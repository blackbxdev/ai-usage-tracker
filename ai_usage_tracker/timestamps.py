import locale
import re
from datetime import datetime


def format_timestamp(local: datetime, clock: str = 'system') -> str:
    """Format an already-localized instant, using only the locale's hour cycle in system mode."""
    if clock == 'system':
        pattern = locale.nl_langinfo(locale.T_FMT) if hasattr(locale, 'nl_langinfo') else '%H:%M'
        clock = '12h' if re.search(r'%[-_0^#]*[EO]?[Ilr]', pattern) else '24h'
    date = f'{local:%b} {local.day} {local:%a}'
    if clock == '12h':
        period = 'AM' if local.hour < 12 else 'PM'
        return f'{date} {local.hour % 12 or 12}:{local:%M} {period}'
    return f'{date} {local:%H:%M}'
