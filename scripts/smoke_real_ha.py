#!/usr/bin/env python3
"""Set the integration up under a real Home Assistant, against stand-in devices.

The account (patched cloud) has a thermostat on 3.4 and a colour bulb on 3.5,
both heard on the network, and a socket on 3.3 that is not. A fourth device
is heard but belongs to no account.

In order: the set-up with the socket left unticked; the entities; the
thermostat, light and switches driven and seen arriving at the devices; a
change pushed from a device; a data point the schema does not know; a device
lost and back when heard; a new address remembered; Configure, where the
skipped socket is offered as skipped (not new), a new device is offered as
new, and the choices change what is added; unloading.

Usage: .venv/bin/python scripts/smoke_real_ha.py
Ends with os._exit: Python 3.14 crashes on shutdown after Home Assistant's C
extensions are loaded, once the work is done.
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
import socket
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.fakedevice import FakeDevice  # noqa: E402

DOMAIN = "tuya_local_easyconf"
P = f"custom_components.{DOMAIN}"
failures: list[str] = []


def check(condition: bool, what: str) -> None:
    print(("ok    " if condition else "FAIL  ") + what)
    if not condition:
        failures.append(what)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def until(condition, seconds: float = 5.0) -> bool:
    for _ in range(int(seconds / 0.05)):
        if condition():
            return True
        await asyncio.sleep(0.05)
    return condition()


def dp(code, typ, values=None, mode="rw", convert="default"):
    return {"code": code, "type": typ, "values": values or {}, "mode": mode, "convert": convert, "local": True}


THERMO = {
    "id": "bfthermo0000000000wk34",
    "name": "Floor-1",
    "local_key": "0123456789abcdef",
    "category": "wk",
    "product_id": "examplethermost1",
    "product_name": "Floor-1",
    "room": "Badrum",
    "dps": {
        "1": dp("switch", "Boolean"),
        "2": dp("temp_set", "Integer", {"unit": "℃", "min": 50, "max": 950, "scale": 1, "step": 5}),
        "3": dp("temp_current", "Integer", {"unit": "℃", "min": 0, "max": 999, "scale": 1, "step": 1}, "ro"),
        "4": dp("mode", "Enum", {"range": ["auto"]}),
        "9": dp("child_lock", "Boolean"),
        "11": dp("fault", "Bitmap", {"label": ["fault"]}, "ro"),
        "15": dp("upper_temp", "Integer", {"unit": "℃", "min": 15, "max": 95, "scale": 0, "step": 1}),
    },
}
BULB = {
    "id": "bfbulb00000000000dj35",
    "name": "Smart Light Bulb",
    "local_key": "fedcba9876543210",
    "category": "dj",
    "product_id": "7matptziaorpatpd",
    "product_name": "Smart Light Bulb",
    "room": None,
    "dps": {
        "20": dp("switch_led", "Boolean"),
        "21": dp("work_mode", "Enum", {"range": ["white", "colour", "scene", "music"]}),
        "22": dp("bright_value_v2", "Integer", {"min": 10, "max": 1000, "scale": 0, "step": 1}),
        "23": dp("temp_value_v2", "Integer", {"min": 0, "max": 1000, "scale": 0, "step": 1}),
        "24": dp("colour_data_v2", "Json", {}, "rw", "dj_v2_color_alg"),
        "25": dp("scene_data_v2", "Json", {}, "rw", "dj_v2_scene_alg"),
    },
}
PLUG = {
    "id": "bfplug00000000000cz33",
    "name": "Garage plug",
    "local_key": "abcdefabcdefabcd",
    "category": "cz",
    "product_id": "plugplugplug",
    "product_name": "Smart Plug",
    "room": "Garage",
    "dps": {
        "1": dp("switch_1", "Boolean"),
        "19": dp("cur_power", "Integer", {"unit": "W", "min": 0, "max": 50000, "scale": 1, "step": 1}, "ro"),
    },
}
STRIP = {
    "id": "bfstrip0000000000dd33",
    "name": "Kitchen strip",
    "local_key": "1111222233334444",
    "category": "dd",
    "product_id": "stripstrip",
    "product_name": "LED strip",
    "room": "Kök",
    "dps": {"20": dp("switch_led", "Boolean")},
}


async def main() -> int:
    from homeassistant import auth as ha_auth, bootstrap, config_entries, loader
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers import device_registry as dr, entity_registry as er
    from homeassistant.setup import async_setup_component

    from custom_components.tuya_local_easyconf.discovery import Found

    logging.basicConfig(level=logging.WARNING)
    thermo = FakeDevice(
        THERMO["id"],
        THERMO["local_key"],
        "3.4",
        {"1": True, "2": 250, "3": 249, "4": "home", "9": False, "11": 0, "15": 60, "101": 10},
    )
    bulb = FakeDevice(
        BULB["id"], BULB["local_key"], "3.5", {"20": True, "21": "white", "22": 500, "23": 1000, "24": "000003e803e8"}
    )
    strip = FakeDevice(STRIP["id"], STRIP["local_key"], "3.3", {"20": False})
    for fake in (thermo, bulb, strip):
        await fake.start()

    def rec(base, fake):
        return {**base, "port": fake.port}

    account = {
        THERMO["id"]: rec(THERMO, thermo),
        BULB["id"]: rec(BULB, bulb),
        PLUG["id"]: {**PLUG, "port": free_port()},
    }
    heard = {
        THERMO["id"]: Found(THERMO["id"], "127.0.0.1", "3.4", "m3j5", 0.0),
        BULB["id"]: Found(BULB["id"], "127.0.0.1", "3.5", "7mat", 0.0),
        "bfforeign000000000xx": Found("bfforeign000000000xx", "10.9.9.9", "3.3", "zzz", 0.0),
    }

    async def fake_scan(seconds, listener=None):
        return dict(heard)

    async def fake_qr(hass, user_code):
        return True, {"qrcode": "qr-token"}

    login = {
        "user_code": "abc123",
        "token_info": {"t": 1, "uid": "eu1234", "expire_time": 7200, "access_token": "a", "refresh_token": "r"},
        "terminal_id": "term",
        "endpoint": "https://apigw.tuyaeu.com",
        "username": "test@example.com",
    }

    async def fake_login(hass, qr, user_code):
        return True, dict(login)

    def fake_fetch(self):
        return {k: dict(v) for k, v in account.items()}

    with tempfile.TemporaryDirectory() as config_dir:
        os.makedirs(f"{config_dir}/custom_components")
        os.symlink(ROOT / "custom_components" / DOMAIN, f"{config_dir}/custom_components/{DOMAIN}")
        hass = HomeAssistant(config_dir)
        hass.config.language = "sv"
        await hass.config.async_set_time_zone("Europe/Stockholm")
        loader.async_setup(hass)
        hass.config_entries = config_entries.ConfigEntries(hass, {})
        await hass.config_entries.async_initialize()
        assert await bootstrap.async_load_base_functionality(hass)
        hass.auth = await ha_auth.auth_manager_from_config(hass, [{"type": "homeassistant"}], [])
        assert await async_setup_component(hass, "homeassistant", {})
        assert await async_setup_component(hass, "http", {"http": {"server_port": free_port()}})

        flow = hass.config_entries.flow
        with (
            patch(f"{P}.config_flow.scan", fake_scan),
            patch(f"{P}.config_flow.async_qr_token", fake_qr),
            patch(f"{P}.config_flow.async_login_result", fake_login),
            patch(f"{P}.cloud.TuyaCloud.fetch_devices", fake_fetch),
        ):
            result = await flow.async_init(DOMAIN, context={"source": "user"})
            check(result["step_id"] == "user", "set-up asks for the user code")
            result = await flow.async_configure(result["flow_id"], {"user_code": "abc123"})
            check(result["step_id"] == "scan", "then shows the QR code")
            result = await flow.async_configure(result["flow_id"], {})
            check(result["step_id"] == "devices", "then the list of devices")
            field = next(iter(result["data_schema"].schema))
            labels = {o["value"]: o["label"] for o in result["data_schema"].schema[field].config["options"]}
            default = field.default()
            print("      ", *labels.values(), sep="\n       ")
            check(set(labels) == set(account), "every device of the account is listed")
            check(set(default) == {THERMO["id"], BULB["id"]}, "those heard on the network are ticked")
            check("hörs inte på nätet" in labels[PLUG["id"]], "the socket is shown as not heard")
            check("10.9.9.9" in result["description_placeholders"]["foreign"], "the device of no account is named")
            result = await flow.async_configure(result["flow_id"], {"devices": [THERMO["id"], BULB["id"]]})
            check(result["type"] == "create_entry", "an entry is made with the socket skipped")
        entry = result["result"]
        await hass.async_block_till_done()
        check(entry.data["enabled"] == [THERMO["id"], BULB["id"]], "two devices added")
        check(PLUG["id"] in entry.data["seen"], "the skipped socket is remembered")

        runtime = entry.runtime_data
        check(await until(lambda: all(d.available for d in runtime.devices.values())), "both devices connected")
        await hass.async_block_till_done()

        registry = er.async_get(hass)
        ids = {e.unique_id: e.entity_id for e in registry.entities.values() if e.platform == DOMAIN}
        print("       entities:", sorted(ids.values()))
        climate = ids[f"{THERMO['id']}_climate"]
        light = ids[f"{BULB['id']}_light"]
        state = hass.states.get(climate)
        check(
            state.state == "heat" and state.attributes["temperature"] == 25.0,
            f"climate heat at 25.0 ({state.state}, {state.attributes.get('temperature')})",
        )
        check(state.attributes["current_temperature"] == 24.9, "current temperature 24.9")
        mode = hass.states.get(ids[f"{THERMO['id']}_4"])
        check(
            mode.state == "home" and "home" in mode.attributes["options"],
            "mode select takes the value the schema left out",
        )
        check(f"{BULB['id']}_25" not in ids, "scene data is left out")
        dev = next(
            (
                d
                for d in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
                if (DOMAIN, THERMO["id"]) in d.identifiers
            ),
            None,
        )
        check(
            dev is not None and dev.model == "Floor-1" and dev.area_id == "badrum",
            f"device with model and room ({dev and dev.area_id})",
        )

        await hass.services.async_call(
            "climate", "set_temperature", {"entity_id": climate, "temperature": 21.5}, blocking=True
        )
        check(await until(lambda: thermo.dps["2"] == 215), "set temperature reaches the thermostat as 215")
        await hass.services.async_call("switch", "turn_on", {"entity_id": ids[f"{THERMO['id']}_9"]}, blocking=True)
        check(await until(lambda: thermo.dps["9"] is True), "child lock switched on")
        await hass.services.async_call(
            "number", "set_value", {"entity_id": ids[f"{THERMO['id']}_15"], "value": 45}, blocking=True
        )
        check(await until(lambda: thermo.dps["15"] == 45), "upper limit set")
        await hass.services.async_call(
            "climate", "set_hvac_mode", {"entity_id": climate, "hvac_mode": "off"}, blocking=True
        )
        check(await until(lambda: thermo.dps["1"] is False), "climate off turns the thermostat off")

        state = hass.states.get(light)
        check(
            state.state == "on" and state.attributes.get("color_mode") == "color_temp",
            f"light on in white ({state.attributes.get('color_mode')})",
        )
        check(state.attributes.get("color_temp_kelvin") == 6500, "white at the cold end")
        await hass.services.async_call(
            "light", "turn_on", {"entity_id": light, "hs_color": [120, 50], "brightness": 128}, blocking=True
        )
        check(await until(lambda: bulb.dps["21"] == "colour"), "light turned to colour")
        check(
            bulb.dps["24"] == f"{120:04x}{500:04x}{round(128 * 100 / 255 * 10):04x}",
            f"colour sent as hex ({bulb.dps['24']})",
        )
        await hass.async_block_till_done()
        state = hass.states.get(light)
        check(
            state.attributes.get("color_mode") == "hs" and round(state.attributes["hs_color"][0]) == 120,
            "light shows the colour",
        )
        await hass.services.async_call(
            "light", "turn_on", {"entity_id": light, "color_temp_kelvin": 2700, "brightness": 255}, blocking=True
        )
        check(
            await until(lambda: bulb.dps["21"] == "white" and bulb.dps["23"] == 0 and bulb.dps["22"] == 1000),
            "back to warm white, full",
        )

        await thermo.push({"3": 231})
        check(
            await until(lambda: hass.states.get(climate).attributes["current_temperature"] == 23.1),
            "a pushed temperature shows",
        )

        unknown = registry.async_get_entity_id("sensor", DOMAIN, f"{THERMO['id']}_101")
        check(unknown is not None and registry.async_get(unknown).disabled, "an unknown data point is added, disabled")

        # lost, then back when heard
        port = thermo.port
        await thermo.stop()
        check(await until(lambda: not runtime.devices[THERMO["id"]].available, 10), "thermostat unavailable when gone")
        await hass.async_block_till_done()
        check(hass.states.get(climate).state == "unavailable", "its entities unavailable")
        await thermo.start(port)
        runtime.listener._on_found(Found(THERMO["id"], "127.0.0.1", "3.4", None, 0.0))
        check(await until(lambda: runtime.devices[THERMO["id"]].available, 5), "back within seconds of being heard")

        # a new address is remembered without reloading
        runtime.listener._on_found(Found(BULB["id"], "127.0.0.2", "3.5", None, 0.0))
        await hass.async_block_till_done()
        check(entry.data["devices"][BULB["id"]]["ip"] == "127.0.0.2", "a new address is stored")
        check(await until(lambda: runtime.devices[BULB["id"]].available, 10), "and connected there")

        # Configure: search again
        account[STRIP["id"]] = rec(STRIP, strip)
        heard[STRIP["id"]] = Found(STRIP["id"], "127.0.0.1", "3.3", None, 0.0)
        with (
            patch(f"{P}.config_flow.scan", fake_scan),
            patch(f"{P}.cloud.TuyaCloud.fetch_devices", fake_fetch),
        ):
            options = hass.config_entries.options
            result = await options.async_init(entry.entry_id)
            check(result["step_id"] == "init", "Configure asks whether to fetch from the account")
            result = await options.async_configure(result["flow_id"], {"fetch_cloud": True})
            check(result["step_id"] == "devices", "then the list")
            field = next(iter(result["data_schema"].schema))
            labels = {o["value"]: o["label"] for o in result["data_schema"].schema[field].config["options"]}
            default = set(field.default())
            print("      ", *labels.values(), sep="\n       ")
            check(default == {THERMO["id"], BULB["id"], STRIP["id"]}, "added ones and the new heard one are ticked")
            check(
                "överhoppad tidigare" in labels[PLUG["id"]] and PLUG["id"] not in default,
                "the skipped socket is not offered as new",
            )
            check(" ny" in labels[STRIP["id"]], "the strip is marked new")
            check(result["description_placeholders"]["new"] == "1", "one new device counted")
            result = await options.async_configure(result["flow_id"], {"devices": [THERMO["id"], PLUG["id"]]})
            check(result["type"] == "create_entry", "Configure saved")
        await hass.async_block_till_done()
        entry = hass.config_entries.async_get_entry(entry.entry_id)
        check(entry.data["enabled"] == [THERMO["id"], PLUG["id"]], "bulb removed, socket added")
        check(STRIP["id"] in entry.data["seen"], "the strip, now skipped, is remembered")
        runtime = entry.runtime_data
        check(set(runtime.devices) == {THERMO["id"], PLUG["id"]}, "the reloaded entry runs the chosen devices")
        check(
            await until(lambda: runtime.devices[THERMO["id"]].available, 10), "thermostat connected again after reload"
        )
        check(not runtime.devices[PLUG["id"]].available, "the socket waits until it is heard")

        with patch(f"{P}.config_flow.scan", fake_scan):
            result = await options.async_init(entry.entry_id)
            result = await options.async_configure(result["flow_id"], {"fetch_cloud": False})
            field = next(iter(result["data_schema"].schema))
            check(STRIP["id"] not in field.default(), "a second search does not offer the strip as new")
            check(result["description_placeholders"]["new"] == "0", "nothing new")
            await options.async_configure(result["flow_id"], {"devices": [THERMO["id"], PLUG["id"]]})
        await hass.async_block_till_done()

        entry = hass.config_entries.async_get_entry(entry.entry_id)
        check(await hass.config_entries.async_unload(entry.entry_id), "entry unloads")
        await hass.async_stop()
    for fake in (thermo, bulb, strip):
        await fake.stop()
    print(f"\n{len(failures)} failures" if failures else "\nall ok")
    return 1 if failures else 0


if __name__ == "__main__":
    rc = asyncio.run(main())
    logging.shutdown()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(rc)
