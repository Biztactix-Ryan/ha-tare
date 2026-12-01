"""The Bluetooth session against a scripted stand-in for the scale, including the diagnostic trace."""

import asyncio

from tare import protocol as p
from tare.client import ScaleSession, describe_gatt


class Char:
    def __init__(self, uuid, properties):
        self.uuid, self.properties = uuid, properties


class Service:
    def __init__(self, uuid, characteristics):
        self.uuid, self.characteristics = uuid, characteristics


class FakeScale:
    """Answers the few commands these tests send, the way the real scale was seen to."""

    mtu_size = 247

    def __init__(self):
        self.handlers = {}
        self.services = [
            Service("0000180a-0000-1000-8000-00805f9b34fb", [
                Char(p._uuid("2a24"), ["read"]), Char(p._uuid("2a25"), ["read"]), Char(p._uuid("2a26"), ["read"])]),
            Service("0000fff0-0000-1000-8000-00805f9b34fb", [
                Char(p.CHAR_CONTROL, ["read", "write", "notify"]), Char(p.CHAR_STREAM, ["indicate"])]),
        ]

    async def start_notify(self, char, handler):
        self.handlers[char] = handler

    async def read_gatt_char(self, char):
        uuid = getattr(char, "uuid", char)
        return {p._uuid("2a24"): b"CF577", p._uuid("2a26"): b"127.305.303.520\0", p._uuid("2a25"): b"SERIAL"}.get(
            uuid, b"V1.1")

    async def write_gatt_char(self, char, data, response=True):
        replies = {
            p.CMD_GET_MTU: [bytes.fromhex("0202f400")],
            p.CMD_LIST_USERS: [bytes([0, 0, 1]) + p.pad_id("someone"), bytes.fromhex("05020501")],
        }
        for reply in replies.get(bytes(data), []):
            asyncio.get_running_loop().call_soon(self.handlers[char], None, bytearray(reply))


async def test_session_traces_every_frame():
    frames = []
    session = ScaleSession(FakeScale(), "CF:12:34:56:78:9A", lambda *frame: frames.append(frame))
    await session.start(authenticate=False)
    assert session._chunk == 244
    assert [p.id_text(u) for u in await session.list_users()] == ["someone"]
    assert [(d, c, f.hex()[:8]) for d, c, f in frames] == [
        ("tx", "fff1", "0200"), ("rx", "fff1", "0202f400"),
        ("tx", "fff2", "05020500"), ("rx", "fff2", "00000173"), ("rx", "fff2", "05020501"),
    ]


async def test_gatt_description_reads_device_information_but_not_the_serial():
    described = await describe_gatt(FakeScale())
    assert described["device_information"] == {"model": "CF577", "firmware": "127.305.303.520"}
    assert described["mtu"] == 247
    assert [s["uuid"][4:8] for s in described["services"]] == ["180a", "fff0"]
    assert described["services"][1]["characteristics"][1] == {"uuid": p.CHAR_STREAM, "properties": ["indicate"]}
