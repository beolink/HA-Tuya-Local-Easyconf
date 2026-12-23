"""Tuya Local Easyconf: Tuya and Smart Life devices on the local network.

The keys and data point schemas come from the Smart Life account once, at
set-up and when searching again under Configure. After that every device is
talked to directly on the local network.
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback

from .const import CONF_DEVICES, CONF_ENABLED, PLATFORMS
from .device import TuyaLocalDevice
from .discovery import DiscoveryListener, Found
from .model import plan
from .runtime import Runtime

_LOGGER = logging.getLogger(__name__)

type TuyaLocalConfigEntry = ConfigEntry[Runtime]


async def async_setup_entry(hass: HomeAssistant, entry: TuyaLocalConfigEntry) -> bool:
    runtime = Runtime()
    devices: dict[str, dict[str, Any]] = entry.data.get(CONF_DEVICES, {})

    @callback
    def on_address(dev_id: str, ip: str, version: str) -> None:
        """Remember where a device was found, without reloading the entry."""
        stored = entry.data.get(CONF_DEVICES, {})
        if dev_id not in stored:
            return
        if stored[dev_id].get("ip") == ip and stored[dev_id].get("version") == version:
            return
        new = {**stored, dev_id: {**stored[dev_id], "ip": ip, "version": version}}
        hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_DEVICES: new})

    for dev_id in entry.data.get(CONF_ENABLED, []):
        record = devices.get(dev_id)
        if not record or not record.get("local_key"):
            continue
        device = TuyaLocalDevice(hass, record, on_address)
        runtime.devices[dev_id] = device
        runtime.plans[dev_id] = plan(record)

    listener = DiscoveryListener()
    await listener.start()
    runtime.listener = listener

    @callback
    def on_found(found: Found) -> None:
        if device := runtime.devices.get(found.id):
            device.heard(found)

    runtime.unsubscribe.append(listener.subscribe(on_found))
    entry.runtime_data = runtime

    for device in runtime.devices.values():
        device.start()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: TuyaLocalConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    runtime: Runtime = entry.runtime_data
    for unsub in runtime.unsubscribe:
        unsub()
    if runtime.listener:
        runtime.listener.stop()
    for device in runtime.devices.values():
        await device.stop()
    return ok
