"""Diagnostics: what to attach to an issue, above all when asking for support for a model Tare does not know.

Download from the integration's page in Home Assistant. The scale's address and serial, people's names and
dates of birth are removed. **Readings are not removed**: the frames the scale sent, weights and impedances
included, are the point of the file.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from . import ScaleConfigEntry
from .const import CONF_MODEL, DOMAIN

REDACTED = "**REDACTED**"


def _scrub(value: Any, needles: list[tuple[str, str]]) -> Any:
    """Replace every spelling of the address (text or hex, either byte order) wherever it appears."""
    if isinstance(value, str):
        lowered = value
        for needle, replacement in needles:
            index = lowered.lower().find(needle)
            while index != -1:
                lowered = lowered[:index] + replacement + lowered[index + len(needle) :]
                index = lowered.lower().find(needle, index + len(replacement))
        return lowered
    if isinstance(value, dict):
        return {_scrub(k, needles): _scrub(v, needles) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub(v, needles) for v in value]
    return value


def _address_needles(address: str) -> list[tuple[str, str]]:
    compact = address.replace(":", "").lower()  # cf123456789a
    octets = [compact[i : i + 2] for i in range(0, 12, 2)]
    reverse = "".join(reversed(octets))
    as_ascii_hex = compact.upper().encode().hex()  # the serial is the address as ASCII text
    needles = [
        (address.lower(), REDACTED),
        (as_ascii_hex, "<address as text>"),
        (compact, "<address>"),
        (reverse, "<address reversed>"),
        (compact[2:], "<address tail>"),  # the advertisement carries the last five bytes
        (address[-5:].lower(), "xx:xx"),
    ]
    return needles


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ScaleConfigEntry) -> dict[str, Any]:
    manager = entry.runtime_data
    integration = await async_get_integration(hass, DOMAIN)
    today = manager.last_sync.date() if manager.last_sync else None
    people = []
    for index, person in enumerate(manager.people, start=1):
        readings = manager.store.for_user(person.user_id)
        people.append({
            "person": index,
            "sex": "male" if person.male else "female",
            "height_cm": person.height_cm,
            "age": person.age_on(today) if today else None,
            "readings": len(readings),
            "latest_reading": readings[-1].as_dict() if readings else None,
        })
    data = {
        "tare_version": str(integration.version),
        "model": entry.data.get(CONF_MODEL),
        "tested_model": entry.data.get(CONF_MODEL) in (None, "CF577"),
        "scale": {"battery": manager.battery, "firmware": manager.firmware,
                  "last_sync": manager.last_sync.isoformat() if manager.last_sync else None},
        "advertisement": manager.debug.advertisement,
        "gatt": manager.debug.gatt,
        "sessions": list(manager.debug.sessions),
        "frames": list(manager.debug.frames),
        "people": people,
        "unassigned_readings": manager.store.count_unassigned(p.user_id for p in manager.people),
    }
    # People's ids on the scale are opaque sub-entry ids, but tidy them anyway so files compare cleanly.
    needles = _address_needles(manager.address)
    for index, person in enumerate(manager.people, start=1):
        needles.append((person.user_id.lower(), f"<person {index}>"))
        needles.append((person.user_id.encode().hex(), f"<person {index} id>"))
    return _scrub(data, needles)
