"""Tuya's local protocol, versions 3.1 to 3.5, over asyncio.

Nothing here knows Home Assistant: the tests drive it against a stand-in
device, and that stand-in is in turn checked against tinytuya.

Frames come in two shapes. 3.1 to 3.4 use ``000055AA``: a 16-byte header
(prefix, sequence number, command, length), the payload, then a CRC32
(up to 3.3) or an HMAC-SHA256 (3.4) and the suffix ``0000AA55``. 3.5 uses
``00006699``: an 18-byte header, a 12-byte IV, the AES-GCM ciphertext with
the header as associated data, the 16-byte tag and the suffix ``00009966``.
Frames from a device start their payload with a 4-byte return code.

3.4 and 3.5 agree on a session key first: the client sends a nonce, the
device answers with its own nonce and an HMAC of ours, the client answers
with an HMAC of the device's. The session key is the two nonces XOR-ed and
encrypted with the device's local key.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
from collections.abc import Callable
import contextlib
from dataclasses import dataclass
from enum import IntEnum
import hashlib
import hmac
import json
import logging
import os
import struct
import time
from typing import Any

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_LOGGER = logging.getLogger(__name__)

PREFIX_55AA = b"\x00\x00\x55\xaa"
SUFFIX_55AA = b"\x00\x00\xaa\x55"
PREFIX_6699 = b"\x00\x00\x66\x99"
SUFFIX_6699 = b"\x00\x00\x99\x66"
HEADER_55AA = struct.Struct(">4I")
HEADER_6699 = struct.Struct(">IHIII")
MAX_PAYLOAD = 64 * 1024

TCP_PORT = 6668
UDP_KEY = hashlib.md5(b"yGAdlopoPVldABfn").digest()


class Cmd(IntEnum):
    """The commands this integration sends or expects."""

    SESS_KEY_NEG_START = 3
    SESS_KEY_NEG_RESP = 4
    SESS_KEY_NEG_FINISH = 5
    CONTROL = 7
    STATUS = 8
    HEART_BEAT = 9
    DP_QUERY = 10
    CONTROL_NEW = 13
    DP_QUERY_NEW = 16
    UPDATEDPS = 18
    UDP_NEW = 19
    BROADCAST_LPV34 = 35
    REQ_DEVINFO = 37
    LAN_EXT_STREAM = 64


# Commands sent without the "3.x" + 12 zero bytes version header.
NO_VERSION_HEADER = {
    Cmd.DP_QUERY,
    Cmd.DP_QUERY_NEW,
    Cmd.UPDATEDPS,
    Cmd.HEART_BEAT,
    Cmd.SESS_KEY_NEG_START,
    Cmd.SESS_KEY_NEG_RESP,
    Cmd.SESS_KEY_NEG_FINISH,
    Cmd.LAN_EXT_STREAM,
}

SUPPORTED_VERSIONS = ("3.1", "3.2", "3.3", "3.4", "3.5")


class TuyaProtocolError(Exception):
    """A frame that cannot be read or a handshake that failed."""


class TuyaKeyError(TuyaProtocolError):
    """The device did not accept the local key."""


# --- crypto -----------------------------------------------------------------


def _pad(data: bytes) -> bytes:
    n = 16 - len(data) % 16
    return data + bytes([n]) * n


def _unpad(data: bytes) -> bytes:
    if not data:
        return data
    n = data[-1]
    if 0 < n <= 16 and data[-n:] == bytes([n]) * n:
        return data[:-n]
    return data


def ecb_encrypt(key: bytes, data: bytes, pad: bool = True) -> bytes:
    enc = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return enc.update(_pad(data) if pad else data) + enc.finalize()


def ecb_decrypt(key: bytes, data: bytes, unpad: bool = True) -> bytes:
    if len(data) % 16:
        raise TuyaProtocolError(f"ciphertext of {len(data)} bytes is not whole blocks")
    dec = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
    out = dec.update(data) + dec.finalize()
    return _unpad(out) if unpad else out


# --- frames -----------------------------------------------------------------


@dataclass(slots=True)
class Frame:
    """One frame as read: for 6699 the payload is already decrypted."""

    prefix: bytes
    seqno: int
    cmd: int
    payload: bytes


def pack_55aa(seqno: int, cmd: int, payload: bytes, hmac_key: bytes | None = None) -> bytes:
    footer = 36 if hmac_key else 8
    head = HEADER_55AA.pack(0x55AA, seqno, cmd, len(payload) + footer)
    data = head + payload
    if hmac_key:
        return data + hmac.new(hmac_key, data, hashlib.sha256).digest() + SUFFIX_55AA
    return data + struct.pack(">I", binascii.crc32(data) & 0xFFFFFFFF) + SUFFIX_55AA


def pack_6699(seqno: int, cmd: int, plaintext: bytes, key: bytes, iv: bytes | None = None) -> bytes:
    iv = iv or os.urandom(12)
    head = HEADER_6699.pack(0x6699, 0, seqno, cmd, 12 + len(plaintext) + 16)
    return head + iv + AESGCM(key).encrypt(iv, plaintext, head[4:]) + SUFFIX_6699


def frame_size(buf: bytes | bytearray) -> int | None:
    """Total size of the frame at the start of buf, None until the header is in."""
    if buf[:4] == PREFIX_6699:
        if len(buf) < HEADER_6699.size:
            return None
        length = HEADER_6699.unpack_from(buf)[4]
        total = HEADER_6699.size + length + 4
    else:
        if len(buf) < HEADER_55AA.size:
            return None
        length = HEADER_55AA.unpack_from(buf)[3]
        total = HEADER_55AA.size + length
    if length > MAX_PAYLOAD:
        raise TuyaProtocolError(f"frame claims {length} bytes")
    return total


def unpack(raw: bytes, key: bytes | None, hmac_frames: bool) -> Frame:
    """Read one whole frame. key is needed for 6699 and for HMAC-checked 55AA."""
    if raw[:4] == PREFIX_6699:
        _, _, seqno, cmd, length = HEADER_6699.unpack_from(raw)
        if raw[-4:] != SUFFIX_6699:
            raise TuyaProtocolError("6699 frame without its suffix")
        if key is None:
            raise TuyaProtocolError("a 6699 frame needs a key")
        head = raw[: HEADER_6699.size]
        iv = raw[HEADER_6699.size : HEADER_6699.size + 12]
        body = raw[HEADER_6699.size + 12 : -4]
        try:
            plain = AESGCM(key).decrypt(iv, body, head[4:])
        except Exception as err:
            raise TuyaKeyError("GCM tag does not match") from err
        return Frame(PREFIX_6699, seqno, cmd, plain)

    if raw[:4] != PREFIX_55AA:
        raise TuyaProtocolError("unknown frame prefix " + raw[:4].hex())
    _, seqno, cmd, length = HEADER_55AA.unpack_from(raw)
    footer = 36 if hmac_frames else 8
    if length < footer:
        raise TuyaProtocolError("frame shorter than its footer")
    end = HEADER_55AA.size + length - footer
    signed, check = raw[:end], raw[end:-4]
    if hmac_frames:
        if key is None or not hmac.compare_digest(check, hmac.new(key, signed, hashlib.sha256).digest()):
            raise TuyaKeyError("HMAC does not match")
    elif struct.unpack(">I", check)[0] != binascii.crc32(signed) & 0xFFFFFFFF:
        raise TuyaProtocolError("CRC does not match")
    return Frame(PREFIX_55AA, seqno, cmd, raw[HEADER_55AA.size : end])


class FrameReader:
    """Cuts a TCP byte stream into frames, finding the prefix again after junk."""

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, data: bytes) -> list[bytes]:
        self._buf += data
        frames: list[bytes] = []
        while True:
            starts = [i for i in (self._buf.find(PREFIX_55AA), self._buf.find(PREFIX_6699)) if i >= 0]
            if not starts:
                del self._buf[: max(0, len(self._buf) - 3)]
                return frames
            del self._buf[: min(starts)]
            size = frame_size(self._buf)
            if size is None or len(self._buf) < size:
                return frames
            frames.append(bytes(self._buf[:size]))
            del self._buf[:size]


# --- one device's session ----------------------------------------------------


class TuyaSession:
    """Encodes commands and decodes answers for one device and protocol version."""

    def __init__(self, device_id: str, local_key: str, version: str) -> None:
        if version not in SUPPORTED_VERSIONS:
            raise TuyaProtocolError(f"protocol version {version} is not supported")
        self.device_id = device_id
        self.real_key = local_key.encode("latin1")
        if len(self.real_key) != 16:
            raise TuyaKeyError("a local key has 16 characters")
        self.key = self.real_key
        self.version = version
        self.vnum = float(version)
        self.version_header = version.encode() + b"\x00" * 12
        self.seqno = 1
        self.device22 = False
        self.local_nonce = b""

    @property
    def negotiates(self) -> bool:
        return self.vnum >= 3.4

    # sending

    def encode(self, cmd: int, payload: bytes) -> bytes:
        seq = self.seqno
        self.seqno += 1
        if self.vnum >= 3.5:
            if cmd not in NO_VERSION_HEADER:
                payload = self.version_header + payload
            return pack_6699(seq, cmd, payload, self.key)
        if self.vnum >= 3.4:
            if cmd not in NO_VERSION_HEADER:
                payload = self.version_header + payload
            return pack_55aa(seq, cmd, ecb_encrypt(self.key, payload), hmac_key=self.key)
        if self.vnum >= 3.2:
            payload = ecb_encrypt(self.key, payload)
            if cmd not in NO_VERSION_HEADER:
                payload = self.version_header + payload
            return pack_55aa(seq, cmd, payload)
        if cmd == Cmd.CONTROL:
            b64 = base64.b64encode(ecb_encrypt(self.key, payload))
            digest = hashlib.md5(b"data=" + b64 + b"||lpv=3.1||" + self.key).hexdigest()[8:24]
            payload = b"3.1" + digest.encode() + b64
        return pack_55aa(seq, cmd, payload)

    def _json(self, data: dict[str, Any]) -> bytes:
        return json.dumps(data, separators=(",", ":")).encode()

    def query(self, dp_ids: list[str] | None = None) -> bytes:
        if self.vnum >= 3.4 and not self.device22:
            return self.encode(Cmd.DP_QUERY_NEW, b"{}")
        now = str(int(time.time()))
        if self.device22:
            dps = {dp: None for dp in (dp_ids or ["1"])}
            body = {"devId": self.device_id, "uid": self.device_id, "t": now, "dps": dps}
            return self.encode(Cmd.CONTROL_NEW, self._json(body))
        body = {"gwId": self.device_id, "devId": self.device_id, "uid": self.device_id, "t": now}
        return self.encode(Cmd.DP_QUERY, self._json(body))

    def control(self, dps: dict[str, Any]) -> bytes:
        if self.vnum >= 3.4:
            body = {"protocol": 5, "t": int(time.time()), "data": {"dps": dps}}
            return self.encode(Cmd.CONTROL_NEW, self._json(body))
        body = {"devId": self.device_id, "uid": self.device_id, "t": str(int(time.time())), "dps": dps}
        return self.encode(Cmd.CONTROL, self._json(body))

    def heartbeat(self) -> bytes:
        return self.encode(Cmd.HEART_BEAT, self._json({"gwId": self.device_id, "devId": self.device_id}))

    def update_dps(self, dp_ids: list[int]) -> bytes:
        return self.encode(Cmd.UPDATEDPS, self._json({"dpId": dp_ids}))

    # receiving

    def read(self, raw: bytes) -> Frame:
        return unpack(raw, self.key, hmac_frames=self.vnum >= 3.4)

    def decode(self, frame: Frame) -> dict[str, Any] | None:
        """The JSON in a frame from the device, or None when it carries none."""
        payload = frame.payload[4:]  # return code
        if not payload:
            return None
        if self.vnum >= 3.4 and frame.prefix == PREFIX_55AA:
            payload = ecb_decrypt(self.key, payload)
        if payload.startswith(b"3.1"):
            payload = ecb_decrypt(self.key, base64.b64decode(payload[19:]))
        elif self.vnum >= 3.2:
            if payload.startswith(self.version_header[:3]) or (self.device22 and len(payload) % 16):
                payload = payload[15:]
            if self.vnum < 3.4 and payload and not payload.startswith(b"{"):
                payload = ecb_decrypt(self.key, payload)
        payload = payload.rstrip(b"\x00")
        if not payload:
            return None
        if b"data unvalid" in payload and self.vnum >= 3.2:
            self.device22 = True
            return {"_device22": True}
        try:
            data = json.loads(payload.decode(errors="replace"))
        except ValueError as err:
            raise TuyaProtocolError(f"not JSON: {payload[:60]!r}") from err
        if not isinstance(data, dict):
            return None
        if "dps" not in data and isinstance(data.get("data"), dict) and "dps" in data["data"]:
            data["dps"] = data["data"]["dps"]
        return data

    # session key, 3.4 and 3.5

    def negotiation_start(self) -> bytes:
        self.key = self.real_key
        self.local_nonce = os.urandom(16)
        return self.encode(Cmd.SESS_KEY_NEG_START, self.local_nonce)

    def negotiation_finish(self, frame: Frame) -> bytes:
        """Check the device's answer and return the last message; the session key is then in use."""
        if frame.cmd != Cmd.SESS_KEY_NEG_RESP:
            raise TuyaProtocolError(f"expected the session key answer, got command {frame.cmd}")
        payload = frame.payload[4:]
        if self.vnum < 3.5:
            payload = ecb_decrypt(self.real_key, payload)
        if len(payload) < 48:
            raise TuyaProtocolError("session key answer too short")
        remote_nonce = payload[:16]
        expected = hmac.new(self.real_key, self.local_nonce, hashlib.sha256).digest()
        if not hmac.compare_digest(expected, payload[16:48]):
            raise TuyaKeyError("the device's session key answer does not match the local key")
        finish = self.encode(Cmd.SESS_KEY_NEG_FINISH, hmac.new(self.real_key, remote_nonce, hashlib.sha256).digest())
        mixed = bytes(a ^ b for a, b in zip(self.local_nonce, remote_nonce, strict=True))
        if self.vnum < 3.5:
            self.key = ecb_encrypt(self.real_key, mixed, pad=False)
        else:
            self.key = AESGCM(self.real_key).encrypt(self.local_nonce[:12], mixed, None)[:16]
        return finish


