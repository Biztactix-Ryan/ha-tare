"""Shared device descriptions: one device for the scale, one per person hanging off it."""

from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo

from .const import CONF_MODEL, DOMAIN
from .protocol import LOCAL_NAME
from .coordinator import Person, ScaleManager


def scale_device(manager: ScaleManager) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, manager.address)},
        connections={(CONNECTION_BLUETOOTH, manager.address)},
        name=manager.entry.title,
        manufacturer="Lefu",
        model=manager.entry.data.get(CONF_MODEL, LOCAL_NAME),
        sw_version=manager.firmware,
    )


def person_device(manager: ScaleManager, person: Person) -> DeviceInfo:
    info = DeviceInfo(
        identifiers={(DOMAIN, f"{manager.address}_{person.subentry_id}")},
        name=person.name,
        manufacturer="Tare",
        model="Person",
    )
    # Newer Home Assistant links a child by the parent's registry id and deprecates `via_device`.
    if "via_device_id" in DeviceInfo.__annotations__ and manager.scale_device_id:
        info["via_device_id"] = manager.scale_device_id
    else:
        info["via_device"] = (DOMAIN, manager.address)
    return info
