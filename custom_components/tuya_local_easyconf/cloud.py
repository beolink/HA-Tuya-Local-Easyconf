"""The one-time trip to the Smart Life account: local keys and data point schemas.

Used only by the set-up and the search under Configure. Once the devices
are in the config entry nothing here runs: the integration talks to the
devices on the local network only.

The login is the user code from the Smart Life app plus a QR code the app
scans, the same as Home Assistant's own Tuya integration.
"""

from __future__ import annotations

from collections.abc import Callable
import json
import logging
from typing import Any

from homeassistant.core import HomeAssistant

from .const import (
    CONF_ENDPOINT,
    CONF_TERMINAL_ID,
    CONF_TOKEN_INFO,
    CONF_USER_CODE,
    TUYA_CLIENT_ID,
    TUYA_SCHEMA,
)

_LOGGER = logging.getLogger(__name__)


class CloudError(Exception):
    """The account could not be read."""


class CloudAuthError(CloudError):
    """The login is no longer valid: a new QR code is needed."""


async def async_qr_token(hass: HomeAssistant, user_code: str) -> tuple[bool, dict[str, Any]]:
    """Ask for a QR login. On success the result holds the token to show as a QR code."""
    from tuya_sharing import LoginControl

    response = await hass.async_add_executor_job(LoginControl().qr_code, TUYA_CLIENT_ID, TUYA_SCHEMA, user_code)
    if response.get("success"):
        return True, {"qrcode": response["result"]["qrcode"]}
    return False, response


async def async_login_result(hass: HomeAssistant, qr_token: str, user_code: str) -> tuple[bool, dict[str, Any]]:
    """After the app has scanned: the login to keep, or the error."""
    from tuya_sharing import LoginControl

    ok, info = await hass.async_add_executor_job(LoginControl().login_result, qr_token, TUYA_CLIENT_ID, user_code)
    if not ok:
        return False, info
    return True, {
        CONF_USER_CODE: user_code,
        CONF_TOKEN_INFO: {
            "t": info["t"],
            "uid": info["uid"],
            "expire_time": info["expire_time"],
            "access_token": info["access_token"],
            "refresh_token": info["refresh_token"],
        },
        CONF_TERMINAL_ID: info[CONF_TERMINAL_ID],
        CONF_ENDPOINT: info[CONF_ENDPOINT],
        "username": info.get("username"),
    }


def _values(text: Any) -> dict[str, Any]:
    if isinstance(text, dict):
        return text
    try:
        value = json.loads(text or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def build_device(
    item: dict[str, Any], spec: dict[str, Any], status: dict[str, Any], room: str | None
) -> dict[str, Any]:
    """One device as stored in the config entry: identity, key and data points by number."""
    functions = {f["code"]: f for f in spec.get("functions", [])}
    readable = {s["code"]: s for s in spec.get("status", [])}
    dps: dict[str, dict[str, Any]] = {}
    for rel in status.get("dpStatusRelationDTOS", []):
        code = rel.get("statusCode")
        if not code:
            continue
        writable, reported = code in functions, code in readable
        mode = "rw" if writable and reported else "wr" if writable else "ro"
        source = functions.get(code) or readable.get(code) or {}
        values = _values(rel.get("valueDesc")) or _values(source.get("values"))
        dps[str(rel["dpId"])] = {
            "code": code,
            "type": rel.get("valueType") or source.get("type") or "String",
            "values": values,
            "mode": mode,
            "convert": rel.get("valueConvert") or "default",
            "local": bool(rel.get("supportLocal", True)),
        }
    return {
        "id": item["id"],
        "name": item.get("name") or item["id"],
        "local_key": item.get("local_key") or "",
        "category": item.get("category") or "",
        "product_id": item.get("product_id") or "",
        "product_name": item.get("product_name") or "",
        "uuid": item.get("uuid") or "",
        "sub": bool(item.get("sub")),
        "room": room,
        "dps": dps,
    }


class TuyaCloud:
    """Reads the account with a stored login; hands refreshed tokens to on_token."""

    def __init__(self, login: dict[str, Any], on_token: Callable[[dict[str, Any]], None]) -> None:
        self._login = login
        self._on_token = on_token

    def _api(self):
        from tuya_sharing.customerapi import CustomerApi, CustomerTokenInfo, SharingTokenListener

        on_token = self._on_token

        class _Listener(SharingTokenListener):
            def update_token(self, token_info: dict[str, Any]) -> None:
                on_token(token_info)

        return CustomerApi(
            CustomerTokenInfo(self._login[CONF_TOKEN_INFO]),
            TUYA_CLIENT_ID,
            self._login[CONF_USER_CODE],
            self._login[CONF_ENDPOINT],
            _Listener(),
        )

    def fetch_devices(self) -> dict[str, dict[str, Any]]:
        """Every device in every home of the account. Blocking: run in the executor."""
        from tuya_sharing.exceptions import ApiRequestException

        api = self._api()

        def get(path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
            try:
                response = api.get(path, params)
            except ApiRequestException as err:
                if str(getattr(err, "error_code", "")) in {"1010", "1011", "1012", "1013"}:
                    raise CloudAuthError(str(err)) from err
                raise CloudError(str(err)) from err
            except Exception as err:
                raise CloudError(str(err)) from err
            if response is None:
                raise CloudError(f"no answer for {path}")
            return response

        homes = get("/v1.0/m/life/users/homes").get("result") or []
        devices: dict[str, dict[str, Any]] = {}
        for home in homes:
            items = get("/v1.0/m/life/ha/home/devices", {"homeId": str(home["ownerId"])}).get("result") or []
            for item in items:
                dev_id = item["id"]
                spec = get(f"/v1.1/m/life/{dev_id}/specifications").get("result") or {}
                status = get(f"/v1.0/m/life/devices/{dev_id}/status").get("result") or {}
                try:
                    room = (get(f"/v1.0/m/thing/ha/{dev_id}/room").get("result") or {}).get("name")
                except CloudError:
                    room = None
                devices[dev_id] = build_device(item, spec, status, room)
        _LOGGER.debug("Smart Life account has %d devices", len(devices))
        return devices
