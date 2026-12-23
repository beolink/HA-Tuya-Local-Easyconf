"""Thermostats: on and off, target and current temperature in one entity."""

from __future__ import annotations

from typing import Any

from homeassistant.components.climate import ClimateEntity, ClimateEntityFeature, HVACMode
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature

from .entity import TuyaEntity
from .model import DataPoint
from .runtime import setup_platform


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    setup_platform(
        entry, async_add_entities, lambda device, plan: [TuyaClimate(device, plan.climate)] if plan.climate else []
    )


class TuyaClimate(TuyaEntity, ClimateEntity):
    _attr_name = None

    def __init__(self, device, roles: dict[str, DataPoint]) -> None:
        super().__init__(device, "climate")
        self.roles = roles
        target = roles["target"]
        unit = (target.unit or "").lower()
        self._attr_temperature_unit = UnitOfTemperature.FAHRENHEIT if "f" in unit else UnitOfTemperature.CELSIUS
        self._attr_min_temp = target.to_number(target.values.get("min", 50)) or 5
        self._attr_max_temp = target.to_number(target.values.get("max", 350)) or 35
        self._attr_target_temperature_step = target.to_number(target.values.get("step", 1)) or 1
        features = ClimateEntityFeature.TARGET_TEMPERATURE
        if "switch" in roles:
            features |= ClimateEntityFeature.TURN_ON | ClimateEntityFeature.TURN_OFF
            self._attr_hvac_modes = [HVACMode.HEAT, HVACMode.OFF]
        else:
            self._attr_hvac_modes = [HVACMode.HEAT]
        self._attr_supported_features = features

    def _value(self, role: str) -> Any:
        point = self.roles.get(role)
        return self.device.dps.get(point.dp) if point else None

    @property
    def hvac_mode(self) -> HVACMode | None:
        if "switch" not in self.roles:
            return HVACMode.HEAT
        raw = self._value("switch")
        return None if raw is None else HVACMode.HEAT if raw else HVACMode.OFF

    @property
    def target_temperature(self) -> float | None:
        return self.roles["target"].to_number(self._value("target"))

    @property
    def current_temperature(self) -> float | None:
        point = self.roles.get("current")
        return point.to_number(self._value("current")) if point else None

    async def async_set_temperature(self, **kwargs: Any) -> None:
        if (temp := kwargs.get(ATTR_TEMPERATURE)) is not None:
            await self._set({self.roles["target"].dp: self.roles["target"].from_number(temp)})

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if "switch" in self.roles:
            await self._set({self.roles["switch"].dp: hvac_mode != HVACMode.OFF})

    async def async_turn_on(self) -> None:
        await self.async_set_hvac_mode(HVACMode.HEAT)

    async def async_turn_off(self) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)
