import re

_TAG = re.compile(r'v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)')


def parse(tag: str) -> tuple[int, int, int]:
    """Return a numeric comparison key for a vMAJOR.MINOR.PATCH tag."""
    match = _TAG.fullmatch(tag) if isinstance(tag, str) else None
    if match is None:
        raise ValueError('Expected a stable release tag')
    return int(match[1]), int(match[2]), int(match[3])


def order(tag: str) -> tuple[int, ...]:
    if not isinstance(tag, str) or len(tag) > 128:
        raise ValueError('Invalid build')
    base, sep, number = tag.partition('-beta.')
    if not sep:
        return (*parse(base), 1, 0)
    if not re.fullmatch('[1-9][0-9]*', number):
        raise ValueError('Invalid beta number')
    return (*parse(base), 0, int(number))
