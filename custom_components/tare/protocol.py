"""The CF577's Bluetooth protocol (Lefu "Torre"), with no Home Assistant or Bluetooth imports.

Everything here is confirmed against a real CF577 (firmware 127.305.303.520) unless a comment says otherwise.
It was worked out by observing the scale; this is an independent implementation, not vendor code.
"""

from __future__ import annotations

import base64
import hashlib
import struct
from dataclasses import asdict, dataclass

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes


def _uuid(short: str) -> str:
    return f"0000{short}-0000-1000-8000-00805f9b34fb"


CHAR_CONTROL = _uuid("fff1")  # settings and one-shot commands, and their replies
CHAR_DATA = _uuid("fff2")  # multi-step commands, bulk data, auth
CHAR_STREAM = _uuid("fff3")  # live measurement stream (indicate)
CHAR_BATTERY = _uuid("2a19")
CHAR_FIRMWARE = _uuid("2a26")
CHAR_HARDWARE = _uuid("2a27")

LOCAL_NAME = "CF577"
ID_LENGTH = 64
#: History for readings the scale could not attribute to a stored user.
UNASSIGNED_USER_ID = b"0" * ID_LENGTH
NAME_BITMAP_BYTES = 800
NAME_CANVAS = (104, 32)
USER_RECORD_BYTES = 983

_AUTH_IV = b"2222222222222222"
_AUTH_OK = bytes.fromhex("c301000100")


def needs_auth(manufacturer_data: bytes) -> bool:
    """Bit 5 of the last manufacturer-data byte. (The "manufacturer id" itself is not stable on this scale:
    one of its bytes is the battery level.)"""
    return bool(manufacturer_data) and bool(manufacturer_data[-1] & 0x20)


def pad_id(text: str | bytes) -> bytes:
    raw = text.encode("ascii") if isinstance(text, str) else text
    if len(raw) > ID_LENGTH:
        raise ValueError("ids are at most 64 ASCII characters")
    return raw.ljust(ID_LENGTH, b"\0")


def id_text(raw: bytes) -> str:
    return raw.rstrip(b"\0").decode("ascii", "replace")


# --- connect-time authentication -------------------------------------------------------------------------


def _auth_key(address: str) -> bytes:
    return hashlib.md5(address.replace(":", "").upper().encode(), usedforsecurity=False).digest()


def _aes(key: bytes, data: bytes, *, decrypt: bool) -> bytes:
    cipher = Cipher(algorithms.AES(key), modes.CBC(_AUTH_IV))
    if decrypt:
        op = cipher.decryptor()
        plain = op.update(data) + op.finalize()
        unpad = padding.PKCS7(128).unpadder()
        return unpad.update(plain) + unpad.finalize()
    pad = padding.PKCS7(128).padder()
    op = cipher.encryptor()
    return op.update(pad.update(data) + pad.finalize()) + op.finalize()


def _auth_packets(key: bytes, text: str, kind: int) -> list[bytes]:
    payload = base64.b64encode(_aes(key, text.encode(), decrypt=False))  # the Base64 *text* goes on the wire
    count = (len(payload) + 14) // 15
    packets = []
    for index in range(count):
        packet = bytes([kind, count, index, len(payload)]) + payload[index * 15 : (index + 1) * 15]
        check = 0
        for byte in packet:
            check ^= byte
        packets.append(packet + bytes([check]))
    return packets


class AuthExchange:
    """The challenge/response the scale demands before it will answer anything. The key is derived from the
    scale's own address, so there is no secret to configure."""

    def __init__(self, address: str, nonce: str) -> None:
        self._key = _auth_key(address)
        self._nonce = nonce[:15]
        self._response = b""
        self.succeeded: bool | None = None

    def challenge(self) -> list[bytes]:
        return _auth_packets(self._key, self._nonce, 0xC0)

    def feed(self, frame: bytes) -> list[bytes]:
        """Give it a frame from CHAR_DATA; returns packets to write back (often none)."""
        if len(frame) < 5:
            return []
        if frame[0] == 0xC3:
            self.succeeded = _AUTH_OK in frame
        elif frame[0] == 0xC1:
            if frame[2] == 0:
                self._response = b""
            self._response += frame[4:-1]
            if frame[2] == frame[1] - 1:
                device_uuid = _aes(self._key, base64.b64decode(self._response), decrypt=True).decode()
                return _auth_packets(self._key, f"{self._nonce}_{device_uuid}", 0xC2)
        return []


# --- commands --------------------------------------------------------------------------------------------

CMD_GET_MTU = bytes.fromhex("0200")
CMD_KEEPALIVE = bytes.fromhex("1000")
CMD_LIST_USERS = bytes.fromhex("05020500")
CMD_STORE_USER_DONE = bytes.fromhex("050102")
CMD_SELECT_USER = bytes.fromhex("0503068000")
CMD_SELECT_USER_DONE = bytes.fromhex("050107")
CMD_DELETE_USER = bytes.fromhex("0503038000")
CMD_DELETE_USER_DONE = bytes.fromhex("050104")
CMD_HISTORY = bytes.fromhex("0203074000")
CMD_HISTORY_ID_SENT = bytes.fromhex("020108")
CMD_HISTORY_SEND = bytes.fromhex("020109")
#: Acknowledges a history transfer. **The scale deletes the records on this**, so persist them first.
CMD_HISTORY_ACK = bytes.fromhex("02020A00")


