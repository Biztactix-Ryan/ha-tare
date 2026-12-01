"""One Bluetooth session with the scale: connect-time auth, then the handful of exchanges the integration
needs. Works with any connected bleak client, so it is testable outside Home Assistant."""

from __future__ import annotations

import asyncio
import logging
import struct
import time
import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from bleak.exc import BleakError

from . import protocol as p

if TYPE_CHECKING:
    from bleak import BleakClient

_LOGGER = logging.getLogger(__name__)
REPLY_TIMEOUT = 5.0


#: Called with ("tx" | "rx", short characteristic id, frame) for every frame, when diagnostics want a record.
Trace = Callable[[str, str, bytes], None]

_INFO_CHARACTERISTICS = {"2a24": "model", "2a26": "firmware", "2a27": "hardware", "2a28": "software", "2a29": "manufacturer"}


class ScaleError(Exception):
    """The scale refused something or stopped answering."""


#: Everything that just means "could not talk to the scale this time", as opposed to a bug.
SCALE_UNREACHABLE = (ScaleError, BleakError, TimeoutError, OSError)


async def describe_gatt(client: BleakClient) -> dict[str, Any]:
    """The device's services and characteristics, and its Device Information strings (not the serial).
    For diagnostics: this is what identifies an unfamiliar model, and it needs no knowledge of the protocol."""
    services = []
    info: dict[str, str] = {}
    for service in client.services:
        characteristics = []
        for char in service.characteristics:
            characteristics.append({"uuid": char.uuid, "properties": sorted(char.properties)})
            name = _INFO_CHARACTERISTICS.get(char.uuid[4:8])
            if name and "read" in char.properties:
                try:
                    info[name] = bytes(await client.read_gatt_char(char)).rstrip(b"\0").decode("ascii", "replace")
                except Exception as err:  # noqa: BLE001 - diagnostics must never break a sync
                    info[name] = f"<read failed: {type(err).__name__}>"
        services.append({"uuid": service.uuid, "characteristics": characteristics})
    return {"services": services, "device_information": info, "mtu": client.mtu_size}


class UserNotStored(ScaleError):
    """The scale answered, but refused the user record."""


