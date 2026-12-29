"""The integration's own record of every reading. Home Assistant's recorder purges state history and keeps
only hourly statistics, so this file is the lossless copy: weight and the ten impedances per weigh-in, from
which everything else can be recomputed."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN, STORE_VERSION
from .protocol import Reading


def reading_key(reading: Reading) -> str:
    return f"{reading.time}|{reading.user_id}"


class ReadingStore:
    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict] = Store(hass, STORE_VERSION, f"{DOMAIN}.{entry_id}")
        self._readings: list[Reading] = []
        #: What was last pushed to the scale per person (a fingerprint of the profile), so an unchanged
        #: profile is not rewritten on every sync.
        self.pushed: dict[str, str] = {}
        #: Battery, firmware and time of the last sync, so they survive a restart.
        self.scale: dict[str, str | int | None] = {}

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self._readings = [Reading.from_dict(r) for r in data.get("readings", [])]
        self.pushed = dict(data.get("pushed", {}))
        self.scale = dict(data.get("scale", {}))

    async def async_save(self) -> None:
        """Write now, not delayed: the caller acknowledges (and so deletes) on the scale right after."""
        await self._store.async_save(
            {"readings": [r.as_dict() for r in self._readings], "pushed": self.pushed, "scale": self.scale}
        )

    async def async_remove(self) -> None:
        await self._store.async_remove()

    def add(self, readings: list[Reading]) -> list[Reading]:
        """Add readings not already held; returns the new ones, oldest first."""
        known = {(r.user_id, r.time) for r in self._readings}
        new = sorted((r for r in readings if (r.user_id, r.time) not in known), key=lambda r: r.time)
        self._readings += new
        self._readings.sort(key=lambda r: r.time)
        return new

    def latest(self, user_id: str) -> Reading | None:
        return next((r for r in reversed(self._readings) if r.user_id == user_id), None)

    def latest_with_impedance(self, user_id: str) -> Reading | None:
        return next((r for r in reversed(self._readings) if r.user_id == user_id and r.has_impedance), None)

    def all(self) -> list[Reading]:
        return list(self._readings)

    def for_user(self, user_id: str) -> list[Reading]:
        return [r for r in self._readings if r.user_id == user_id]

    def unassigned(self, known_user_ids: Iterable[str] = ()) -> list[Reading]:
        """Readings that belong to nobody set up here: guests, and profiles the scale held from elsewhere."""
        known = set(known_user_ids)
        return [r for r in self._readings if r.user_id not in known]

    def assign(self, keys: Iterable[str], user_id: str) -> int:
        """Move the readings with these keys (see reading_key) to a person, or to nobody with an empty id.
        Returns how many moved."""
        wanted = set(keys)
        taken = {r.time for r in self._readings if r.user_id == user_id}
        moved = 0
        for index, reading in enumerate(self._readings):
            # Skip one the person already has at that exact second: (user, time) is what identifies a reading.
            if reading_key(reading) in wanted and reading.user_id != user_id and reading.time not in taken:
                self._readings[index] = replace(reading, user_id=user_id)
                taken.add(reading.time)
                moved += 1
        return moved

    def count_unassigned(self, known_user_ids: Iterable[str] = ()) -> int:
        return len(self.unassigned(known_user_ids))
