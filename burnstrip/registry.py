"""Explicit adapter registration; config cannot load executable code."""

from collections.abc import Iterable, Iterator

from .contracts import Provider


class Registry:
    def __init__(self) -> None:
        self._providers: dict[str, Provider] = {}

    def register(self, provider: Provider) -> None:
        key = provider.provider_id
        if not key.strip() or key in self._providers:
            raise ValueError('Expected a unique, nonempty provider ID')
        self._providers[key] = provider

    def ordered(self, order: Iterable[str]) -> Iterator[Provider]:
        """Use first occurrence, then registration order for unlisted adapters."""
        remaining = self._providers.copy()
        for key in order:
            if key in remaining:
                yield remaining.pop(key)
        yield from remaining.values()
