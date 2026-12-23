"""Boolean data points that can be set."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.const import EntityCategory

from .entity import TuyaEntity
from .runtime import setup_platform

CONFIG_CODES = {"child_lock", "sound", "frost", "light_mode", "relay_status", "switch_backlight"}


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    setup_platform(entry, async_add_entities, lambda device, plan: [TuyaSwitch(device, p.dp, p) for p in plan.switches])


class TuyaSwitch(TuyaEntity, SwitchEntity):
    def __init__(self, device, key, point) -> None:
        super().__init__(device, key, point)
        if point.code in CONFIG_CODES:
            self._attr_entity_category = EntityCategory.CONFIG
        if device.record.get("category") in ("cz", "pc") and point.code.startswith("switch"):
            self._attr_device_class = SwitchDeviceClass.OUTLET

    @property
    def is_on(self) -> bool | None:
        return None if self.raw is None else bool(self.raw)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set({self.point.dp: True})

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set({self.point.dp: False})
