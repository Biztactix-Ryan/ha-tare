"""The integration inside Home Assistant: setup flow, people as sub-entries, the sync, and the sensors."""

from types import MappingProxyType
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import SOURCE_BLUETOOTH, ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from homeassistant.core import State
from pytest_homeassistant_custom_component.common import MockConfigEntry, mock_restore_cache_with_extra_data

from custom_components.tare import protocol as p
from custom_components.tare.const import DOMAIN

ADDRESS = "CF:12:34:56:78:9A"
COORDINATOR = "custom_components.tare.coordinator"

# A reading as the real scale stored it on 2026-12-01 (see tests/test_protocol.py for the raw record).
IMPEDANCE = {
    "right_arm_20khz": 324.8, "right_arm_100khz": 281.7, "left_arm_20khz": 344.3, "left_arm_100khz": 302.5,
    "trunk_20khz": 23.4, "trunk_100khz": 21.5, "right_leg_20khz": 239.0, "right_leg_100khz": 205.7,
    "left_leg_20khz": 253.5, "left_leg_100khz": 219.1,
}


def _entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=ADDRESS, title="CF577 78:9A", data={"address": ADDRESS},
        subentries_data=[
            {
                "subentry_type": "person", "title": "Ryan", "unique_id": None, "subentry_id": "person1",
                # Born so that the age is 42 on the day of the reading, matching what the scale's screen used.
                "data": {"sex": "male", "birth_date": "1984-06-01", "height_cm": 172, "avatar": 0},
            }
        ],
    )
    entry.add_to_hass(hass)
    return entry


def _reading(user_id: str, time: int = 1796114800, weight: float = 97.15) -> p.Reading:
    return p.Reading(time=time, user_id=user_id, member_id=user_id, weight_kg=weight, heart_rate=101,
                     impedance_ohm=dict(IMPEDANCE), raw="00" * 48)


class FakeSession:
    """Stands in for the Bluetooth session and records the order things happened in."""

    def __init__(self, log: list, users: list[bytes], history: dict[bytes, list[p.Reading]]) -> None:
        self.log, self.users, self.history = log, users, history

    async def start(self, *, authenticate: bool) -> None:
        self.log.append(("start", authenticate))

    async def read_battery(self) -> int:
        return 62

    async def read_firmware(self) -> str:
        return "127.305.303.520"

    async def sync_time(self, offset: int) -> None:
        self.log.append(("time", offset))

    async def list_users(self) -> list[bytes]:
        return list(self.users)

    async def store_user(self, profile: p.Profile, bitmap: bytes) -> None:
        self.log.append(("store_user", profile, len(bitmap), any(bitmap)))

    async def delete_user(self, user_id: str) -> bool:
        self.log.append(("delete_user", user_id))
        return True

    async def fetch_history(self, user_id: bytes) -> list[p.Reading]:
        self.log.append(("fetch", p.id_text(user_id)))
        return self.history.get(user_id, [])

    async def ack_history(self) -> None:
        self.log.append(("ack",))


@pytest.fixture
def scale(hass: HomeAssistant):
    """Patch out Bluetooth: the manager finds 'a device', connects to a mock, and talks to a FakeSession."""
    log: list = []
    state = {"users": [], "history": {}}
    info = MagicMock(manufacturer_data={0xCF40: bytes.fromhex("123456789a00f1b5bb620d40000000000069")})
    with (
        patch(f"{COORDINATOR}.bluetooth.async_ble_device_from_address", return_value=MagicMock()),
        patch(f"{COORDINATOR}.bluetooth.async_last_service_info", return_value=info),
        patch(f"{COORDINATOR}.establish_connection", AsyncMock(return_value=AsyncMock())),
        patch(f"{COORDINATOR}.describe_gatt", AsyncMock(return_value={})),
        patch(f"{COORDINATOR}.ScaleSession", lambda client, address, trace=None: FakeSession(log, state["users"], state["history"])),
    ):
        yield log, state


async def test_bluetooth_discovery_creates_the_scale(hass: HomeAssistant) -> None:
    info = MagicMock(address=ADDRESS)
    info.name = "CF577"
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "confirm"
    with patch("custom_components.tare.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"address": ADDRESS, "model": "CF577"} and result["result"].unique_id == ADDRESS

    again = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info)
    assert again["type"] is FlowResultType.ABORT and again["reason"] == "already_configured"


