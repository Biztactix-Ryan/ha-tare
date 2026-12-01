"""Buttons on the scale device."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ScaleConfigEntry
from .client import SCALE_UNREACHABLE
from .coordinator import ScaleManager
from .entity import scale_device


async def async_setup_entry(
    hass: HomeAssistant, entry: ScaleConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    manager = entry.runtime_data
    async_add_entities([SyncButton(manager, False), SyncButton(manager, True)])


class SyncButton(ButtonEntity):
    """Sync now (the scale must be awake), optionally also deleting users the scale has that we do not."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, manager: ScaleManager, remove_unknown: bool) -> None:
        self._manager = manager
        self._remove_unknown = remove_unknown
        key = "remove_unknown_users" if remove_unknown else "sync"
        self._attr_translation_key = key
        self._attr_unique_id = f"{manager.address}_{key}"
        self._attr_device_info = scale_device(manager)
        self._attr_entity_registry_enabled_default = not remove_unknown

    async def async_press(self) -> None:
        try:
            await self._manager.async_sync(remove_unknown_users=self._remove_unknown)
        except SCALE_UNREACHABLE as err:
            raise HomeAssistantError(
                "Could not reach the scale. It only listens while awake: step on it briefly, then try again."
            ) from err
        if refused := self._manager.not_stored:
            raise HomeAssistantError(
                f"Synced, but the scale has no room for {', '.join(refused)}. It holds only a few users: enable "
                "and press 'Remove unknown users from scale' to clear the ones Tare did not create."
            )
