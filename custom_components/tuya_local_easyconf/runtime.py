"""Shared by the platforms: entities for every device of the entry."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from homeassistant.helpers.entity import Entity

from .model import Plan

if TYPE_CHECKING:
    from .device import TuyaLocalDevice
    from .discovery import DiscoveryListener


@dataclass
class Runtime:
    devices: dict[str, TuyaLocalDevice] = field(default_factory=dict)
    plans: dict[str, Plan] = field(default_factory=dict)
    listener: DiscoveryListener | None = None
    unsubscribe: list[Callable[[], None]] = field(default_factory=list)


def setup_platform(
    entry: Any,
    async_add_entities: Callable[[Iterable[Entity]], None],
    make: Callable[[TuyaLocalDevice, Plan], list[Entity]],
) -> None:
    runtime: Runtime = entry.runtime_data
    entities: list[Entity] = []
    for dev_id, device in runtime.devices.items():
        entities.extend(make(device, runtime.plans[dev_id]))
    async_add_entities(entities)
