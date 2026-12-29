"""Setup: the scale is discovered over Bluetooth; each person is a sub-entry under it."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import BluetoothServiceInfoBleak, async_discovered_service_info
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.util import dt as dt_util

from .const import (
    CONF_AVATAR,
    CONF_BIRTH_DATE,
    CONF_HEIGHT_CM,
    CONF_MODEL,
    CONF_SEX,
    DOMAIN,
    SEX_FEMALE,
    SEX_MALE,
    SUBENTRY_PERSON,
)
from .protocol import LOCAL_NAME
from .store import reading_key

CONF_READINGS = "readings"
CONF_PERSON = "person"


class ScaleConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._discovered: dict[str, str] = {}
        self._models: dict[str, str] = {}
        self._address: str | None = None

    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry: ConfigEntry) -> dict[str, type[ConfigSubentryFlow]]:
        return {SUBENTRY_PERSON: PersonSubentryFlow}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return AssignReadingsFlow()

    async def async_step_bluetooth(self, discovery_info: BluetoothServiceInfoBleak) -> ConfigFlowResult:
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        self._address = discovery_info.address
        self.context["title_placeholders"] = {"name": f"{LOCAL_NAME} {discovery_info.address[-5:]}"}
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._address
        if user_input is not None:
            return self.async_create_entry(
                title=f"{LOCAL_NAME} {self._address[-5:]}", data={CONF_ADDRESS: self._address, CONF_MODEL: LOCAL_NAME}
            )
        self._set_confirm_only()
        return self.async_show_form(step_id="confirm", description_placeholders={"address": self._address})

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._address = user_input[CONF_ADDRESS]
            model = self._models.get(self._address, LOCAL_NAME)
            await self.async_set_unique_id(self._address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=f"{model} {self._address[-5:]}", data={CONF_ADDRESS: self._address, CONF_MODEL: model}
            )
        configured = self._async_current_ids()
        other: dict[str, str] = {}
        for info in async_discovered_service_info(self.hass, connectable=True):
            if info.address in configured or not info.name or info.name == info.address:
                continue
            self._models[info.address] = info.name
            if info.name == LOCAL_NAME:
                self._discovered[info.address] = f"{info.name} ({info.address})"
            else:
                # Any other named, connectable device, for people trying a model Tare does not know yet.
                other[info.address] = f"Untested: {info.name} ({info.address})"
        self._discovered.update(sorted(other.items(), key=lambda item: item[1]))
        if not self._discovered:
            return self.async_abort(reason="no_devices_found")
        return self.async_show_form(
            step_id="user", data_schema=vol.Schema({vol.Required(CONF_ADDRESS): vol.In(self._discovered)})
        )


def _person_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_NAME, default=defaults.get(CONF_NAME, vol.UNDEFINED)): selector.TextSelector(),
            vol.Required(CONF_SEX, default=defaults.get(CONF_SEX, vol.UNDEFINED)): selector.SelectSelector(
                selector.SelectSelectorConfig(options=[SEX_MALE, SEX_FEMALE], translation_key=CONF_SEX)
            ),
            # Typed, not picked: Home Assistant's date picker only steps a month at a time, which is no way
            # to reach a year of birth.
            vol.Required(
                CONF_BIRTH_DATE, default=defaults.get(CONF_BIRTH_DATE, vol.UNDEFINED)
            ): selector.TextSelector(),
            vol.Required(
                CONF_HEIGHT_CM, default=defaults.get(CONF_HEIGHT_CM, vol.UNDEFINED)
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=90, max=220, step=1, unit_of_measurement="cm", mode=selector.NumberSelectorMode.BOX
                )
            ),
            vol.Required(CONF_AVATAR, default=defaults.get(CONF_AVATAR, 0)): selector.NumberSelector(
                selector.NumberSelectorConfig(min=0, max=9, step=1, mode=selector.NumberSelectorMode.BOX)
            ),
        }
    )


def _parse_birth_date(text: str) -> date | None:
    """Accept 1985-03-14, 14/03/1985 or 14-03-1985. None if it is not a date, or not an age the scale's
    calculation accepts (6 to 99)."""
    text = text.strip()
    parsed = None
    for pattern in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            parsed = datetime.strptime(text, pattern).date()
            break
        except ValueError:
            continue
    if parsed is None:
        return None
    today = dt_util.now().date()
    age = today.year - parsed.year - ((today.month, today.day) < (parsed.month, parsed.day))
    return parsed if 6 <= age <= 99 else None


def _person_data(user_input: dict[str, Any], birth_date: date) -> dict[str, Any]:
    return {
        CONF_SEX: user_input[CONF_SEX],
        CONF_BIRTH_DATE: birth_date.isoformat(),
        CONF_HEIGHT_CM: int(user_input[CONF_HEIGHT_CM]),
        CONF_AVATAR: int(user_input[CONF_AVATAR]),
    }


class PersonSubentryFlow(ConfigSubentryFlow):
    """Add or edit a person. The profile is pushed to the scale at the next sync."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if birth_date := _parse_birth_date(user_input[CONF_BIRTH_DATE]):
                return self.async_create_entry(
                    title=user_input[CONF_NAME].strip(), data=_person_data(user_input, birth_date)
                )
            errors[CONF_BIRTH_DATE] = "invalid_birth_date"
        return self.async_show_form(step_id="user", data_schema=_person_schema(user_input or {}), errors=errors)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        subentry = self._get_reconfigure_subentry()
        errors: dict[str, str] = {}
        if user_input is not None:
            if birth_date := _parse_birth_date(user_input[CONF_BIRTH_DATE]):
                return self.async_update_and_abort(
                    self._get_entry(), subentry, title=user_input[CONF_NAME].strip(),
                    data=_person_data(user_input, birth_date),
                )
            errors[CONF_BIRTH_DATE] = "invalid_birth_date"
        defaults = user_input or {CONF_NAME: subentry.title, **subentry.data}
        return self.async_show_form(step_id="reconfigure", data_schema=_person_schema(defaults), errors=errors)


