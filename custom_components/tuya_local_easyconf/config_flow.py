"""Set-up and Configure: log in to Smart Life, search the network, choose devices.

Both end in the same list: every device of the account with a box to tick.
A device left unticked is skipped, not added, and remembered as seen, so a
later search does not offer it as new; it can be ticked any time later. A
device that is in the account but not heard on the network can be skipped
the same way, or ticked anyway: it is connected as soon as it is heard.
"""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector
import voluptuous as vol

from .cloud import CloudAuthError, CloudError, TuyaCloud, async_login_result, async_qr_token
from .const import (
    CATEGORY_NAMES,
    CONF_DEVICES,
    CONF_ENABLED,
    CONF_ENDPOINT,
    CONF_FOREIGN,
    CONF_SEEN,
    CONF_TERMINAL_ID,
    CONF_TOKEN_INFO,
    CONF_USER_CODE,
    DOMAIN,
    SCAN_SECONDS,
)
from .discovery import DiscoveryListener, Found, scan

LOGIN_KEYS = (CONF_USER_CODE, CONF_TOKEN_INFO, CONF_TERMINAL_ID, CONF_ENDPOINT)
CONF_FETCH_CLOUD = "fetch_cloud"
CONF_CHOSEN = "devices"

WORDS = {
    "en": {
        "absent": "not heard on the network",
        "new": "new",
        "skipped": "skipped before",
        "nokey": "no local key",
        "added": "added",
        "none": "none",
    },
    "sv": {
        "absent": "hörs inte på nätet",
        "new": "ny",
        "skipped": "överhoppad tidigare",
        "nokey": "saknar lokal nyckel",
        "added": "tillagd",
        "none": "inga",
    },
}


def _words(hass: HomeAssistant) -> dict[str, str]:
    return WORDS.get((hass.config.language or "en")[:2], WORDS["en"])


async def _search(
    hass: HomeAssistant,
    login: dict[str, Any] | None,
    known: dict[str, dict[str, Any]],
    listener: DiscoveryListener | None,
) -> tuple[dict[str, dict[str, Any]], dict[str, Found], dict[str, Any] | None]:
    """The account's devices (from the cloud, or as stored) with the addresses heard now.

    Returns the devices, everything heard, and a refreshed token if there was one.
    """
    new_token: dict[str, Any] = {}
    devices = {k: dict(v) for k, v in known.items()}
    if login:
        cloud = TuyaCloud(login, new_token.update)
        fetched = await hass.async_add_executor_job(cloud.fetch_devices)
        for dev_id, record in fetched.items():
            old = devices.get(dev_id, {})
            devices[dev_id] = {**record, "ip": old.get("ip"), "version": old.get("version")}
    heard = await scan(SCAN_SECONDS, listener)
    for dev_id, found in heard.items():
        if dev_id in devices:
            devices[dev_id]["ip"] = found.ip
            devices[dev_id]["version"] = found.version
    return devices, heard, (new_token or None)


def _choice_form_data(
    hass: HomeAssistant,
    devices: dict[str, dict[str, Any]],
    heard: dict[str, Found],
    enabled: list[str],
    seen: list[str],
    first_time: bool,
) -> tuple[list[selector.SelectOptionDict], list[str], str]:
    words = _words(hass)
    options: list[selector.SelectOptionDict] = []
    default: list[str] = []
    for dev_id, rec in sorted(devices.items(), key=lambda kv: kv[1].get("name", "").lower()):
        parts = [rec.get("name") or dev_id, CATEGORY_NAMES.get(rec.get("category", ""), rec.get("category") or "?")]
        if dev_id in heard:
            parts.append(f"{heard[dev_id].ip}, {heard[dev_id].version}")
        else:
            parts.append(words["absent"])
        if not rec.get("local_key"):
            parts.append(words["nokey"])
        is_new = dev_id not in seen
        if dev_id in enabled:
            parts.append(words["added"])
        elif not first_time:
            parts.append(words["new"] if is_new else words["skipped"])
        options.append(selector.SelectOptionDict(value=dev_id, label=" · ".join(parts)))
        if dev_id in enabled or (is_new and dev_id in heard and rec.get("local_key")):
            default.append(dev_id)
    foreign = [f"{f.ip} ({f.version}, {f.id})" for dev_id, f in heard.items() if dev_id not in devices]
    return options, default, ", ".join(foreign) or words["none"]


