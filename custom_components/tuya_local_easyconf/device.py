"""One Tuya device while Home Assistant runs: the connection kept, the state held.

The device is connected when its address is known, from the config entry or
from a broadcast. Lost, it is tried again after 5, 10, 30 and then every 60
seconds, at once when a broadcast says it is back. When the protocol version
is not known (the device was never heard) the versions are tried in turn.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextlib
import logging
import time
from typing import Any

from homeassistant.core import HomeAssistant, callback

from .discovery import Found
from .protocol import TCP_PORT, TuyaConnection, TuyaKeyError

_LOGGER = logging.getLogger(__name__)

HEARTBEAT = 10.0
STALE = 30.0
BACKOFF = (5, 10, 30, 60)
TRY_VERSIONS = ("3.4", "3.3", "3.5", "3.1")


class TuyaLocalDevice:
    """Keeps one device connected and tells its entities about changes."""

    def __init__(
        self,
        hass: HomeAssistant,
        record: dict[str, Any],
        on_address: Callable[[str, str, str], None],
    ) -> None:
        self.hass = hass
        self.record = record
        self.id: str = record["id"]
        self.ip: str | None = record.get("ip")
        self.version: str | None = record.get("version")
        self.dps: dict[str, Any] = {}
        self.available = False
        self.last_error: str | None = None
        self._on_address = on_address
        self._listeners: set[Callable[[], None]] = set()
        self._conn: TuyaConnection | None = None
        self._task: asyncio.Task | None = None
        self._wake = asyncio.Event()
        self._lost = asyncio.Event()
        self._stopping = False
        self._failures = 0
        self._first_status = asyncio.Event()

    # entities

    @callback
    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    @callback
    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    async def async_set(self, dps: dict[str, Any]) -> None:
        if not self._conn or not self._conn.connected:
            raise ConnectionError(f"{self.record.get('name')} is not connected")
        await self._conn.set_dps(dps)
        self.dps.update(dps)  # the device confirms with a status a moment later
        self._notify()

    # life

    def start(self) -> None:
        self._task = self.hass.async_create_background_task(self._run(), f"tuya_local_easyconf {self.id}")

    async def stop(self) -> None:
        self._stopping = True
        self._wake.set()
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        if self._conn:
            await self._conn.close()

    @callback
    def heard(self, found: Found) -> None:
        """A broadcast from this device: maybe a new address, and certainly not connected now."""
        changed = found.ip != self.ip or found.version != self.version
        if changed:
            _LOGGER.info("%s is at %s, protocol %s", self.record.get("name"), found.ip, found.version)
            self.ip, self.version = found.ip, found.version
            self._on_address(self.id, found.ip, found.version)
        if not self.available or changed:
            self._wake.set()

    def _versions(self) -> tuple[str, ...]:
        if self.version:
            return (self.version,)
        return TRY_VERSIONS

    async def _run(self) -> None:
        while not self._stopping:
            if not self.ip:
                await self._wait_for_wake(None)
                continue
            connected = False
            for version in self._versions():
                try:
                    await self._connect(version)
                    connected = True
                    break
                except TuyaKeyError as err:
                    self.last_error = f"key: {err}"
                    _LOGGER.debug("%s, protocol %s: %s", self.id, version, err)
                except (OSError, TimeoutError, ConnectionError, asyncio.IncompleteReadError, ValueError) as err:
                    self.last_error = str(err) or type(err).__name__
                    _LOGGER.debug("%s, protocol %s: %s", self.id, version, self.last_error)
            if connected:
                self._failures = 0
                await self._keep_alive()
            if self._stopping:
                return
            self._set_available(False)
            delay = BACKOFF[min(self._failures, len(BACKOFF) - 1)]
            self._failures += 1
            await self._wait_for_wake(delay)

    async def _wait_for_wake(self, delay: float | None) -> None:
        self._wake.clear()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._wake.wait(), delay)

    async def _connect(self, version: str) -> None:
        assert self.ip
        self._lost.clear()
        conn = TuyaConnection(
            self.id,
            self.record["local_key"],
            version,
            self._on_dps,
            self._on_lost,
            dp_ids=list(self.record.get("dps", {})),
        )
        self._first_status.clear()
        await conn.connect(self.ip, self.record.get("port", TCP_PORT))
        self._conn = conn
        await conn.query()
        try:
            # A wrong version or key shows as silence: no status comes back.
            await asyncio.wait_for(self._first_status.wait(), 6)
        except TimeoutError:
            await conn.close()
            raise TimeoutError(f"no status from {self.ip} with protocol {version}") from None
        if self.version != version:
            self.version = version
            self._on_address(self.id, self.ip, version)
        self.last_error = None
        self._set_available(True)

    async def _keep_alive(self) -> None:
        assert self._conn
        while not self._stopping and self._conn.connected and not self._lost.is_set():
            try:
                await asyncio.wait_for(self._lost.wait(), HEARTBEAT)
                break
            except TimeoutError:
                pass
            if time.monotonic() - self._conn.last_seen > STALE:
                _LOGGER.debug("%s: nothing heard for %s s", self.id, STALE)
                break
            try:
                await self._conn.heartbeat()
            except (OSError, ConnectionError):
                break
        await self._conn.close()

    def _on_dps(self, dps: dict[str, Any]) -> None:
        self.dps.update(dps)
        self._first_status.set()
        self._notify()

    def _on_lost(self, error: Exception | None) -> None:
        if error:
            self.last_error = str(error) or type(error).__name__
        self._lost.set()

    @callback
    def _set_available(self, available: bool) -> None:
        if available != self.available:
            self.available = available
            self._notify()