async def test_adding_a_person_creates_a_subentry(hass: HomeAssistant, scale) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, title="CF577", data={"address": ADDRESS})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    result = await hass.config_entries.subentries.async_init((entry.entry_id, "person"), context={"source": "user"})
    assert result["type"] is FlowResultType.FORM
    person = {"name": " Alex ", "sex": "female", "height_cm": 176, "avatar": 1}
    # A date that is not one, and today's date (what an untouched date picker used to save), are refused.
    for bad in ("sometime in 1979", dt_util.now().date().isoformat()):
        result = await hass.config_entries.subentries.async_configure(result["flow_id"], {**person, "birth_date": bad})
        assert result["type"] is FlowResultType.FORM and result["errors"] == {"birth_date": "invalid_birth_date"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {**person, "birth_date": "10/04/1979"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (subentry,) = entry.subentries.values()
    assert subentry.title == "Alex"
    assert subentry.data == {"sex": "female", "birth_date": "1979-04-10", "height_cm": 176, "avatar": 1}


async def test_sync_stores_readings_before_acknowledging(hass: HomeAssistant, scale) -> None:
    log, state = scale
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data
    state["users"] = [p.pad_id("someone-else"), p.pad_id("person1")]
    state["history"] = {
        p.pad_id("person1"): [_reading("person1")],
        p.pad_id("someone-else"): [_reading("someone-else", time=1796110000)],
        p.UNASSIGNED_USER_ID: [_reading("", time=1796100000)],
    }
    events = []
    hass.bus.async_listen("tare_reading", events.append)

    saved_at_ack = []
    original_ack = FakeSession.ack_history

    async def ack(self):
        saved_at_ack.append(len(manager.store._store._data["readings"]) if manager.store._store._data else None)
        await original_ack(self)

    with patch.object(FakeSession, "ack_history", ack), patch.object(
        manager.store._store, "async_save", AsyncMock(side_effect=lambda data: setattr(manager.store._store, "_data", data))
    ):
        assert await manager.async_sync() == 3
    await hass.async_block_till_done()

    kinds = [step[0] for step in log]
    assert kinds[:2] == ["start", "time"] and log[0] == ("start", True)
    # Tare has never sent this person, so their profile is pushed, with a rendered (non-blank) name.
    (stored,) = [step for step in log if step[0] == "store_user"]
    assert stored[1].user_id == "person1" and stored[1].male and stored[1].height_cm == 172
    assert stored[2] == 800 and stored[3] is True
    # Every user the scale holds is collected, known to us or not, plus unassigned readings.
    assert [step[1] for step in log if step[0] == "fetch"] == ["someone-else", "person1", "0" * 64]
    assert kinds.count("ack") == 3 and "delete_user" not in kinds
    # Each acknowledgement happened only after the readings fetched so far were saved.
    assert saved_at_ack == [1, 2, 3]
    assert len(events) == 3 and manager.battery == 62 and manager.store.count_unassigned(p.user_id for p in manager.people) == 2

    # Battery and last sync survive a restart (here: a reload of the entry).
    saved = manager.store._store._data
    with patch("custom_components.tare.store.Store.async_load", AsyncMock(return_value=saved)):
        assert await hass.config_entries.async_reload(entry.entry_id)
    manager = entry.runtime_data
    assert manager.battery == 62 and manager.last_sync is not None and manager.firmware == "127.305.303.520"

    # A second sync with nothing changed pushes no profile and adds nothing.
    log.clear()
    state["users"] = [p.pad_id("person1")]
    assert await manager.async_sync() == 0
    assert "store_user" not in [step[0] for step in log]


async def test_remove_unknown_users_only_when_asked(hass: HomeAssistant, scale) -> None:
    log, state = scale
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    state["users"] = [p.pad_id("person1"), p.pad_id("ru-user-2")]
    await entry.runtime_data.async_sync(remove_unknown_users=True)
    assert [step for step in log if step[0] == "delete_user"] == [("delete_user", "ru-user-2")]


async def test_sensors_show_the_reading_and_its_body_composition(hass: HomeAssistant, scale) -> None:
    """A real reading and profile; the scale's own screen showed 32.8 % fat and 49.2 % water for it."""
    log, state = scale
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    state["users"] = [p.pad_id("person1")]
    state["history"] = {p.pad_id("person1"): [_reading("person1")]}
    await entry.runtime_data.async_sync()
    await hass.async_block_till_done()

    def value(name: str) -> float:
        return float(hass.states.get(f"sensor.ryan_{name}").state)

    assert value("weight") == 97.15
    assert value("heart_rate") == 101
    assert value("bmi") == pytest.approx(32.8, abs=0.05)
    # Published equations, not the vendor's: near the 32.8 % fat and 49.2 % water the scale displayed.
    assert value("body_fat") == pytest.approx(37.3, abs=0.1)
    assert value("body_water") == pytest.approx(44.5, abs=0.1)
    assert value("skeletal_muscle") == pytest.approx(27.8, abs=0.1)
    assert value("lean_mass_trunk") > value("lean_mass_right_leg") > value("lean_mass_right_arm") > 0
    assert value("fat_trunk") > value("fat_right_leg") > value("fat_right_arm") > 0
    assert hass.states.get("sensor.ryan_body_age") is None
    assert hass.states.get("sensor.ryan_body_fat_rating").state == "obese"
    assert hass.states.get("sensor.ryan_muscle_rating").state == "moderate"
    assert value("soft_lean_mass") == pytest.approx(60.87 * 0.932, abs=0.1)

    # The waist figures appear once a waist is entered, and not before.
    assert hass.states.get("sensor.ryan_visceral_fat_area").state == "unknown"
    assert hass.states.get("number.ryan_waist").state == "unknown"
    await hass.services.async_call(
        "number", "set_value", {"entity_id": "number.ryan_waist", "value": 100}, blocking=True)
    assert value("waist_measurement") == 100
    assert value("waist_to_height_ratio") == pytest.approx(100 / 172)
    assert value("visceral_fat_area") == pytest.approx(4.59 * 100 + 2.188 * 42 - 370.379)
    assert hass.states.get("sensor.cf577_78_9a_battery").state == "62"
    # The person's device hangs off the scale's.
    devices = dr.async_get(hass)
    scale_dev = devices.async_get_device(identifiers={(DOMAIN, ADDRESS)})
    person_dev = devices.async_get_device(identifiers={(DOMAIN, f"{ADDRESS}_person1")})
    assert person_dev.via_device_id == scale_dev.id


async def test_an_unlisted_model_can_be_added_and_is_marked_untested(hass: HomeAssistant, scale) -> None:
    def advert(name: str, address: str) -> MagicMock:
        info = MagicMock(address=address)
        info.name = name
        return info

    nearby = [advert("CF577", ADDRESS), advert("CF597", "AA:BB:CC:DD:EE:01"), advert("AA:BB:CC:DD:EE:02", "AA:BB:CC:DD:EE:02")]
    with patch("custom_components.tare.config_flow.async_discovered_service_info", return_value=nearby):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    options = dict(result["data_schema"].schema["address"].container)
    assert options == {ADDRESS: f"CF577 ({ADDRESS})", "AA:BB:CC:DD:EE:01": "Untested: CF597 (AA:BB:CC:DD:EE:01)"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"address": "AA:BB:CC:DD:EE:01"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"address": "AA:BB:CC:DD:EE:01", "model": "CF597"}
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, "AA:BB:CC:DD:EE:01")})
    assert device.model == "CF597"