# --- a connection ------------------------------------------------------------


class TuyaConnection:
    """One TCP connection to one device. Status arrives through on_dps."""

    def __init__(
        self,
        device_id: str,
        local_key: str,
        version: str,
        on_dps: Callable[[dict[str, Any]], None],
        on_lost: Callable[[Exception | None], None],
        dp_ids: list[str] | None = None,
    ) -> None:
        self.session = TuyaSession(device_id, local_key, version)
        self._on_dps = on_dps
        self._on_lost = on_lost
        self._dp_ids = dp_ids or []
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._task: asyncio.Task | None = None
        self._frames = FrameReader()
        self._pending: list[bytes] = []
        self.last_seen = 0.0
        self._closing = False

    @property
    def connected(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()

    async def connect(self, host: str, port: int = TCP_PORT, timeout: float = 6.0) -> None:
        self._reader, self._writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
        try:
            if self.session.negotiates:
                self._writer.write(self.session.negotiation_start())
                await self._writer.drain()
                try:
                    answer = await asyncio.wait_for(self._next_frame(), timeout)
                except (ConnectionError, TimeoutError) as err:
                    # Devices say nothing about a wrong key: they hang up or stay silent.
                    raise TuyaKeyError("no answer to the handshake, most likely a wrong local key") from err
                self._writer.write(self.session.negotiation_finish(answer))
                await self._writer.drain()
        except BaseException:
            self._writer.close()
            raise
        self.last_seen = time.monotonic()
        self._task = asyncio.get_running_loop().create_task(self._read_loop(), name=f"tuya {self.session.device_id}")

    async def _next_frame(self) -> Frame:
        assert self._reader is not None
        while not self._pending:
            data = await self._reader.read(4096)
            if not data:
                raise ConnectionError("the device closed the connection")
            self._pending.extend(self._frames.feed(data))
        return self.session.read(self._pending.pop(0))

    async def _read_loop(self) -> None:
        error: Exception | None = None
        try:
            while True:
                frame = await self._next_frame()
                self.last_seen = time.monotonic()
                try:
                    data = self.session.decode(frame)
                except TuyaProtocolError as err:
                    _LOGGER.debug("%s: unreadable payload in command %s: %s", self.session.device_id, frame.cmd, err)
                    continue
                if not data:
                    continue
                if data.get("_device22"):
                    _LOGGER.debug("%s: asks for the device22 way of querying", self.session.device_id)
                    await self.send(self.session.query(self._dp_ids))
                    continue
                dps = data.get("dps")
                if isinstance(dps, dict) and dps:
                    self._on_dps({str(k): v for k, v in dps.items()})
        except asyncio.CancelledError:
            raise
        except Exception as err:
            error = err
        finally:
            if self._writer:
                self._writer.close()
            if not self._closing:
                self._on_lost(error)

    async def send(self, data: bytes) -> None:
        if not self.connected:
            raise ConnectionError("not connected")
        assert self._writer is not None
        self._writer.write(data)
        await self._writer.drain()

    async def query(self) -> None:
        await self.send(self.session.query(self._dp_ids))

    async def set_dps(self, dps: dict[str, Any]) -> None:
        await self.send(self.session.control(dps))

    async def heartbeat(self) -> None:
        await self.send(self.session.heartbeat())

    async def request_update(self, dp_ids: list[int]) -> None:
        await self.send(self.session.update_dps(dp_ids))

    async def close(self) -> None:
        self._closing = True
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
        if self._writer:
            self._writer.close()
            with contextlib.suppress(Exception):
                await self._writer.wait_closed()
        self._writer = None
