"""Lights: on and off, brightness, white temperature and colour in one entity."""

from __future__ import annotations

from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_HS_COLOR,
    ColorMode,
    LightEntity,
)

from .entity import TuyaEntity
from .model import DataPoint, decode_colour, encode_colour
from .runtime import setup_platform

WARM_K = 2700
COLD_K = 6500


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    setup_platform(
        entry, async_add_entities, lambda device, plan: [TuyaLight(device, plan.light)] if plan.light else []
    )


def _span(point: DataPoint, default_max: int) -> tuple[int, int]:
    v = point.values
    lo = int(v.get("min", 0))
    hi = int(v.get("max", default_max))
    return lo, hi if hi > lo else default_max


class TuyaLight(TuyaEntity, LightEntity):
    _attr_name = None
    _attr_min_color_temp_kelvin = WARM_K
    _attr_max_color_temp_kelvin = COLD_K

    def __init__(self, device, roles: dict[str, DataPoint]) -> None:
        super().__init__(device, "light")
        self.roles = roles
        modes: set[ColorMode] = set()
        if "colour" in roles:
            modes.add(ColorMode.HS)
        if "temp" in roles:
            modes.add(ColorMode.COLOR_TEMP)
        if not modes:
            modes.add(ColorMode.BRIGHTNESS if "bright" in roles else ColorMode.ONOFF)
        self._attr_supported_color_modes = modes

    def _raw(self, role: str) -> Any:
        point = self.roles.get(role)
        return self.device.dps.get(point.dp) if point else None

    @property
    def _v2(self) -> bool:
        colour = self.roles.get("colour")
        return bool(colour and ("v2" in colour.code or "v2" in colour.convert))

    @property
    def _colour(self) -> tuple[float, float, float] | None:
        colour = self.roles.get("colour")
        return decode_colour(self._raw("colour"), "v2" if self._v2 else (colour.convert if colour else ""))

    @property
    def _in_colour(self) -> bool:
        return "colour" in self.roles and self._raw("mode") == "colour"

    @property
    def color_mode(self) -> ColorMode:
        if self._in_colour:
            return ColorMode.HS
        if "temp" in self.roles:
            return ColorMode.COLOR_TEMP
        return next(iter(self._attr_supported_color_modes))

    @property
    def is_on(self) -> bool | None:
        raw = self._raw("switch")
        return None if raw is None else bool(raw)

    @property
    def brightness(self) -> int | None:
        if self._in_colour and (hsv := self._colour):
            return round(hsv[2] * 255 / 100)
        point = self.roles.get("bright")
        raw = self._raw("bright")
        if point is None or raw is None:
            return None
        lo, hi = _span(point, 1000)
        return max(1, round((int(raw) - lo) * 254 / (hi - lo)) + 1)

    @property
    def color_temp_kelvin(self) -> int | None:
        point = self.roles.get("temp")
        raw = self._raw("temp")
        if point is None or raw is None:
            return None
        lo, hi = _span(point, 1000)
        return round(WARM_K + (int(raw) - lo) * (COLD_K - WARM_K) / (hi - lo))

    @property
    def hs_color(self) -> tuple[float, float] | None:
        hsv = self._colour
        return (hsv[0], hsv[1]) if hsv else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        roles = self.roles
        dps: dict[str, Any] = {roles["switch"].dp: True}
        brightness = kwargs.get(ATTR_BRIGHTNESS)
        if ATTR_HS_COLOR in kwargs and "colour" in roles:
            hue, sat = kwargs[ATTR_HS_COLOR]
            val = brightness * 100 / 255 if brightness is not None else (self._colour or (0, 0, 100))[2]
            dps[roles["colour"].dp] = encode_colour(hue, sat, max(val, 1), self._v2, self._raw("colour"))
            if "mode" in roles:
                dps[roles["mode"].dp] = "colour"
        elif ATTR_COLOR_TEMP_KELVIN in kwargs and "temp" in roles:
            lo, hi = _span(roles["temp"], 1000)
            kelvin = min(max(kwargs[ATTR_COLOR_TEMP_KELVIN], WARM_K), COLD_K)
            dps[roles["temp"].dp] = round(lo + (kelvin - WARM_K) * (hi - lo) / (COLD_K - WARM_K))
            if "mode" in roles:
                dps[roles["mode"].dp] = "white"
        if brightness is not None and ATTR_HS_COLOR not in kwargs:
            if self._in_colour and ATTR_COLOR_TEMP_KELVIN not in kwargs and (hsv := self._colour):
                dps[roles["colour"].dp] = encode_colour(
                    hsv[0], hsv[1], max(brightness * 100 / 255, 1), self._v2, self._raw("colour")
                )
            elif "bright" in roles:
                lo, hi = _span(roles["bright"], 1000)
                dps[roles["bright"].dp] = round(lo + (brightness - 1) * (hi - lo) / 254)
        await self._set(dps)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set({self.roles["switch"].dp: False})
