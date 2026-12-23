"""Boolean data points that are only reported."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity

from .entity import TuyaEntity
from .runtime import setup_platform

DEVICE_CLASSES = {
    "doorcontact_state": BinarySensorDeviceClass.DOOR,
    "pir": BinarySensorDeviceClass.MOTION,
    "presence_state": BinarySensorDeviceClass.OCCUPANCY,
    "watersensor_state": BinarySensorDeviceClass.MOISTURE,
    "smoke_sensor_status": BinarySensorDeviceClass.SMOKE,
    "battery_low": BinarySensorDeviceClass.BATTERY,
}


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    setup_platform(
        entry, async_add_entities, lambda device, plan: [TuyaBinarySensor(device, p.dp, p) for p in plan.binary_sensors]
    )


class TuyaBinarySensor(TuyaEntity, BinarySensorEntity):
    def __init__(self, device, key, point) -> None:
        super().__init__(device, key, point)
        self._attr_device_class = DEVICE_CLASSES.get(point.code)

    @property
    def is_on(self) -> bool | None:
        return None if self.raw is None else bool(self.raw)
