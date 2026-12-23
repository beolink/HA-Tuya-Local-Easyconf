"""A stand-in Tuya device on TCP, speaking protocol 3.1, 3.3, 3.4 or 3.5.

Written from the device's side, and checked against tinytuya as the client
(tests/test_fakedevice.py), so the integration's own client is tested against
something that a reference implementation agrees with.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from custom_components.tuya_local_easyconf.protocol import (
    PREFIX_6699,
    Cmd,
    FrameReader,
    TuyaProtocolError,
    ecb_decrypt,
    ecb_encrypt,
    pack_55aa,
    pack_6699,
    unpack,
)

RET = b"\x00\x00\x00\x00"


class FakeDevice:
    def __init__(self, device_id: str, local_key: str, version: str, dps: dict[str, Any]) -> None:
        self.id = device_id
        self.real_key = local_key.encode()
        self.key = self.real_key
        self.version = version
        self.v = float(version)
        self.header = version.encode() + b"\x00" * 12
        self.dps = dict(dps)
        self.received: list[tuple[int, Any]] = []
        self.server: asyncio.Server | None = None
        self.port = 0
        self.writers: list[asyncio.StreamWriter] = []
        self.seq = 100

    async def start(self, port: int = 0) -> None:
        self.server = await asyncio.start_server(self._client, "127.0.0.1", port)
        self.port = self.server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        for w in self.writers:
            w.close()
        if self.server:
            self.server.close()
            await self.server.wait_closed()

    # framing, device side

    def _frame(self, cmd: int, body: bytes, header: bool) -> bytes:
        self.seq += 1
        if self.v >= 3.5:
            return pack_6699(self.seq, cmd, RET + (self.header if header else b"") + body, self.key)
        if self.v >= 3.4:
            if not body and not header:  # an acknowledgement: the return code alone
                return pack_55aa(self.seq, cmd, RET, self.key)
            return pack_55aa(
                self.seq, cmd, RET + ecb_encrypt(self.key, (self.header if header else b"") + body), self.key
            )
        if self.v >= 3.2:
            enc = ecb_encrypt(self.key, body) if body else b""
            return pack_55aa(self.seq, cmd, RET + (self.header if header and body else b"") + enc)
        if header and body:  # 3.1 pushes are encrypted and signed
            b64 = base64.b64encode(ecb_encrypt(self.key, body))
            digest = hashlib.md5(b"data=" + b64 + b"||lpv=3.1||" + self.key).hexdigest()[8:24]
            return pack_55aa(self.seq, cmd, RET + b"3.1" + digest.encode() + b64)
        return pack_55aa(self.seq, cmd, RET + body)

    def _read(self, raw: bytes) -> tuple[int, bytes]:
        frame = unpack(raw, self.key, hmac_frames=self.v >= 3.4)
        payload = frame.payload
        if frame.prefix == PREFIX_6699:
            pass
        elif self.v >= 3.4:
            payload = ecb_decrypt(self.key, payload)
        elif self.v >= 3.2:
            if payload.startswith(self.header[:3]):
                payload = payload[15:]
            if payload:
                payload = ecb_decrypt(self.key, payload)
        elif payload.startswith(b"3.1"):
            payload = ecb_decrypt(self.key, base64.b64decode(payload[19:]))
        if payload.startswith(self.header[:3]):
            payload = payload[15:]
        return frame.cmd, payload

    def _status_body(self, dps: dict[str, Any]) -> bytes:
        if self.v >= 3.4:
            return json.dumps({"protocol": 4, "t": 1, "data": {"dps": dps}}, separators=(",", ":")).encode()
        return json.dumps({"devId": self.id, "dps": dps, "t": 1}, separators=(",", ":")).encode()

    async def push(self, dps: dict[str, Any]) -> None:
        """The device changing by itself, as when a button on it is pressed."""
        self.dps.update(dps)
        for w in self.writers:
            w.write(self._frame(Cmd.STATUS, self._status_body(dps), header=True))
            await w.drain()

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.writers.append(writer)
        self.key = self.real_key
        frames = FrameReader()
        local_nonce = b""
        remote_nonce = os.urandom(16)
        try:
            while data := await reader.read(4096):
                for raw in frames.feed(data):
                    cmd, payload = self._read(raw)
                    self.received.append((cmd, payload))
                    if cmd == Cmd.SESS_KEY_NEG_START:
                        local_nonce = payload[:16]
                        mac = hmac.new(self.real_key, local_nonce, hashlib.sha256).digest()
                        writer.write(self._frame(Cmd.SESS_KEY_NEG_RESP, remote_nonce + mac, header=False))
                    elif cmd == Cmd.SESS_KEY_NEG_FINISH:
                        if payload[:32] != hmac.new(self.real_key, remote_nonce, hashlib.sha256).digest():
                            writer.close()
                            return
                        mixed = bytes(a ^ b for a, b in zip(local_nonce, remote_nonce, strict=True))
                        if self.v < 3.5:
                            self.key = ecb_encrypt(self.real_key, mixed, pad=False)
                        else:
                            self.key = AESGCM(self.real_key).encrypt(local_nonce[:12], mixed, None)[:16]
                    elif cmd in (Cmd.DP_QUERY, Cmd.DP_QUERY_NEW):
                        writer.write(self._frame(cmd, self._status_body(self.dps), header=False))
                    elif cmd in (Cmd.CONTROL, Cmd.CONTROL_NEW):
                        body = json.loads(payload)
                        dps = body.get("dps") or body.get("data", {}).get("dps") or {}
                        writer.write(self._frame(cmd, b"", header=False))
                        self.dps.update(dps)
                        writer.write(self._frame(Cmd.STATUS, self._status_body(dps), header=True))
                    elif cmd == Cmd.HEART_BEAT:
                        writer.write(self._frame(Cmd.HEART_BEAT, b"", header=False))
                    await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError, TuyaProtocolError):
            pass
        finally:
            if writer in self.writers:
                self.writers.remove(writer)
            writer.close()
