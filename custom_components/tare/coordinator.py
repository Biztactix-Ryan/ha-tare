"""Owns one scale: watches for its advertisements, syncs when it wakes, and holds the latest values."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections import deque
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from bleak import BleakClient
from bleak_retry_connector import establish_connection

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util

from . import bodycomp
from . import protocol as p
from .client import SCALE_UNREACHABLE, ScaleError, ScaleSession, UserNotStored, describe_gatt
from .const import (
    CONF_AVATAR,
    CONF_BIRTH_DATE,
    CONF_HEIGHT_CM,
    CONF_SEX,
    DOMAIN,
    MIN_SYNC_INTERVAL_SECONDS,
    SETTLE_SECONDS,
    SEX_MALE,
    SUBENTRY_PERSON,
)
from .name_bitmap import render_name
from .store import ReadingStore

_LOGGER = logging.getLogger(__name__)

EVENT_READING = f"{DOMAIN}_reading"
TRACE_FRAMES = 600


class DebugRecord:
    """What diagnostics hand to someone trying to support an unfamiliar model: the advertisement, the GATT
    table, the frames of the most recent sessions and how each session ended. Kept in memory only."""

    def __init__(self) -> None:
        self.advertisement: dict[str, Any] = {}
        self.gatt: dict[str, Any] = {}
        self.frames: deque[dict[str, Any]] = deque(maxlen=TRACE_FRAMES)
        self.sessions: deque[dict[str, Any]] = deque(maxlen=10)
        self._started = 0.0

    def start_session(self, now: float) -> None:
        self._started = now
        self.frames.append({"session": dt_util.utcnow().isoformat(timespec="seconds")})

    def frame(self, direction: str, char: str, data: bytes) -> None:
        # Outgoing bulk data is a person's profile, name picture included: record its size, not its content.
        # Incoming frames are kept whole; they are the part that differs between models.
        if direction == "tx" and data[:1] == b"\x00" and len(data) > 2:
            shown = f"{data[:2].hex()}..({len(data) - 2} bytes)"
        else:
            shown = data.hex()
        self.frames.append({"t": round(time.monotonic() - self._started, 3), "dir": direction, "char": char, "hex": shown})

    def end_session(self, outcome: str) -> None:
        self.sessions.append({"at": dt_util.utcnow().isoformat(timespec="seconds"), "outcome": outcome})


@dataclass(frozen=True)
class Person:
    """One person, from a config sub-entry. Their id on the scale is the sub-entry id."""

    subentry_id: str
    name: str
    male: bool
    birth_date: date
    height_cm: int
    avatar: int

    @classmethod
    def from_subentry(cls, subentry: ConfigSubentry) -> Person:
        data = subentry.data
        return cls(
            subentry_id=subentry.subentry_id,
            name=subentry.title,
            male=data[CONF_SEX] == SEX_MALE,
            birth_date=date.fromisoformat(data[CONF_BIRTH_DATE]),
            height_cm=int(data[CONF_HEIGHT_CM]),
            avatar=int(data.get(CONF_AVATAR, 0)),
        )

    @property
    def user_id(self) -> str:
        return self.subentry_id

    def age_on(self, day: date) -> int:
        years = day.year - self.birth_date.year
        return years - ((day.month, day.day) < (self.birth_date.month, self.birth_date.day))

    def fingerprint(self, today: date) -> str:
        """Changes whenever the scale's copy of this person would be out of date (including a birthday)."""
        text = f"{self.name}|{self.male}|{self.age_on(today)}|{self.height_cm}|{self.avatar}"
        return hashlib.sha256(text.encode()).hexdigest()[:16]


