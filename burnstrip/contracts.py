"""Data exchanged between provider workers and the indicator."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

type Settings = Mapping[str, object]


@dataclass(frozen=True, slots=True)
class StripValue:
    text: str
    description: str
    highlight: bool = False


@dataclass(frozen=True, slots=True)
class MenuLine:
    text: str


@dataclass(frozen=True, slots=True)
class LinkAction:
    label: str
    url: str


@dataclass(frozen=True, slots=True)
class Snapshot:
    strip: StripValue
    menu: tuple[MenuLine, ...] = ()
    links: tuple[LinkAction, ...] = ()


class Provider(Protocol):
    @property
    def provider_id(self) -> str: ...

    @property
    def placeholder(self) -> StripValue: ...

    def poll(self, settings: Settings) -> Snapshot:
        """Read this provider only. Return display data or raise on failure."""
        ...