async def test_diagnostics_keep_the_evidence_and_drop_the_identity(hass: HomeAssistant, scale) -> None:
    from custom_components.tare.diagnostics import async_get_config_entry_diagnostics

    log, state = scale
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    manager = entry.runtime_data
    state["users"] = [p.pad_id("person1")]
    state["history"] = {p.pad_id("person1"): [_reading("person1")]}
    gatt = {"services": [{"uuid": p.CHAR_DATA, "characteristics": []}],
            "device_information": {"model": "CF577", "firmware": "127.305.303.520"}, "mtu": 247}
    with patch(f"{COORDINATOR}.describe_gatt", AsyncMock(return_value=gatt)):
        await manager.async_sync()
    # What a real session would have traced, including the serial as text and a profile being written.
    manager.debug.frame("rx", "fff2", b"CF123456789A" + p.pad_id("person1")[:8])
    manager.debug.frame("tx", "fff2", bytes([0, 3]) + b"a name picture" * 10)
    manager.debug.frame("rx", "fff3", bytes.fromhex("010d0500f325"))

    data = await async_get_config_entry_diagnostics(hass, entry)
    text = repr(data).lower()
    for secret in ("cf:12:34:56:78:9a", "cf123456789a", "123456789a", "78:9a", "ryan", "1984", "person1",
                   b"CF123456789A".hex(), b"a name picture".hex()):
        assert secret not in text, secret
    assert data["model"] is None and data["tested_model"] is True and data["tare_version"]
    assert data["gatt"]["device_information"]["firmware"] == "127.305.303.520"
    assert data["advertisement"]["needs_auth"] is True
    assert data["advertisement"]["manufacturer_data"] == {"0xcf40": "<address tail>00f1b5bb620d40000000000069"}
    assert data["sessions"][-1]["outcome"] == "ok, 1 new reading(s)"
    frames = [f for f in data["frames"] if "hex" in f]
    assert frames[-1] == {"t": frames[-1]["t"], "dir": "rx", "char": "fff3", "hex": "010d0500f325"}
    assert frames[-2]["hex"] == "0003..(140 bytes)"
    # Readings are deliberately kept: they are what a developer needs.
    assert data["people"] == [{"person": 1, "sex": "male", "height_cm": 172, "age": 42, "readings": 1,
                               "latest_reading": data["people"][0]["latest_reading"]}]
    assert data["people"][0]["latest_reading"]["weight_kg"] == 97.15


