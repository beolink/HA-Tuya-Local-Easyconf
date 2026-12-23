"""Which entities a device gets, read from its data point schema.

Every data point becomes one entity by its type and whether it can be set:
Boolean a switch or a binary sensor, Integer a number or a sensor, Enum a
select or a sensor. Lights and thermostats get one light or climate entity
for their main data points, and the rest as above. A data point the device
reports but the schema does not know becomes a sensor that starts disabled.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .const import CLIMATE_CATEGORIES, LIGHT_CATEGORIES

LIGHT_CODES = {
    "switch_led",
    "switch_led_1",
    "bright_value",
    "bright_value_v2",
    "bright_value_1",
    "temp_value",
    "temp_value_v2",
    "colour_data",
    "colour_data_v2",
    "work_mode",
}
CLIMATE_CODES = {"switch", "temp_set", "temp_current", "upper_temp_f", "temp_set_f", "temp_current_f"}

# Data points left out: scenes, programmes and other blobs nobody sets by hand.
SKIP_CODES_PREFIX = ("scene_data", "flash_scene", "control_data", "music_data", "week_program", "program", "rgbic")

# Plain names for common codes. Anything else gets its code, made readable.
NAMES = {
    "switch": "Power",
    "switch_led": "Light",
    "child_lock": "Child lock",
    "temp_set": "Target temperature",
    "temp_current": "Temperature",
    "va_temperature": "Temperature",
    "va_humidity": "Humidity",
    "humidity_value": "Humidity",
    "upper_temp": "Upper temperature limit",
    "lower_temp": "Lower temperature limit",
    "temp_correction": "Temperature correction",
    "frost": "Frost protection",
    "sound": "Sound",
    "fault": "Fault",
    "mode": "Mode",
    "work_mode": "Light mode",
    "cur_power": "Power",
    "cur_voltage": "Voltage",
    "cur_current": "Current",
    "add_ele": "Energy",
    "battery_percentage": "Battery",
    "relay_status": "Power-on behaviour",
    "light_mode": "Indicator light",
    "countdown_1": "Countdown",
    "countdown": "Countdown",
}


def readable(code: str) -> str:
    if code in NAMES:
        return NAMES[code]
    if code.startswith("switch_") and code[7:].isdigit():
        return f"Switch {code[7:]}"
    return code.replace("_", " ").strip().capitalize()


@dataclass(slots=True)
class DataPoint:
    """One data point as the schema describes it."""

    dp: str
    code: str
    type: str
    values: dict[str, Any] = field(default_factory=dict)
    mode: str = "ro"
    convert: str = "default"
    known: bool = True

    @property
    def writable(self) -> bool:
        return self.mode in ("rw", "wr")

    @property
    def scale(self) -> int:
        try:
            return int(self.values.get("scale", 0))
        except (TypeError, ValueError):
            return 0

    @property
    def unit(self) -> str | None:
        unit = self.values.get("unit")
        return unit or None

    def to_number(self, raw: Any) -> float | None:
        if raw is None or isinstance(raw, bool):
            return None
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return None
        return value / (10**self.scale) if self.scale else value

    def from_number(self, value: float) -> int:
        return round(value * (10**self.scale))

    @property
    def options(self) -> list[str]:
        rng = self.values.get("range")
        return [str(x) for x in rng] if isinstance(rng, list) else []


@dataclass(slots=True)
class Plan:
    """The entities for one device."""

    light: dict[str, DataPoint] | None = None  # by role: switch, bright, temp, colour, mode
    climate: dict[str, DataPoint] | None = None  # by role: switch, target, current
    switches: list[DataPoint] = field(default_factory=list)
    binary_sensors: list[DataPoint] = field(default_factory=list)
    numbers: list[DataPoint] = field(default_factory=list)
    selects: list[DataPoint] = field(default_factory=list)
    sensors: list[DataPoint] = field(default_factory=list)


def datapoints(device: dict[str, Any]) -> dict[str, DataPoint]:
    return {
        dp: DataPoint(
            dp,
            info["code"],
            info.get("type", "String"),
            info.get("values") or {},
            info.get("mode", "ro"),
            info.get("convert", "default"),
        )
        for dp, info in device.get("dps", {}).items()
    }


def _first(by_code: dict[str, DataPoint], *codes: str) -> DataPoint | None:
    for code in codes:
        if code in by_code:
            return by_code[code]
    return None


def plan(device: dict[str, Any], live_dps: list[str] | None = None) -> Plan:
    """The entities for a device; live_dps are data points it has reported."""
    points = datapoints(device)
    by_code = {p.code: p for p in points.values()}
    used: set[str] = set()
    result = Plan()
    category = device.get("category", "")

    if category in LIGHT_CATEGORIES and (switch := _first(by_code, "switch_led", "switch_led_1")):
        roles = {"switch": switch}
        for role, codes in (
            ("bright", ("bright_value_v2", "bright_value", "bright_value_1")),
            ("temp", ("temp_value_v2", "temp_value")),
            ("colour", ("colour_data_v2", "colour_data")),
            ("mode", ("work_mode",)),
        ):
            if point := _first(by_code, *codes):
                roles[role] = point
        result.light = roles
        used |= {p.dp for p in roles.values() if p.code != "work_mode"}

    if category in CLIMATE_CATEGORIES and (target := _first(by_code, "temp_set", "temp_set_f")):
        roles = {"target": target}
        if switch := by_code.get("switch"):
            roles["switch"] = switch
        if current := _first(by_code, "temp_current", "temp_current_f"):
            roles["current"] = current
        result.climate = roles
        used |= {p.dp for p in roles.values()}

    for point in points.values():
        if point.dp in used or point.code.startswith(SKIP_CODES_PREFIX):
            continue
        kind = point.type.lower()
        if kind == "boolean":
            (result.switches if point.writable else result.binary_sensors).append(point)
        elif kind in ("integer", "value"):
            (result.numbers if point.writable else result.sensors).append(point)
        elif kind == "enum":
            (result.selects if point.writable else result.sensors).append(point)
        elif kind in ("bitmap", "string", "json") and not point.writable:
            result.sensors.append(point)
        # writable strings, JSON and raw data are left out

    for dp in live_dps or []:
        if dp not in points:
            result.sensors.append(DataPoint(dp, f"dp_{dp}", "Unknown", known=False))
    return result


# --- light colours as the device has them locally ---------------------------


def decode_colour(raw: Any, convert: str) -> tuple[float, float, float] | None:
    """(hue 0-360, saturation 0-100, value 0-100) from a colour data point."""
    if not isinstance(raw, str) or not raw:
        return None
    if raw.startswith("{"):
        try:
            import json

            data = json.loads(raw)
            top = 1000 if "v2" in convert else 255
            return float(data["h"]), float(data["s"]) * 100 / top, float(data["v"]) * 100 / top
        except (ValueError, KeyError, TypeError):
            return None
    try:
        if len(raw) == 12:  # v2: hhhhssssvvvv, s and v 0-1000
            return int(raw[0:4], 16), int(raw[4:8], 16) / 10, int(raw[8:12], 16) / 10
        if len(raw) == 14:  # v1: rrggbb0hhhssvv, s and v 0-255
            return int(raw[7:10], 16), int(raw[10:12], 16) * 100 / 255, int(raw[12:14], 16) * 100 / 255
    except ValueError:
        return None
    return None


def encode_colour(hue: float, sat: float, val: float, v2: bool, like: Any = None) -> str:
    """The colour data point for (hue 0-360, saturation 0-100, value 0-100), in the form the device used."""
    if isinstance(like, str) and like.startswith("{"):
        import json

        top = 1000 if v2 else 255
        return json.dumps(
            {"h": round(hue), "s": round(sat * top / 100), "v": round(val * top / 100)}, separators=(",", ":")
        )
    if v2:
        return f"{round(hue):04x}{round(sat * 10):04x}{round(val * 10):04x}"
    import colorsys

    r, g, b = colorsys.hsv_to_rgb(hue / 360, sat / 100, val / 100)
    return f"{round(r * 255):02x}{round(g * 255):02x}{round(b * 255):02x}0{round(hue):03x}{round(sat * 2.55):02x}{round(val * 2.55):02x}"