def cmd_store_user(length: int) -> bytes:
    return bytes.fromhex("050301") + struct.pack("<H", length)


def cmd_sync_time(unix_seconds: int, utc_offset_seconds: int) -> bytes:
    hours, remainder = divmod(abs(utc_offset_seconds), 3600)
    zone = hours | (0x80 if utc_offset_seconds < 0 else 0)
    return bytes.fromhex("0406") + struct.pack("<IBB", unix_seconds + remainder, zone, 0)


def chunks(payload: bytes, chunk_size: int) -> list[bytes]:
    """Bulk data on CHAR_DATA: `00 <seq> <data>`."""
    size = chunk_size - 2
    return [bytes([0, seq]) + payload[o : o + size] for seq, o in enumerate(range(0, len(payload), size))]


# --- users -----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Profile:
    user_id: str
    member_id: str
    male: bool
    age: int
    height_cm: int
    weight_kg: float = 0.0
    avatar: int = 0


def user_record(profile: Profile, name_bitmap: bytes = b"") -> bytes:
    """The record the scale stores per user. The name is a 1-bit picture (see name_bitmap.py), not text."""
    if len(name_bitmap) > NAME_BITMAP_BYTES:
        raise ValueError("name bitmap too large")
    weight = int((profile.weight_kg + 0.005) * 100)
    record = pad_id(profile.user_id) + pad_id(profile.member_id)
    record += struct.pack("<BBHBHBHH", profile.age, 1 if profile.male else 0, profile.height_cm, 0, weight,
                          profile.avatar, 0, 0)  # athlete flag, weight, avatar, target, ideal
    record += bytes(1 + 14 + 28)  # history count, seven weights, seven timestamps
    record += name_bitmap.ljust(NAME_BITMAP_BYTES, b"\0")
    assert len(record) == USER_RECORD_BYTES
    return record


def parse_user_list(buffer: bytes) -> list[bytes]:
    """`05020500` answers with a count byte and then that many 64-byte user ids."""
    if not buffer:
        return []
    return [buffer[1 + i * ID_LENGTH : 1 + (i + 1) * ID_LENGTH] for i in range(buffer[0])]


# --- readings --------------------------------------------------------------------------------------------

#: Order of the ten impedances in history records and across the three live `02` frames.
IMPEDANCE_KEYS = (
    "right_arm_20khz", "right_arm_100khz", "left_arm_20khz", "left_arm_100khz", "trunk_20khz", "trunk_100khz",
    "right_leg_20khz", "right_leg_100khz", "left_leg_20khz", "left_leg_100khz",
)
HISTORY_RECORD_BYTES = 48


def decode_impedance(word: int) -> int:
    """The scale's impedance obfuscation (no key). Returns tenths of an ohm."""
    n = [(word >> (4 * i)) & 0xF for i in range(8)]
    a = (n[3] << 4) | n[1]
    b = n[5]
    c = (n[6] << 12) | (n[4] << 8) | (n[2] << 4) | n[0]
    return ((c - a * b) ^ a) & 0xFFFF


@dataclass(frozen=True)
class Reading:
    """One weigh-in. Weight and the ten impedances are the measurement; everything else is recomputable."""

    time: int  # unix seconds, from the scale's clock
    user_id: str  # "" for readings the scale could not attribute
    member_id: str
    weight_kg: float
    heart_rate: int | None
    impedance_ohm: dict[str, float]
    raw: str  # the 48-byte record as hex, kept so nothing is lost to a decoding mistake

    def as_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Reading:
        return cls(**data)

    @property
    def has_impedance(self) -> bool:
        return all(v > 0 for v in self.impedance_ohm.values())


def parse_history(buffer: bytes, user_id: bytes) -> list[Reading]:
    """One history transfer: a 64-byte member id, then 48-byte records."""
    if len(buffer) < ID_LENGTH:
        return []
    member = id_text(buffer[:ID_LENGTH])
    user = "" if user_id == UNASSIGNED_USER_ID else id_text(user_id)
    body = buffer[ID_LENGTH:]
    readings = []
    for offset in range(0, len(body) - HISTORY_RECORD_BYTES + 1, HISTORY_RECORD_BYTES):
        record = body[offset : offset + HISTORY_RECORD_BYTES]
        time, weight, heart, _kind = struct.unpack_from("<IHBB", record)
        words = struct.unpack_from("<10I", record, 8)
        readings.append(Reading(
            time=time, user_id=user, member_id=member, weight_kg=weight / 100,
            heart_rate=None if heart in (0, 0xFF) else heart,
            impedance_ohm={k: decode_impedance(w) / 10 for k, w in zip(IMPEDANCE_KEYS, words, strict=True)},
            raw=record.hex(),
        ))
    return readings