async def test_a_failed_session_is_recorded_for_diagnostics(hass: HomeAssistant, scale) -> None:
    log, state = scale
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    manager = entry.runtime_data
    with (
        patch(f"{COORDINATOR}.describe_gatt", AsyncMock(return_value={"services": []})),
        patch.object(FakeSession, "start", AsyncMock(side_effect=TimeoutError("no reply on fff1"))),
        pytest.raises(TimeoutError),
    ):
        await manager.async_sync()
    assert manager.debug.gatt == {"services": []}  # captured before the protocol was attempted
    assert manager.debug.sessions[-1]["outcome"] == "failed: TimeoutError: no reply on fff1"


async def test_an_asleep_scale_is_a_plain_message_not_a_traceback(hass: HomeAssistant, scale) -> None:
    from bleak.exc import BleakError
    from homeassistant.exceptions import HomeAssistantError

    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    with (
        patch(f"{COORDINATOR}.establish_connection", AsyncMock(side_effect=BleakError("Failed to connect"))),
        pytest.raises(HomeAssistantError, match="step on it briefly"),
    ):
        await hass.services.async_call(
            "button", "press", {"entity_id": "button.cf577_78_9a_sync_now"}, blocking=True
        )
    assert entry.runtime_data.debug.sessions[-1]["outcome"].startswith("could not connect: BleakError")


async def test_unassigned_readings_can_be_moved_to_a_person(hass: HomeAssistant, scale) -> None:
    """A weigh-in taken as a guest, or under a profile from before Tare, is handed over from Configure."""
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    manager = entry.runtime_data
    manager.store.add([_reading("old-profile", time=1796110000, weight=97.45), _reading("", time=1796110500)])
    manager._recompute()
    assert manager.store.count_unassigned(p.user_id for p in manager.people) == 2
    person = manager.people[0]
    assert "weight_kg" not in manager.person_values(person.subentry_id)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == "form" and result["step_id"] == "init"
    with patch.object(manager.store, "async_save", AsyncMock()) as save:
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"readings": ["1796110000|old-profile"], "person": person.subentry_id}
        )
    await hass.async_block_till_done()
    assert result["type"] == "abort" and result["reason"] == "readings_assigned"
    assert result["description_placeholders"]["count"] == "1"
    save.assert_awaited_once()
    assert manager.person_values(person.subentry_id)["weight_kg"] == 97.45
    assert manager.store.count_unassigned(p.user_id for p in manager.people) == 1