#: The "Belongs to" choice that takes a reading away from everyone.
NOBODY = "nobody"


class AssignReadingsFlow(OptionsFlow):
    """The scale's Configure button: move readings to the person they belong to.

    A reading has no owner when it was taken as a guest, or under a profile that was on the scale before
    Tare was set up. A reading has the wrong owner when someone weighed in under another person's profile.
    Either can be moved to a person, or to nobody.
    """

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        manager = self.config_entry.runtime_data
        people = {person.subentry_id: person.name for person in manager.people}
        if not people:
            return self.async_abort(reason="no_people")
        readings = manager.store.all()
        if not readings:
            return self.async_abort(reason="no_readings")
        if user_input is not None:
            target = user_input[CONF_PERSON]
            moved = await manager.async_assign_readings(user_input[CONF_READINGS], "" if target == NOBODY else target)
            if target == NOBODY:
                return self.async_abort(reason="readings_unassigned", description_placeholders={"count": str(moved)})
            return self.async_abort(
                reason="readings_assigned", description_placeholders={"count": str(moved), "name": people[target]}
            )
        options = [
            selector.SelectOptionDict(value=reading_key(r), label=_reading_label(r, people.get(r.user_id)))
            for r in reversed(readings)
        ]
        schema = vol.Schema(
            {
                vol.Required(CONF_READINGS): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=options, multiple=True, mode=selector.SelectSelectorMode.LIST)
                ),
                vol.Required(CONF_PERSON): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            *(selector.SelectOptionDict(value=k, label=v) for k, v in people.items()),
                            selector.SelectOptionDict(value=NOBODY, label="Nobody (unassigned)"),
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)


def _reading_label(reading, owner: str | None) -> str:
    when = dt_util.as_local(dt_util.utc_from_timestamp(reading.time)).strftime("%Y-%m-%d %H:%M")
    detail = "with body composition" if reading.has_impedance else "weight only"
    return f"{when}  ·  {reading.weight_kg:.2f} kg  ·  {detail}  ·  {owner or 'unassigned'}"
