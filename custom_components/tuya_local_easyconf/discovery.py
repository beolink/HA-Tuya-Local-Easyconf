"""Finding Tuya devices on the local network from their UDP broadcasts.

Every few seconds a device that has no client connected broadcasts who it
is: plain JSON on port 6666 (3.1), AES-ECB with a key everyone knows on
6667 (3.3 and 3.4), AES-GCM with the same key on 7000 (3.5). 3.5 devices
also answer a request broadcast to port 7000, which a scan sends.

Other integrations (tuya-local, LocalTuya) listen on the same ports, so the
sockets share them (SO_REUSEADDR and SO_REUSEPORT): a broadcast reaches
every socket bound to the port.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextlib
from dataclasses import dataclass
import json
import logging
import socket
import time
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .protocol import (
    HEADER_55AA,
    HEADER_6699,
    PREFIX_55AA,
    PREFIX_6699,
    UDP_KEY,
    Cmd,
    ecb_decrypt,
    pack_6699,
)

_LOGGER = logging.getLogger(__name__)

PORTS = (6666, 6667, 7000)


@dataclass(slots=True)
class Found:
    """One device heard on the network."""

    id: str
    ip: str
    version: str
    product_key: str | None
    heard: float


def _json(data: bytes) -> dict[str, Any] | None:
    data = data.rstrip(b"\x00")
    start = data.find(b"{")
    if start < 0 or start > 4:
        return None
    try:
        value = json.loads(data[start:].decode(errors="replace"))
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def parse_broadcast(data: bytes) -> dict[str, Any] | None:
    """The JSON a device broadcasts, or None for anything else."""
    try:
        if data[:4] == PREFIX_6699:
            if len(data) < HEADER_6699.size + 12 + 16 + 4:
                return None
            head = data[: HEADER_6699.size]
            iv = data[HEADER_6699.size : HEADER_6699.size + 12]
            plain = AESGCM(UDP_KEY).decrypt(iv, data[HEADER_6699.size + 12 : -4], head[4:])
            return _json(plain)
        if data[:4] == PREFIX_55AA:
            length = HEADER_55AA.unpack_from(data)[3]
            body = data[HEADER_55AA.size : HEADER_55AA.size + length - 8]
            if (plain := _json(body)) is not None:
                return plain
            for skip in (4, 0):
                part = body[skip:]
                if part and len(part) % 16 == 0 and (plain := _json(ecb_decrypt(UDP_KEY, part))) is not None:
                    return plain
            return None
        if len(data) % 16 == 0:
            return _json(ecb_decrypt(UDP_KEY, data))
    except Exception:
        return None
    return None


def to_found(info: dict[str, Any], sender_ip: str) -> Found | None:
    if info.get("from") == "app":
        return None
    dev_id = info.get("gwId") or info.get("id")
    if not isinstance(dev_id, str) or not dev_id:
        return None
    version = str(info.get("version") or "3.3")
    return Found(dev_id, str(info.get("ip") or sender_ip), version, info.get("productKey"), time.monotonic())


class _Protocol(asyncio.DatagramProtocol):
    def __init__(self, on_found: Callable[[Found], None]) -> None:
        self._on_found = on_found

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        info = parse_broadcast(data)
        if info and (found := to_found(info, addr[0])):
            self._on_found(found)


def _socket(port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):
        with contextlib.suppress(OSError):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.setblocking(False)
    sock.bind(("", port))
    return sock


class DiscoveryListener:
    """Listens on the three ports and hands every device heard to callbacks."""

    def __init__(self) -> None:
        self._transports: list[asyncio.DatagramTransport] = []
        self._callbacks: set[Callable[[Found], None]] = set()
        self.found: dict[str, Found] = {}
        self.ports_open: list[int] = []

    def _on_found(self, found: Found) -> None:
        self.found[found.id] = found
        for callback in list(self._callbacks):
            callback(found)

    def subscribe(self, callback: Callable[[Found], None]) -> Callable[[], None]:
        self._callbacks.add(callback)
        return lambda: self._callbacks.discard(callback)

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        for port in PORTS:
            try:
                sock = _socket(port)
            except OSError as err:
                _LOGGER.warning("Cannot listen for Tuya devices on UDP %s: %s", port, err)
                continue
            transport, _ = await loop.create_datagram_endpoint(lambda: _Protocol(self._on_found), sock=sock)
            self._transports.append(transport)
            self.ports_open.append(port)

    def ask_35_devices(self) -> None:
        """Broadcast the request 3.5 devices answer on port 7000."""
        try:
            local_ip = _local_ip()
            body = json.dumps({"from": "app", "ip": local_ip}).encode()
            frame = pack_6699(0, Cmd.REQ_DEVINFO, body, UDP_KEY)
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.sendto(frame, ("255.255.255.255", 7000))
        except OSError as err:
            _LOGGER.debug("Could not ask 3.5 devices: %s", err)

    def stop(self) -> None:
        for transport in self._transports:
            transport.close()
        self._transports.clear()
        self.ports_open.clear()


def _local_ip() -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.connect(("10.255.255.255", 1))
            return sock.getsockname()[0]
        except OSError:
            return "127.0.0.1"


async def scan(seconds: float, listener: DiscoveryListener | None = None) -> dict[str, Found]:
    """Listen for a while and return every device heard, by id.

    With a running listener its findings so far count too, since devices
    with a connected client stop broadcasting.
    """
    own = listener is None
    lst = listener or DiscoveryListener()
    if own:
        await lst.start()
    heard: dict[str, Found] = {}
    unsub = lst.subscribe(lambda f: heard.__setitem__(f.id, f))
    try:
        lst.ask_35_devices()
        await asyncio.sleep(seconds / 2)
        lst.ask_35_devices()
        await asyncio.sleep(seconds / 2)
    finally:
        unsub()
        if own:
            lst.stop()
    if not own:
        return {**lst.found, **heard}
    return heard