def _choice_schema(options: list[selector.SelectOptionDict], default: list[str]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional(CONF_CHOSEN, default=default): selector.SelectSelector(
                selector.SelectSelectorConfig(options=options, multiple=True, mode=selector.SelectSelectorMode.LIST)
            )
        }
    )


def _qr_schema(qr_token: str) -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional("qr"): selector.QrCodeSelector(
                selector.QrCodeSelectorConfig(
                    data=f"tuyaSmart--qrLogin?token={qr_token}",
                    scale=5,
                    error_correction_level=selector.QrErrorCorrectionLevel.QUARTILE,
                )
            )
        }
    )


class _LoginSteps:
    """The user code and QR code steps, shared by set-up and Configure."""

    hass: HomeAssistant
    _user_code: str = ""
    _qr: str = ""
    _login: dict[str, Any] | None = None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        placeholders = {"msg": "", "code": ""}
        if user_input is not None:
            self._user_code = user_input[CONF_USER_CODE].strip()
            ok, response = await async_qr_token(self.hass, self._user_code)
            if ok:
                self._qr = response["qrcode"]
                return await self.async_step_scan()
            errors["base"] = "login_error"
            placeholders = {"msg": str(response.get("msg", "")), "code": str(response.get("code", ""))}
        return self.async_show_form(  # type: ignore[attr-defined]
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_USER_CODE, default=self._user_code): str}),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_scan(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(step_id="scan", data_schema=_qr_schema(self._qr))  # type: ignore[attr-defined]
        ok, info = await async_login_result(self.hass, self._qr, self._user_code)
        if not ok:
            _, response = await async_qr_token(self.hass, self._user_code)
            self._qr = response.get("qrcode", self._qr)
            return self.async_show_form(  # type: ignore[attr-defined]
                step_id="scan",
                data_schema=_qr_schema(self._qr),
                errors={"base": "login_error"},
                description_placeholders={"msg": str(info.get("msg", "")), "code": str(info.get("code", ""))},
            )
        self._login = info
        return await self._after_login()

    async def _after_login(self) -> ConfigFlowResult:
        raise NotImplementedError


class TuyaLocalConfigFlow(_LoginSteps, ConfigFlow, domain=DOMAIN):
    """Set-up: log in, search, choose."""

    VERSION = 1

    def __init__(self) -> None:
        self._devices: dict[str, dict[str, Any]] = {}
        self._heard: dict[str, Found] = {}

    async def _after_login(self) -> ConfigFlowResult:
        assert self._login
        await self.async_set_unique_id(self._login[CONF_TOKEN_INFO]["uid"])
        self._abort_if_unique_id_configured()
        try:
            self._devices, self._heard, token = await _search(self.hass, self._login, {}, None)
        except CloudError as err:
            return self.async_abort(reason="cloud_error", description_placeholders={"error": str(err)})
        if token:
            self._login[CONF_TOKEN_INFO] = token
        return await self.async_step_devices()

    async def async_step_devices(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._login
        if user_input is not None:
            data = {k: self._login[k] for k in LOGIN_KEYS}
            data[CONF_DEVICES] = self._devices
            data[CONF_ENABLED] = [
                d for d in user_input.get(CONF_CHOSEN, []) if self._devices.get(d, {}).get("local_key")
            ]
            data[CONF_SEEN] = sorted(self._devices)
            data[CONF_FOREIGN] = {
                i: {"ip": f.ip, "version": f.version} for i, f in self._heard.items() if i not in self._devices
            }
            return self.async_create_entry(title=self._login.get("username") or "Smart Life", data=data)
        options, default, foreign = _choice_form_data(self.hass, self._devices, self._heard, [], [], first_time=True)
        heard_own = sum(1 for d in self._devices if d in self._heard)
        return self.async_show_form(
            step_id="devices",
            data_schema=_choice_schema(options, default),
            description_placeholders={"total": str(len(self._devices)), "heard": str(heard_own), "foreign": foreign},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return TuyaLocalOptionsFlow()


class TuyaLocalOptionsFlow(_LoginSteps, OptionsFlow):
    """Configure: search again, then add, keep or skip devices."""

    def __init__(self) -> None:
        self._devices: dict[str, dict[str, Any]] = {}
        self._heard: dict[str, Found] = {}
        self._token: dict[str, Any] | None = None

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(
                step_id="init",
                data_schema=vol.Schema({vol.Optional(CONF_FETCH_CLOUD, default=True): bool}),
            )
        login = {k: self.config_entry.data[k] for k in LOGIN_KEYS} if user_input[CONF_FETCH_CLOUD] else None
        return await self._run_search(login)

    async def _run_search(self, login: dict[str, Any] | None) -> ConfigFlowResult:
        runtime = getattr(self.config_entry, "runtime_data", None)
        listener = getattr(runtime, "listener", None)
        try:
            self._devices, self._heard, self._token = await _search(
                self.hass, login, self.config_entry.data.get(CONF_DEVICES, {}), listener
            )
        except CloudAuthError:
            self._user_code = self.config_entry.data.get(CONF_USER_CODE, "")
            return await self.async_step_user()
        except CloudError as err:
            return self.async_abort(reason="cloud_error", description_placeholders={"error": str(err)})
        # A connected device stops broadcasting: it counts as heard where it is.
        for dev_id, device in getattr(runtime, "devices", {}).items():
            if device.available and device.ip and dev_id not in self._heard:
                self._heard[dev_id] = Found(dev_id, device.ip, device.version or "?", None, 0.0)
        return await self.async_step_devices()

    async def _after_login(self) -> ConfigFlowResult:
        assert self._login
        if self._login[CONF_TOKEN_INFO]["uid"] != self.config_entry.unique_id:
            return self.async_abort(reason="wrong_account")
        return await self._run_search(self._login)

    async def async_step_devices(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        data = self.config_entry.data
        enabled = list(data.get(CONF_ENABLED, []))
        seen = list(data.get(CONF_SEEN, []))
        if user_input is not None:
            new = dict(data)
            if self._login:
                new.update({k: self._login[k] for k in LOGIN_KEYS})
            if self._token:
                new[CONF_TOKEN_INFO] = self._token
            new[CONF_DEVICES] = self._devices
            new[CONF_ENABLED] = [
                d for d in user_input.get(CONF_CHOSEN, []) if self._devices.get(d, {}).get("local_key")
            ]
            new[CONF_SEEN] = sorted(set(seen) | set(self._devices))
            new[CONF_FOREIGN] = {
                i: {"ip": f.ip, "version": f.version} for i, f in self._heard.items() if i not in self._devices
            }
            self.hass.config_entries.async_update_entry(self.config_entry, data=new)
            self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)
            return self.async_create_entry(data=dict(self.config_entry.options))
        options, default, foreign = _choice_form_data(
            self.hass, self._devices, self._heard, enabled, seen, first_time=False
        )
        new_count = sum(1 for d in self._devices if d not in seen)
        heard_own = sum(1 for d in self._devices if d in self._heard)
        return self.async_show_form(
            step_id="devices",
            data_schema=_choice_schema(options, default),
            description_placeholders={
                "total": str(len(self._devices)),
                "heard": str(heard_own),
                "new": str(new_count),
                "foreign": foreign,
            },
        )
