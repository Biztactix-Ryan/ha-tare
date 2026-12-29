"""Tare: local Bluetooth support for the Lefu CF577 body-composition scale, with nothing sent to the vendor.

An independent project, not affiliated with or endorsed by Lefu.

The scale stores a weigh-in when nothing is connected to it. This integration waits for the scale to wake,
connects (through any Home Assistant Bluetooth adapter or proxy), downloads what it stored and turns it into
sensors per person.
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from homeassistant.helpers import device_registry as dr

from .coordinator import ScaleManager
from .entity import scale_device
from .store import ReadingStore

PLATFORMS = [Platform.SENSOR, Platform.BUTTON, Platform.NUMBER]

type ScaleConfigEntry = ConfigEntry[ScaleManager]


async def async_setup_entry(hass: HomeAssistant, entry: ScaleConfigEntry) -> bool:
    manager = ScaleManager(hass, entry)
    entry.async_on_unload(await manager.async_setup())
    entry.runtime_data = manager
    # Register the scale's own device first, so the people's devices have a parent to point at.
    device = dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, **scale_device(manager))
    manager.scale_device_id = device.id
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Adding, editing or removing a person changes the sub-entries: reload so their devices follow.
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: ScaleConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_remove_entry(hass: HomeAssistant, entry: ScaleConfigEntry) -> None:
    """Removing the scale removes its stored readings too; nothing is left behind in .storage."""
    await ReadingStore(hass, entry.entry_id).async_remove()


async def async_unload_entry(hass: HomeAssistant, entry: ScaleConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
