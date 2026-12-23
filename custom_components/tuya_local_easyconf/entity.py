"""The base every entity of a Tuya device shares."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import CATEGORY_NAMES, DOMAIN
from .device import TuyaLocalDevice
from .model import DataPoint, readable


def device_info(device: TuyaLocalDevice) -> DeviceInfo:
    record = device.record
    model = record.get("product_name") or CATEGORY_NAMES.get(record.get("category", ""), record.get("category"))
    return DeviceInfo(
        identifiers={(DOMAIN, device.id)},
        name=record.get("name"),
        manufacturer="Tuya",
        model=model,
        model_id=record.get("product_id") or None,
        suggested_area=record.get("room") or None,
    )


class TuyaEntity(Entity):
    """Follows one device; available while it is connected."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, device: TuyaLocalDevice, key: str, point: DataPoint | None = None) -> None:
        self.device = device
        self.point = point
        self._attr_unique_id = f"{device.id}_{key}"
        self._attr_device_info = device_info(device)
        if point is not None:
            self._attr_name = readable(point.code) if point.known else f"DP {point.dp}"
            if not point.known:
                self._attr_entity_registry_enabled_default = False

    @property
    def available(self) -> bool:
        return self.device.available

    @property
    def raw(self) -> Any:
        return self.device.dps.get(self.point.dp) if self.point else None

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.device.add_listener(self.async_write_ha_state))

    async def _set(self, dps: dict[str, Any]) -> None:
        await self.device.async_set(dps)
