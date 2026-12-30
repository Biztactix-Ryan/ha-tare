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
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ScaleConfigEntry
from .bodycomp import BODY_FAT_RATINGS, MUSCLE_RATINGS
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


def _rating(key: str, options: tuple[str, ...]) -> SensorEntityDescription:
    return SensorEntityDescription(
        key=key, translation_key=key, device_class=SensorDeviceClass.ENUM, options=list(options)
    )


def _plain(key: str, unit: str | None = None, **kwargs: Any) -> SensorEntityDescription:
    return SensorEntityDescription(
        key=key, translation_key=key, native_unit_of_measurement=unit, state_class=MEASUREMENT, **kwargs
    )


SEGMENTS = ("right_arm", "left_arm", "trunk", "right_leg", "left_leg")

#: Sensors of earlier versions that no longer exist; their registry entries are removed at setup.
REMOVED_PERSON_SENSORS: tuple[str, ...] = (
    "muscle_percent", "bone_kg", "subcutaneous_fat_percent", "subcutaneous_fat_kg",
    "visceral_fat_level", "body_age_years", "body_score",
    *(f"{segment}_muscle_kg" for segment in SEGMENTS),
)

#: Keys are those of ScaleManager.person_values(): the reading itself, then bodycomp.compute()'s values.
#: A key the calculation does not produce simply yields a sensor that stays unknown.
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
    _mass("muscle_mass_kg"),
    _mass("skeletal_muscle_kg"),
    _percent("skeletal_muscle_percent"),
    _percent("protein_percent"),
    _mass("protein_kg"),
    _mass("mineral_kg"),
    _plain("bmr_kcal", "kcal/d", suggested_display_precision=0),
    _mass("ideal_weight_kg"),
    _plain("fat_mass_index", "kg/m²", suggested_display_precision=1),
    _plain("fat_free_mass_index", "kg/m²", suggested_display_precision=1),
    _plain("skeletal_muscle_index", "kg/m²", suggested_display_precision=1),
    _rating("body_fat_rating", BODY_FAT_RATINGS),
    _rating("muscle_rating", MUSCLE_RATINGS),
    _mass("fat_to_lose_kg"),
    _mass("muscle_to_gain_kg"),
    # The Waist number is where it is entered; this copy is a measurement, so its history is kept long-term.
    _plain("waist_cm", "cm", suggested_display_precision=1),
    _plain("waist_to_height_ratio", suggested_display_precision=2),
    _plain("visceral_fat_area_cm2", "cm²", suggested_display_precision=0),
    *(_mass(f"{segment}_fat_kg") for segment in SEGMENTS),
    *(_mass(f"{segment}_lean_kg") for segment in SEGMENTS),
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
    _remove_retired_sensors(hass, entry)
    async_add_entities(ScaleSensor(manager, description) for description in SCALE_SENSORS)
    for subentry in entry.subentries.values():
        if subentry.subentry_type != SUBENTRY_PERSON:
            continue
        person = Person.from_subentry(subentry)
        async_add_entities(
            (PersonSensor(manager, person, description) for description in PERSON_SENSORS),
            config_subentry_id=subentry.subentry_id,
        )


def _remove_retired_sensors(hass: HomeAssistant, entry: ScaleConfigEntry) -> None:
    """Drop the registry entries of sensors an earlier version created and this one no longer has."""
    registry = er.async_get(hass)
    address = entry.runtime_data.address
    # Exact unique ids: a suffix match would also catch current sensors ("skeletal_muscle_percent").
    retired = {
        f"{address}_{subentry.subentry_id}_{key}"
        for subentry in entry.subentries.values()
        if subentry.subentry_type == SUBENTRY_PERSON
        for key in REMOVED_PERSON_SENSORS
    }
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.domain == "sensor" and entity.unique_id in retired:
            registry.async_remove(entity.entity_id)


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