class ScaleManager:
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.address: str = entry.unique_id or entry.data["address"]
        self.store = ReadingStore(hass, entry.entry_id)
        self.signal = f"{DOMAIN}_{entry.entry_id}_updated"
        self.battery: int | None = None
        self.firmware: str | None = None
        self.last_sync: datetime | None = None
        #: Registry id of the scale's device, set at setup so the people's devices can hang off it.
        self.scale_device_id: str | None = None
        self._lock = asyncio.Lock()
        self._pending: asyncio.Task | None = None
        self._last_attempt = 0.0
        self._values: dict[str, dict[str, Any]] = {}
        #: Waist measurements in cm by person, set through each person's Waist number entity.
        self.waist_cm: dict[str, float] = {}
        self.debug = DebugRecord()
        #: People the scale refused at the last sync (it was full, most likely).
        self.not_stored: list[str] = []

    @property
    def people(self) -> list[Person]:
        return [
            Person.from_subentry(s) for s in self.entry.subentries.values() if s.subentry_type == SUBENTRY_PERSON
        ]

    async def async_setup(self) -> CALLBACK_TYPE:
        await self.store.async_load()
        self.battery = self.store.scale.get("battery")
        self.firmware = self.store.scale.get("firmware")
        if last_sync := self.store.scale.get("last_sync"):
            self.last_sync = dt_util.parse_datetime(last_sync)
        self._recompute()
        cancel = bluetooth.async_register_callback(
            self.hass,
            self._on_advertisement,
            bluetooth.BluetoothCallbackMatcher(address=self.address, connectable=True),
            bluetooth.BluetoothScanningMode.PASSIVE,
        )

        @callback
        def unload() -> None:
            cancel()
            if self._pending:
                self._pending.cancel()

        return unload

    @callback
    def _on_advertisement(self, _info: bluetooth.BluetoothServiceInfoBleak, _change: bluetooth.BluetoothChange) -> None:
        """The scale only advertises while awake, so an advertisement means someone just used it."""
        if self._pending and not self._pending.done():
            return
        if self.hass.loop.time() - self._last_attempt < MIN_SYNC_INTERVAL_SECONDS + SETTLE_SECONDS:
            return
        self._pending = self.entry.async_create_background_task(
            self.hass, self._sync_after_settling(), f"{DOMAIN} sync {self.address}"
        )

    async def _sync_after_settling(self) -> None:
        await asyncio.sleep(SETTLE_SECONDS)
        try:
            await self.async_sync()
        except SCALE_UNREACHABLE as err:
            # Normal when the scale has already gone back to sleep; the readings stay on it until next time.
            _LOGGER.debug("Sync with %s did not complete: %s", self.address, err)
        except Exception:  # noqa: BLE001 - a background task must not die silently
            _LOGGER.exception("Unexpected error syncing %s", self.address)

    async def async_sync(self, *, remove_unknown_users: bool = False) -> int:
        """Connect, bring the scale's clock and users up to date, and collect stored readings.
        Returns how many new readings arrived. Raises if the scale cannot be reached."""
        async with self._lock:
            self._last_attempt = self.hass.loop.time()
            device = bluetooth.async_ble_device_from_address(self.hass, self.address, connectable=True)
            info = bluetooth.async_last_service_info(self.hass, self.address, connectable=True)
            if device is None or info is None:
                raise ScaleError("the scale is not in range or is asleep; step on it to wake it")
            manufacturer = b"".join(info.manufacturer_data.values())
            self.debug.advertisement = {
                "name": info.name,
                "manufacturer_data": {f"{k:#06x}": v.hex() for k, v in info.manufacturer_data.items()},
                "service_data": {k: v.hex() for k, v in info.service_data.items()},
                "service_uuids": list(info.service_uuids),
                "needs_auth": p.needs_auth(manufacturer),
            }
            self.debug.start_session(time.monotonic())
            try:
                # Two attempts, not the default four: an asleep scale should fail in seconds, not minutes.
                client = await establish_connection(BleakClient, device, self.address, max_attempts=2)
            except Exception as err:
                self.debug.end_session(f"could not connect: {type(err).__name__}: {err}")
                raise
            try:
                # Before any of our protocol: this much is useful even from a model we cannot talk to.
                self.debug.gatt = await describe_gatt(client)
                new = await self._run_session(client, p.needs_auth(manufacturer), remove_unknown_users)
            except Exception as err:
                self.debug.end_session(f"failed: {type(err).__name__}: {err}")
                raise
            finally:
                await client.disconnect()
            self.debug.end_session(f"ok, {new} new reading(s)")
            self.last_sync = dt_util.utcnow()
            self.store.scale = {
                "battery": self.battery, "firmware": self.firmware, "last_sync": self.last_sync.isoformat()
            }
            await self.store.async_save()
            self._recompute()
            async_dispatcher_send(self.hass, self.signal)
            return new

    async def _run_session(self, client: BleakClient, authenticate: bool, remove_unknown_users: bool) -> int:
        session = ScaleSession(client, self.address, self.debug.frame)
        await session.start(authenticate=authenticate)
        self.battery = await session.read_battery() or self.battery
        self.firmware = await session.read_firmware() or self.firmware
        offset = dt_util.now().utcoffset()
        await session.sync_time(int(offset.total_seconds()) if offset else 0)

        on_scale = await session.list_users()
        people = self.people
        known = {p.pad_id(person.user_id) for person in people}

        # Readings first, from every user the scale holds, known to us or not, so nothing is stranded on it
        # and nothing is lost when an unknown user is removed below.
        new_total = 0
        for user_id in [*on_scale, p.UNASSIGNED_USER_ID]:
            readings = await session.fetch_history(user_id)
            new = self.store.add(readings)
            # Order matters: the scale deletes its copy when we acknowledge.
            await self.store.async_save()
            await session.ack_history()
            new_total += len(new)
            for reading in new:
                self.hass.bus.async_fire(EVENT_READING, {"address": self.address, **reading.as_dict()})

        # Then make room, before sending anyone: the scale holds only a handful of users, and refuses a new
        # one when it is full.
        if remove_unknown_users:
            for user_id in on_scale:
                if user_id not in known:
                    await session.delete_user(p.id_text(user_id))

        today = dt_util.now().date()
        self.not_stored = []
        for person in people:
            if not 6 <= person.age_on(today) <= 99:
                _LOGGER.warning("Not sending %s to the scale: date of birth %s is not usable", person.name,
                                person.birth_date)
                continue
            fingerprint = person.fingerprint(today)
            if p.pad_id(person.user_id) in on_scale and self.store.pushed.get(person.user_id) == fingerprint:
                continue
            latest = self.store.latest(person.user_id)
            profile = p.Profile(
                user_id=person.user_id, member_id=person.user_id, male=person.male, age=person.age_on(today),
                height_cm=person.height_cm, weight_kg=latest.weight_kg if latest else 0.0, avatar=person.avatar,
            )
            bitmap = await self.hass.async_add_executor_job(render_name, person.name)
            try:
                await session.store_user(profile, bitmap)
            except UserNotStored as err:
                # One person the scale will not take must not cost everyone else their sync.
                _LOGGER.warning("The scale did not accept %s: %s", person.name, err)
                self.not_stored.append(person.name)
                continue
            self.store.pushed[person.user_id] = fingerprint
        return new_total

    async def async_assign_readings(self, keys: list[str], subentry_id: str) -> int:
        """Hand readings nobody owns (guest weigh-ins, profiles from elsewhere) to a person."""
        moved = self.store.assign(keys, subentry_id)
        if moved:
            await self.store.async_save()
            self._recompute()
            async_dispatcher_send(self.hass, self.signal)
        return moved

    # --- values for the entities ---

    @callback
    def set_waist(self, subentry_id: str, waist_cm: float | None) -> None:
        if waist_cm is None:
            self.waist_cm.pop(subentry_id, None)
        else:
            self.waist_cm[subentry_id] = waist_cm
        self._recompute()
        async_dispatcher_send(self.hass, self.signal)

    def _recompute(self) -> None:
        self._values = {person.subentry_id: self._person_values(person) for person in self.people}

    def _person_values(self, person: Person) -> dict[str, Any]:
        values: dict[str, Any] = {"readings": len(self.store.for_user(person.user_id))}
        if (waist := self.waist_cm.get(person.subentry_id)) is not None:
            values["waist_cm"] = waist
        latest = self.store.latest(person.user_id)
        if latest is None:
            return values
        values["weight_kg"] = latest.weight_kg
        values["heart_rate"] = latest.heart_rate
        values["measured_at"] = dt_util.utc_from_timestamp(latest.time)
        # A weight-only reading (shoes on, grips not held) must not blank the body-composition sensors:
        # those keep showing the most recent reading that did include impedance.
        full = latest if latest.has_impedance else self.store.latest_with_impedance(person.user_id)
        if full is None:
            return values
        values["composition_measured_at"] = dt_util.utc_from_timestamp(full.time)
        values.update(full.impedance_ohm)
        ohm = full.impedance_ohm
        segments = ("right_arm", "left_arm", "trunk", "right_leg", "left_leg")
        result = bodycomp.compute(
            sex="m" if person.male else "f",
            age=person.age_on(dt_util.utc_from_timestamp(full.time).date()),
            height_cm=person.height_cm,
            weight_kg=full.weight_kg,
            z20=[ohm[f"{s}_20khz"] for s in segments],
            z100=[ohm[f"{s}_100khz"] for s in segments],
            waist_cm=self.waist_cm.get(person.subentry_id),
        )
        if result.ok:
            values.update(result.values)
        else:
            _LOGGER.debug("Body composition not computed for %s: %s", person.name, result.status)
        return values

    def person_values(self, subentry_id: str) -> dict[str, Any]:
        return self._values.get(subentry_id, {})
