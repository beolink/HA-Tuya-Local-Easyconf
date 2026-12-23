"""The protocol: the stand-in device against tinytuya, then the integration's client against it."""

from __future__ import annotations

import asyncio
import json

import pytest

from custom_components.tuya_local_easyconf.discovery import parse_broadcast, to_found
from custom_components.tuya_local_easyconf.protocol import (
    UDP_KEY,
    Cmd,
    TuyaConnection,
    TuyaKeyError,
    ecb_encrypt,
    pack_55aa,
    pack_6699,
)
from tests.fakedevice import FakeDevice

DEV_ID = "bf0123456789abcdefghij"
KEY = "0123456789abcdef"
VERSIONS = ["3.1", "3.3", "3.4", "3.5"]
DPS = {"1": True, "2": 250, "3": 249, "4": "home"}


@pytest.mark.parametrize("version", VERSIONS)
async def test_fake_device_agrees_with_tinytuya(version: str) -> None:
    tinytuya = pytest.importorskip("tinytuya")
    fake = FakeDevice(DEV_ID, KEY, version, DPS)
    await fake.start()
    try:

        def run() -> tuple[dict, dict]:
            dev = tinytuya.Device(DEV_ID, "127.0.0.1", KEY, version=float(version), port=fake.port, persist=True)
            dev.set_socketRetryLimit(1)
            status = dev.status()
            changed = dev.set_value(2, 215)
            dev.close()
            return status, changed

        status, changed = await asyncio.wait_for(asyncio.to_thread(run), 20)
    finally:
        await fake.stop()
    assert status.get("dps") == DPS, status
    assert changed.get("dps", {}).get("2") == 215, changed
    assert fake.dps["2"] == 215


@pytest.mark.parametrize("version", VERSIONS)
async def test_client_query_set_and_push(version: str) -> None:
    fake = FakeDevice(DEV_ID, KEY, version, DPS)
    await fake.start()
    seen: list[dict] = []
    got = asyncio.Event()
    lost: list = []

    def on_dps(dps: dict) -> None:
        seen.append(dps)
        got.set()

    conn = TuyaConnection(DEV_ID, KEY, version, on_dps, lost.append)
    try:
        await conn.connect("127.0.0.1", fake.port)
        await conn.query()
        await asyncio.wait_for(got.wait(), 5)
        assert seen[-1] == DPS

        got.clear()
        await conn.set_dps({"1": False, "2": 200})
        await asyncio.wait_for(got.wait(), 5)
        assert seen[-1] == {"1": False, "2": 200}
        assert fake.dps["1"] is False

        got.clear()
        await fake.push({"3": 231})
        await asyncio.wait_for(got.wait(), 5)
        assert seen[-1] == {"3": 231}

        await conn.heartbeat()
        await asyncio.sleep(0.2)
        assert any(cmd == Cmd.HEART_BEAT for cmd, _ in fake.received)
    finally:
        await conn.close()
        await fake.stop()
    assert lost == []


@pytest.mark.parametrize("version", ["3.4", "3.5"])
async def test_wrong_key_is_told_apart(version: str) -> None:
    fake = FakeDevice(DEV_ID, KEY, version, DPS)
    await fake.start()
    conn = TuyaConnection(DEV_ID, "fedcba9876543210", version, lambda d: None, lambda e: None)
    try:
        with pytest.raises(TuyaKeyError):
            await conn.connect("127.0.0.1", fake.port)
    finally:
        await conn.close()
        await fake.stop()


def _broadcast(version: str) -> bytes:
    info = {"ip": "10.0.0.5", "gwId": DEV_ID, "active": 2, "encrypt": True, "productKey": "abc", "version": version}
    body = json.dumps(info).encode()
    if version == "3.5":
        return pack_6699(0, Cmd.BROADCAST_LPV34, b"\x00\x00\x00\x00" + body, UDP_KEY)
    if version == "3.1":
        return pack_55aa(0, Cmd.UDP_NEW, b"\x00\x00\x00\x00" + body)
    return pack_55aa(0, Cmd.BROADCAST_LPV34, b"\x00\x00\x00\x00" + ecb_encrypt(UDP_KEY, body))


@pytest.mark.parametrize("version", ["3.1", "3.3", "3.4", "3.5"])
def test_broadcasts_are_read(version: str) -> None:
    info = parse_broadcast(_broadcast(version))
    assert info is not None
    found = to_found(info, "10.0.0.99")
    assert found and found.id == DEV_ID and found.ip == "10.0.0.5" and found.version == version


def test_own_request_is_not_a_device() -> None:
    body = json.dumps({"from": "app", "ip": "10.0.0.2"}).encode()
    info = parse_broadcast(pack_6699(0, Cmd.REQ_DEVINFO, body, UDP_KEY))
    assert info is not None and to_found(info, "10.0.0.2") is None
