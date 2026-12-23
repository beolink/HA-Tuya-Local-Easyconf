"""Enum data points that can be set."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory

from .entity import TuyaEntity
from .runtime import setup_platform


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    setup_platform(entry, async_add_entities, lambda device, plan: [TuyaSelect(device, p.dp, p) for p in plan.selects])


class TuyaSelect(TuyaEntity, SelectEntity):
    def __init__(self, device, key, point) -> None:
        super().__init__(device, key, point)
        if point.code not in ("mode", "work_mode"):
            self._attr_entity_category = EntityCategory.CONFIG

    @property
    def options(self) -> list[str]:
        # The schema's list can be short of what the device uses: add the value it has.
        opts = list(self.point.options)
        if self.raw is not None and str(self.raw) not in opts:
            opts.append(str(self.raw))
        return opts

    @property
    def current_option(self) -> str | None:
        return None if self.raw is None else str(self.raw)

    async def async_select_option(self, option: str) -> None:
        await self._set({self.point.dp: option})
