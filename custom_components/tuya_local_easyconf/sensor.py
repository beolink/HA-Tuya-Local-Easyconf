"""Data points that are only reported: numbers, enums, bitmaps and text.

Data points the schema does not know are added when the device first
reports them, disabled, so they can be turned on and looked at.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import callback

from .entity import TuyaEntity
from .model import DataPoint
from .runtime import Runtime

UNITS: dict[str, tuple[str, SensorDeviceClass | None]] = {
    "℃": (UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE),
    "°c": (UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE),
    "c": (UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE),
    "℉": (UnitOfTemperature.FAHRENHEIT, SensorDeviceClass.TEMPERATURE),
    "°f": (UnitOfTemperature.FAHRENHEIT, SensorDeviceClass.TEMPERATURE),
    "w": (UnitOfPower.WATT, SensorDeviceClass.POWER),
    "kw": (UnitOfPower.KILO_WATT, SensorDeviceClass.POWER),
    "v": (UnitOfElectricPotential.VOLT, SensorDeviceClass.VOLTAGE),
    "ma": (UnitOfElectricCurrent.MILLIAMPERE, SensorDeviceClass.CURRENT),
    "a": (UnitOfElectricCurrent.AMPERE, SensorDeviceClass.CURRENT),
    "kwh": (UnitOfEnergy.KILO_WATT_HOUR, SensorDeviceClass.ENERGY),
    "wh": (UnitOfEnergy.WATT_HOUR, SensorDeviceClass.ENERGY),
    "%": (PERCENTAGE, None),
    "s": (UnitOfTime.SECONDS, SensorDeviceClass.DURATION),
    "min": (UnitOfTime.MINUTES, SensorDeviceClass.DURATION),
    "h": (UnitOfTime.HOURS, SensorDeviceClass.DURATION),
}

BY_CODE: dict[str, SensorDeviceClass] = {
    "va_humidity": SensorDeviceClass.HUMIDITY,
    "humidity_value": SensorDeviceClass.HUMIDITY,
    "battery_percentage": SensorDeviceClass.BATTERY,
}


def unit_and_class(point: DataPoint) -> tuple[str | None, Any, SensorStateClass | None]:
    unit = (point.unit or "").strip()
    native, device_class = UNITS.get(unit.lower(), (unit or None, None))
    device_class = BY_CODE.get(point.code, device_class)
    if device_class == SensorDeviceClass.ENERGY:
        state_class = SensorStateClass.TOTAL_INCREASING
    elif point.type.lower() in ("integer", "value"):
        state_class = SensorStateClass.MEASUREMENT
    else:
        state_class = None
    return native, device_class, state_class


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    runtime: Runtime = entry.runtime_data
    entities: list[SensorEntity] = []
    new_now: list = []
    for dev_id, device in runtime.devices.items():
        known = set(device.record.get("dps", {}))
        entities.extend(TuyaSensor(device, p.dp, p) for p in runtime.plans[dev_id].sensors)
        added: set[str] = set()

        @callback
        def _new_dps(device=device, known=known, added=added) -> None:
            new = [dp for dp in device.dps if dp not in known and dp not in added]
            if new:
                added.update(new)
                async_add_entities(
                    TuyaSensor(device, dp, DataPoint(dp, f"dp_{dp}", "Unknown", known=False)) for dp in new
                )

        entry.async_on_unload(device.add_listener(_new_dps))
        new_now.append(_new_dps)
    async_add_entities(entities)
    for check_now in new_now:  # a status may have come before this platform listened
        check_now()


class TuyaSensor(TuyaEntity, SensorEntity):
    def __init__(self, device, key, point: DataPoint) -> None:
        super().__init__(device, key, point)
        kind = point.type.lower()
        if kind in ("integer", "value"):
            unit, device_class, state_class = unit_and_class(point)
            self._attr_native_unit_of_measurement = unit
            self._attr_device_class = device_class
            self._attr_state_class = state_class
        elif kind == "enum":
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = point.options or None
        if kind in ("bitmap", "string", "json", "unknown"):
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
        if kind in ("string", "json"):
            self._attr_entity_registry_enabled_default = False

    @property
    def options(self) -> list[str] | None:
        if self.point.type.lower() != "enum":
            return None
        opts = list(self.point.options)
        if self.raw is not None and str(self.raw) not in opts:
            opts.append(str(self.raw))
        return opts

    @property
    def native_value(self) -> Any:
        raw = self.raw
        if raw is None:
            return None
        kind = self.point.type.lower()
        if kind in ("integer", "value"):
            return self.point.to_number(raw)
        if kind == "enum":
            return str(raw)
        if kind == "bitmap":
            labels = self.point.values.get("label") or []
            if isinstance(raw, int) and labels:
                on = [str(label) for bit, label in enumerate(labels) if raw >> bit & 1]
                return ", ".join(on) if on else "none"
            return raw
        text = raw if isinstance(raw, str) else str(raw)
        return text[:255]