class ScaleSession:
    def __init__(self, client: BleakClient, address: str, trace: Trace | None = None) -> None:
        self._client = client
        self._address = address
        self._trace = trace
        self._queues = {p.CHAR_CONTROL: asyncio.Queue(), p.CHAR_DATA: asyncio.Queue()}
        self._chunk = 20

    async def start(self, *, authenticate: bool) -> None:
        """Subscribe, authenticate if the advertisement asked for it, and learn the chunk size."""
        await self._client.start_notify(p.CHAR_CONTROL, self._handler(p.CHAR_CONTROL))
        await self._client.read_gatt_char(p.CHAR_CONTROL)  # the vendor app reads this once; so do we
        await self._client.start_notify(p.CHAR_DATA, self._handler(p.CHAR_DATA))
        if authenticate:
            await self._authenticate()
        reply = await self._ask(p.CHAR_CONTROL, p.CMD_GET_MTU)
        wanted = struct.unpack_from("<H", reply, 2)[0] if len(reply) >= 4 else 0
        self._chunk = max(20, min(wanted or 20, self._client.mtu_size - 3))

    def _handler(self, char: str):
        def handle(_sender, data: bytearray) -> None:
            _LOGGER.debug("%s <- %s", char[4:8], bytes(data).hex())
            if self._trace:
                self._trace("rx", char[4:8], bytes(data))
            self._queues[char].put_nowait(bytes(data))

        return handle

    async def _write(self, char: str, data: bytes) -> None:
        _LOGGER.debug("%s -> %s", char[4:8], data.hex())
        if self._trace:
            self._trace("tx", char[4:8], data)
        await self._client.write_gatt_char(char, data, response=True)

    async def _recv(self, char: str, timeout: float = REPLY_TIMEOUT) -> bytes:
        try:
            return await asyncio.wait_for(self._queues[char].get(), timeout)
        except TimeoutError as err:
            raise ScaleError(f"no reply on {char[4:8]}") from err

    async def _ask(self, char: str, command: bytes) -> bytes:
        """Write a command and return its reply, skipping keep-alive echoes and stale frames."""
        queue = self._queues[char]
        while not queue.empty():
            queue.get_nowait()
        await self._write(char, command)
        while True:
            reply = await self._recv(char)
            if reply[0] == command[0]:
                return reply

    async def _send_data(self, payload: bytes) -> None:
        for chunk in p.chunks(payload, self._chunk):
            await self._write(p.CHAR_DATA, chunk)

    async def _receive_data(self, until_command: int, until_sub: int) -> tuple[bytes, bytes]:
        """Collect `00 <seq>` chunks until the frame that closes the transfer; returns (data, closing frame)."""
        buffer, seen = b"", set()
        while True:
            frame = await self._recv(p.CHAR_DATA)
            if frame[0] == 0x00 and len(frame) >= 2:
                if frame[1] not in seen:
                    seen.add(frame[1])
                    buffer += frame[2:]
            elif frame[0] == until_command and len(frame) > 2 and frame[2] == until_sub:
                return buffer, frame

    async def _authenticate(self) -> None:
        exchange = p.AuthExchange(self._address, str(uuid.uuid4()))
        for packet in exchange.challenge():
            await self._write(p.CHAR_DATA, packet)
        while exchange.succeeded is None:
            for packet in exchange.feed(await self._recv(p.CHAR_DATA)):
                await self._write(p.CHAR_DATA, packet)
        if not exchange.succeeded:
            raise ScaleError("the scale rejected authentication")

    # --- what the integration uses ---

    async def read_battery(self) -> int | None:
        try:
            value = (await self._client.read_gatt_char(p.CHAR_BATTERY))[0]
        except Exception:  # noqa: BLE001 - optional nicety; never fail a sync over it
            return None
        return value if 1 <= value <= 100 else None

    async def read_firmware(self) -> str | None:
        try:
            return bytes(await self._client.read_gatt_char(p.CHAR_FIRMWARE)).rstrip(b"\0").decode("ascii")
        except Exception:  # noqa: BLE001
            return None

    async def sync_time(self, utc_offset_seconds: int | None = None) -> None:
        """Set the scale's clock. Stored readings are stamped by it, so do this on every sync."""
        if utc_offset_seconds is None:
            utc_offset_seconds = -time.altzone if time.localtime().tm_isdst > 0 else -time.timezone
        await self._ask(p.CHAR_CONTROL, p.cmd_sync_time(int(time.time()), utc_offset_seconds))

    async def list_users(self) -> list[bytes]:
        await self._write(p.CHAR_DATA, p.CMD_LIST_USERS)
        buffer, _ = await self._receive_data(0x05, 0x05)
        return p.parse_user_list(buffer)

    async def store_user(self, profile: p.Profile, name_bitmap: bytes) -> None:
        """Create or update a user. Sending an id the scale already has replaces that user."""
        record = p.user_record(profile, name_bitmap)
        await self._ask(p.CHAR_DATA, p.cmd_store_user(len(record)))
        await self._send_data(record)
        reply = await self._ask(p.CHAR_DATA, p.CMD_STORE_USER_DONE)
        if len(reply) < 4 or reply[3] != 0:
            # 1 is what a CF577 answers when it already holds five users and is sent a sixth.
            reasons = {1: "the scale has no room for another user", 2: "a user is being selected on the scale",
                       4: "the scale's user storage is full", 0xFF: "length mismatch"}
            code = reply[3] if len(reply) > 3 else None
            raise UserNotStored(f"store user failed: {reasons.get(code, code)}")

    async def delete_user(self, user_id: str) -> bool:
        """Remove a user and all their members. Returns the scale's verdict, which is not informative:
        the CF577 answers success for an id it has never seen."""
        await self._ask(p.CHAR_DATA, p.CMD_DELETE_USER)
        await self._send_data(p.pad_id(user_id) + b"\xff" * p.ID_LENGTH)
        reply = await self._ask(p.CHAR_DATA, p.CMD_DELETE_USER_DONE)
        return len(reply) > 3 and reply[3] == 0

    async def fetch_history(self, user_id: bytes) -> list[p.Reading]:
        """Download the readings stored for one user **without acknowledging**. Call `ack_history` only
        after they are safely stored: the scale deletes them on the acknowledgement."""
        await self._ask(p.CHAR_DATA, p.CMD_HISTORY)
        await self._send_data(user_id)
        reply = await self._ask(p.CHAR_DATA, p.CMD_HISTORY_ID_SENT)
        if len(reply) < 4 or reply[3] != 0:
            return []  # 02 = the scale does not know this user
        await self._write(p.CHAR_DATA, p.CMD_HISTORY_SEND)
        readings: list[p.Reading] = []
        while True:
            buffer, closing = await self._receive_data(0x02, 0x0A)
            readings += p.parse_history(buffer, user_id)
            more = len(closing) > 3 and closing[3] == 0 and bool(buffer)
            if not more:
                return readings

    async def ack_history(self) -> None:
        await self._write(p.CHAR_DATA, p.CMD_HISTORY_ACK)
