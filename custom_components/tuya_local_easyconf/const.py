"""Constants for Tuya Local Easyconf."""

from __future__ import annotations

from homeassistant.const import Platform

DOMAIN = "tuya_local_easyconf"

# The Smart Life login with a user code and a QR code: the same client as
# Home Assistant's own Tuya integration, so no developer account is needed.
TUYA_CLIENT_ID = "HA_3y9q4ak7g4ephrvke"
TUYA_SCHEMA = "haauthorize"

CONF_USER_CODE = "user_code"
CONF_TOKEN_INFO = "token_info"
CONF_TERMINAL_ID = "terminal_id"
CONF_ENDPOINT = "endpoint"
CONF_DEVICES = "devices"  # every device the account has, by id
CONF_ENABLED = "enabled"  # ids added to Home Assistant
CONF_SEEN = "seen"  # ids already offered once: skipped ones are not new again
CONF_FOREIGN = "foreign"  # found on the network, not in the account: {id: {ip, version, product_key}}

SCAN_SECONDS = 8.0

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.CLIMATE,
    Platform.LIGHT,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]

# Categories whose main function becomes one light or one climate entity.
LIGHT_CATEGORIES = {"dj", "dd", "xdd", "fwd", "dc", "tgq", "fsd", "tyndj", "sxd", "ykq"}
CLIMATE_CATEGORIES = {"wk", "wkf", "kt", "rs", "qn"}

# A short name for the device kind in lists, by Tuya category.
CATEGORY_NAMES = {
    "dj": "light",
    "dd": "light strip",
    "xdd": "ceiling light",
    "fwd": "ambient light",
    "dc": "string lights",
    "tgq": "dimmer",
    "kg": "switch",
    "cz": "socket",
    "pc": "power strip",
    "wk": "thermostat",
    "wkf": "radiator valve",
    "kt": "air conditioner",
    "qn": "heater",
    "rs": "water heater",
    "cl": "curtain",
    "fs": "fan",
    "wsdcg": "temperature and humidity sensor",
    "mcs": "door sensor",
    "pir": "motion sensor",
    "zndb": "energy meter",
    "dlq": "breaker",
    "cs": "dehumidifier",
    "jsq": "humidifier",
    "kj": "air purifier",
    "sd": "robot vacuum",
}
