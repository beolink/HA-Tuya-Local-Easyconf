"""Integer data points that can be set."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory

from .entity import TuyaEntity
from .runtime import setup_platform
from .sensor import unit_and_class


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    setup_platform(entry, async_add_entities, lambda device, plan: [TuyaNumber(device, p.dp, p) for p in plan.numbers])


class TuyaNumber(TuyaEntity, NumberEntity):
    _attr_mode = NumberMode.BOX

    def __init__(self, device, key, point) -> None:
        super().__init__(device, key, point)
        v = point.values
        self._attr_native_min_value = point.to_number(v.get("min", 0)) or 0
        self._attr_native_max_value = point.to_number(v.get("max", 100)) or 100
        self._attr_native_step = point.to_number(v.get("step", 1)) or 1
        unit, device_class, _ = unit_and_class(point)
        self._attr_native_unit_of_measurement = unit
        if device_class is not None:
            self._attr_device_class = device_class
        if point.code not in ("temp_set", "bright_value", "bright_value_v2"):
            self._attr_entity_category = EntityCategory.CONFIG

    @property
    def native_value(self) -> float | None:
        return self.point.to_number(self.raw)

    async def async_set_native_value(self, value: float) -> None:
        await self._set({self.point.dp: self.point.from_number(value)})