async def test_a_misfiled_reading_can_be_taken_back(hass: HomeAssistant, scale) -> None:
    """Someone weighed in under another person's profile: the reading is listed with its owner and moves."""
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    manager = entry.runtime_data
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == "abort" and result["reason"] == "no_readings"

    manager.store.add([_reading("person1", time=1796110000, weight=97.45), _reading("person1", time=1796120000, weight=82.0)])
    manager._recompute()
    assert manager.person_values("person1")["weight_kg"] == 82.0

    result = await hass.config_entries.options.async_init(entry.entry_id)
    labels = [option["label"] for option in result["data_schema"].schema["readings"].config["options"]]
    assert len(labels) == 2 and labels[0].endswith("82.00 kg  ·  with body composition  ·  Ryan")
    with patch.object(manager.store, "async_save", AsyncMock()):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"readings": ["1796120000|person1"], "person": "nobody"}
        )
    await hass.async_block_till_done()
    assert result["type"] == "abort" and result["reason"] == "readings_unassigned"
    assert result["description_placeholders"] == {"count": "1"}
    assert manager.person_values("person1")["weight_kg"] == 97.45
    assert manager.store.count_unassigned(p.user_id for p in manager.people) == 1

    result = await hass.config_entries.options.async_init(entry.entry_id)
    labels = [option["label"] for option in result["data_schema"].schema["readings"].config["options"]]
    assert labels[0].endswith("unassigned")


async def test_a_full_scale_does_not_cost_the_sync_and_room_is_made_first(hass: HomeAssistant, scale) -> None:
    """Seen on a real CF577: five users held, a sixth refused. Readings must still be collected, and
    'Remove unknown users' must delete before it sends anyone, or it could never free the space."""
    from custom_components.tare.client import UserNotStored

    log, state = scale
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data
    state["users"] = [p.pad_id("old-1"), p.pad_id("old-2")]
    state["history"] = {p.pad_id("old-1"): [_reading("old-1")]}

    with patch.object(FakeSession, "store_user", AsyncMock(side_effect=UserNotStored("no room"))):
        assert await manager.async_sync() == 1
    assert manager.not_stored == ["Ryan"] and manager.last_sync is not None
    with pytest.raises(HomeAssistantError, match="no room for Ryan"):
        await _press_with_refusal(hass)

    log.clear()
    await manager.async_sync(remove_unknown_users=True)
    kinds = [step[0] for step in log]
    assert manager.not_stored == []
    assert kinds.index("fetch") < kinds.index("delete_user") < kinds.index("store_user")
    assert kinds.count("delete_user") == 2


async def _press_with_refusal(hass: HomeAssistant) -> None:
    from custom_components.tare.client import UserNotStored

    with patch.object(FakeSession, "store_user", AsyncMock(side_effect=UserNotStored("no room"))):
        await hass.services.async_call(
            "button", "press", {"entity_id": "button.cf577_78_9a_sync_now"}, blocking=True
        )


async def test_sensors_an_earlier_version_created_are_removed(hass: HomeAssistant, scale) -> None:
    entry = _entry(hass)
    registry = er.async_get(hass)
    retired = registry.async_get_or_create(
        "sensor", DOMAIN, f"{ADDRESS}_person1_body_age_years", config_entry=entry)
    also_retired = registry.async_get_or_create(
        "sensor", DOMAIN, f"{ADDRESS}_person1_trunk_muscle_kg", config_entry=entry)
    # "muscle_percent" is retired; "skeletal_muscle_percent" ends the same way and is current.
    current = registry.async_get_or_create(
        "sensor", DOMAIN, f"{ADDRESS}_person1_skeletal_muscle_percent", config_entry=entry)
    removed: list[str] = []
    hass.bus.async_listen(
        er.EVENT_ENTITY_REGISTRY_UPDATED,
        lambda event: removed.append(event.data["entity_id"]) if event.data["action"] == "remove" else None,
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert registry.async_get(retired.entity_id) is None
    assert registry.async_get(also_retired.entity_id) is None
    assert sorted(removed) == sorted([retired.entity_id, also_retired.entity_id])
    assert registry.async_get(current.entity_id) is not None
    kept = {e.unique_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)}
    assert f"{ADDRESS}_person1_skeletal_muscle_kg" in kept and f"{ADDRESS}_person1_body_fat_percent" in kept
    assert f"{ADDRESS}_person1_skeletal_muscle_percent" in kept


async def test_waist_survives_a_restart(hass: HomeAssistant, scale) -> None:
    mock_restore_cache_with_extra_data(hass, [(
        State("number.ryan_waist", "98.5"),
        {"native_max_value": 250.0, "native_min_value": 40.0, "native_step": 0.5,
         "native_unit_of_measurement": "cm", "native_value": 98.5},
    )])
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert float(hass.states.get("number.ryan_waist").state) == 98.5
    assert entry.runtime_data.waist_cm == {"person1": 98.5}

