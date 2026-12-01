"""Sensors: a handful on the scale itself, and one set per person."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfMass
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ScaleConfigEntry
from .const import SUBENTRY_PERSON
from .coordinator import Person, ScaleManager
from .entity import person_device, scale_device
from .protocol import IMPEDANCE_KEYS

MEASUREMENT = SensorStateClass.MEASUREMENT
KG = UnitOfMass.KILOGRAMS


def _mass(key: str, precision: int = 1, **kwargs: Any) -> SensorEntityDescription:
    return SensorEntityDescription(
        key=key, translation_key=key, native_unit_of_measurement=KG, state_class=MEASUREMENT,
        suggested_display_precision=precision, **kwargs,
    )


def _percent(key: str) -> SensorEntityDescription:
    return SensorEntityDescription(
        key=key, translation_key=key, native_unit_of_measurement=PERCENTAGE, state_class=MEASUREMENT,
        suggested_display_precision=1,
    )


def _plain(key: str, unit: str | None = None, **kwargs: Any) -> SensorEntityDescription:
    return SensorEntityDescription(
        key=key, translation_key=key, native_unit_of_measurement=unit, state_class=MEASUREMENT, **kwargs
    )


SEGMENTS = ("right_arm", "left_arm", "trunk", "right_leg", "left_leg")

#: Keys are those of ScaleManager.person_values(): the reading itself, then bodycomp.compute()'s values.
#: A key the algorithm does not produce simply yields a sensor that stays unknown.
PERSON_SENSORS: tuple[SensorEntityDescription, ...] = (
    SensorEntityDescription(
        key="weight_kg", translation_key="weight", device_class=SensorDeviceClass.WEIGHT,
        native_unit_of_measurement=KG, state_class=MEASUREMENT, suggested_display_precision=2,
    ),
    _plain("heart_rate", "bpm"),
    SensorEntityDescription(key="measured_at", translation_key="measured_at", device_class=SensorDeviceClass.TIMESTAMP),
    SensorEntityDescription(
        key="composition_measured_at", translation_key="composition_measured_at",
        device_class=SensorDeviceClass.TIMESTAMP, entity_category=EntityCategory.DIAGNOSTIC,
    ),
    SensorEntityDescription(
        key="readings", translation_key="readings", state_class=SensorStateClass.TOTAL,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    _plain("bmi", suggested_display_precision=1),
    _percent("body_fat_percent"),
    _mass("fat_mass_kg"),
    _mass("fat_free_mass_kg"),
    _percent("water_percent"),
    _mass("water_kg"),
    _percent("muscle_percent"),
    _mass("muscle_mass_kg"),
    _mass("skeletal_muscle_kg"),
    _percent("skeletal_muscle_percent"),
    _mass("subcutaneous_fat_kg"),
    _percent("protein_percent"),
    _mass("protein_kg"),
    _mass("bone_kg"),
    _mass("mineral_kg"),
    _percent("subcutaneous_fat_percent"),
    _plain("visceral_fat_level"),
    _plain("bmr_kcal", "kcal/d"),
    # The library's figure, which disagreed with the scale's own screen in the one case compared (34
    # against 50 for a 42-year-old). Shown anyway so the two can be compared over more readings.
    _plain("body_age_years", "y"),
    _plain("body_score"),
    _mass("ideal_weight_kg"),
    *(_mass(f"{segment}_fat_kg") for segment in SEGMENTS),
    *(_mass(f"{segment}_muscle_kg") for segment in SEGMENTS),
    *(
        SensorEntityDescription(
            key=key, translation_key=f"impedance_{key}", native_unit_of_measurement="Ω", state_class=MEASUREMENT,
            suggested_display_precision=1, entity_category=EntityCategory.DIAGNOSTIC,
            entity_registry_enabled_default=False,
        )
        for key in IMPEDANCE_KEYS
    ),
)


@dataclass(frozen=True, kw_only=True)
class ScaleSensorDescription(SensorEntityDescription):
    value: Callable[[ScaleManager], Any]


SCALE_SENSORS: tuple[ScaleSensorDescription, ...] = (
    ScaleSensorDescription(
        key="battery", device_class=SensorDeviceClass.BATTERY, native_unit_of_measurement=PERCENTAGE,
        state_class=MEASUREMENT, entity_category=EntityCategory.DIAGNOSTIC, value=lambda m: m.battery,
    ),
    ScaleSensorDescription(
        key="last_sync", translation_key="last_sync", device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC, value=lambda m: m.last_sync,
    ),
    ScaleSensorDescription(
        key="unassigned_readings", translation_key="unassigned_readings", state_class=SensorStateClass.TOTAL,
        entity_category=EntityCategory.DIAGNOSTIC, value=lambda m: m.store.count_unassigned(p.user_id for p in m.people),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ScaleConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    manager = entry.runtime_data
    async_add_entities(ScaleSensor(manager, description) for description in SCALE_SENSORS)
    for subentry in entry.subentries.values():
        if subentry.subentry_type != SUBENTRY_PERSON:
            continue
        person = Person.from_subentry(subentry)
        async_add_entities(
            (PersonSensor(manager, person, description) for description in PERSON_SENSORS),
            config_subentry_id=subentry.subentry_id,
        )


class _Base(SensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, manager: ScaleManager) -> None:
        self._manager = manager

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, self._manager.signal, self._updated))

    @callback
    def _updated(self) -> None:
        self.async_write_ha_state()


class ScaleSensor(_Base):
    entity_description: ScaleSensorDescription

    def __init__(self, manager: ScaleManager, description: ScaleSensorDescription) -> None:
        super().__init__(manager)
        self.entity_description = description
        self._attr_unique_id = f"{manager.address}_{description.key}"
        self._attr_device_info = scale_device(manager)

    @property
    def native_value(self) -> Any:
        return self.entity_description.value(self._manager)


class PersonSensor(_Base):
    def __init__(self, manager: ScaleManager, person: Person, description: SensorEntityDescription) -> None:
        super().__init__(manager)
        self.entity_description = description
        self._person = person
        self._attr_unique_id = f"{manager.address}_{person.subentry_id}_{description.key}"
        self._attr_device_info = person_device(manager, person)

    @property
    def native_value(self) -> Any:
        return self._manager.person_values(self._person.subentry_id).get(self.entity_description.key)
