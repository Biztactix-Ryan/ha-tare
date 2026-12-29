"""A waist measurement per person: optional, and the one input the scale cannot take itself."""

from __future__ import annotations

from homeassistant.components.number import NumberDeviceClass, NumberMode, RestoreNumber
from homeassistant.const import EntityCategory, UnitOfLength
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ScaleConfigEntry
from .bodycomp import WAIST_CM
from .const import SUBENTRY_PERSON
from .coordinator import Person, ScaleManager
from .entity import person_device


async def async_setup_entry(
    hass: HomeAssistant, entry: ScaleConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    manager = entry.runtime_data
    for subentry in entry.subentries.values():
        if subentry.subentry_type != SUBENTRY_PERSON:
            continue
        async_add_entities(
            [WaistNumber(manager, Person.from_subentry(subentry))], config_subentry_id=subentry.subentry_id
        )


class WaistNumber(RestoreNumber):
    """Waist circumference, midway between the lowest rib and the top of the hip bone. Unknown until set."""

    _attr_has_entity_name = True
    _attr_translation_key = "waist"
    _attr_device_class = NumberDeviceClass.DISTANCE
    _attr_native_unit_of_measurement = UnitOfLength.CENTIMETERS
    _attr_native_min_value = WAIST_CM[0]
    _attr_native_max_value = WAIST_CM[1]
    _attr_native_step = 0.5
    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, manager: ScaleManager, person: Person) -> None:
        self._manager = manager
        self._person = person
        self._attr_unique_id = f"{manager.address}_{person.subentry_id}_waist_cm"
        self._attr_device_info = person_device(manager, person)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last is not None and last.native_value is not None:
            self._attr_native_value = last.native_value
            self._manager.set_waist(self._person.subentry_id, last.native_value)

    async def async_set_native_value(self, value: float) -> None:
        self._attr_native_value = value
        self._manager.set_waist(self._person.subentry_id, value)
        self.async_write_ha_state()
