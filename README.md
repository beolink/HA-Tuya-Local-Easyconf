# Tuya Local Easyconf

Tuya and Smart Life devices in Home Assistant, controlled on the local network.

**Status: early.** Every protocol version is tested against a stand-in device, but only 3.4 (a floor heating thermostat) has been used with a real one so far. Reports about other devices are welcome.

## Install

Needs Home Assistant 2026.3 or later.

**HACS** → Custom repositories → `https://github.com/beolink/HA-Tuya-Local-Easyconf` as an Integration → download → restart Home Assistant.

**By hand**: copy `custom_components/tuya_local_easyconf/` into your `config/custom_components/` and restart.

Then Settings → Devices & services → Add integration → **Tuya Local Easyconf**. The user code is in the Smart Life app under Me, the cog, Account and Security, User Code.

## How it works

1. **Log in once with Smart Life.** Enter the user code from the Smart Life app and scan a QR code with the app, the same way as Home Assistant's own Tuya integration. No developer account is needed. The account gives each device's local key and data point schema.
2. **Search the network.** Devices are heard from their UDP broadcasts (ports 6666, 6667 and 7000), which give their address and protocol version (3.1 to 3.5).
3. **Choose devices.** Every device of the account is listed with a box to tick. A device you leave unticked is skipped and remembered, so it is not offered as new again. You can add it later. A device that is not heard right now does not stop the set-up: skip it, or tick it and it is connected as soon as it is heard.

After that, everything runs locally: one TCP connection per device on port 6668, changes pushed by the device, a heartbeat every 10 seconds, and a new connection when a device is heard again or changes address.

**Configure** searches again: it updates addresses, offers new devices (and, with the box ticked, fetches new devices and keys from the account, for example after a device was paired again), and lets you add or skip devices.

The login and the local keys are stored in Home Assistant's own configuration, like those of any other integration. The account is contacted at set-up and when you ask for it under Configure.

## Limits

- Devices behind a gateway (Zigbee, Bluetooth) are not controlled: they have no local connection of their own.
- Most devices take only one or a few local connections. If another local Tuya integration holds the device, it may not answer here.
- Firmware versions and Matter support are not shown: the Smart Life login does not give them.

## Entities

Made from each device's schema: Boolean data points become switches or binary sensors, Integer ones numbers or sensors (with scale and unit), Enum ones selects or sensors. Lights get one light entity (on and off, brightness, white temperature, colour). Thermostats get one climate entity. A data point the device reports but the schema does not know becomes a sensor that starts disabled.

## Development

```bash
python3.14 -m venv .venv && PIP_USER=0 .venv/bin/pip install homeassistant tuya-device-sharing-sdk tinytuya pytest pytest-asyncio ruff
.venv/bin/python -m pytest          # protocol, with a stand-in device checked against tinytuya
.venv/bin/python scripts/smoke_real_ha.py   # the whole integration in a real Home Assistant
.venv/bin/python scripts/build_strings.py   # after changing a text
```

## Versions

Releases are numbered by the calendar as `YY.M.N`: the year's last two digits, the month without a leading zero, and a running number that starts at 0 every month. The changelog says what changed.

## Licence

Apache 2.0. The icon in the integration's `brand` folder is Tuya's trademark, as Home Assistant's brands repository has it, and shows which devices the integration is for. Not made by, endorsed by or affiliated with Tuya.
