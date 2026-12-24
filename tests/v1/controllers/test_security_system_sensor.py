"""Test Security System Sensor"""

import copy

import pytest

from aioafero.device import AferoState
from aioafero.v1.controllers.security_system import security_system_callback
from aioafero.v1.controllers.security_system_sensor import AferoBinarySensor, features
from tests.v1 import utils
from tests.v1.dump_tools import poll, settle

security_system = utils.create_devices_from_data("security-system.json")[1]
security_system_sensors = security_system_callback(
    utils.create_devices_from_data("security-system.json")[1]
).split_devices
security_system_sensor_2 = security_system_sensors[1]


@pytest.fixture
def mocked_controller(mocked_bridge, mocker):
    mocker.patch("time.time", return_value=12345)
    return mocked_bridge.security_systems_sensors


@pytest.mark.asyncio
async def test_initialize(mocked_controller):
    await mocked_controller._bridge.generate_devices_from_data([security_system])
    await mocked_controller._bridge.async_block_until_done()
    assert len(mocked_controller.items) == 3
    dev = mocked_controller["7f4e4c01-e799-45c5-9b1a-385433a78edc-sensor-2"]
    assert dev.available is True
    assert dev.id == "7f4e4c01-e799-45c5-9b1a-385433a78edc-sensor-2"
    assert dev.update_id == "7f4e4c01-e799-45c5-9b1a-385433a78edc"
    assert dev.instance == 2
    assert dev.sensors == {}
    assert dev.binary_sensors == {
        "tampered|None": AferoBinarySensor(
            id="tampered|None",
            owner="7f4e4c01-e799-45c5-9b1a-385433a78edc-sensor-2",
            current_value="Off",
            _error="On",
            unit=None,
            instance=None,
        ),
        "triggered|None": AferoBinarySensor(
            id="triggered|None",
            owner="7f4e4c01-e799-45c5-9b1a-385433a78edc-sensor-2",
            current_value="On",
            _error="On",
            unit=None,
            instance=None,
        ),
    }
    assert dev.selects == {
        ("bypassType", None): features.SelectFeature(
            function_class="bypassType",
            function_instance=None,
            selected="Off",
            selects={
                "Off",
                "Manual",
                "On",
            },
            name="Bypass",
        ),
        ("chirpMode", None): features.SelectFeature(
            function_class="chirpMode",
            function_instance=None,
            selected="Off",
            selects={
                "Off",
                "On",
            },
            name="Chime",
        ),
        ("triggerType", None): features.SelectFeature(
            function_class="triggerType",
            function_instance=None,
            selected="Home/Away",
            selects={
                "Away",
                "Home",
                "Home/Away",
                "Off",
            },
            name="Alarming State",
        ),
    }


@pytest.mark.asyncio
async def test_update_elem(mocked_controller, caplog):
    caplog.set_level("DEBUG")
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("security-system.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    dev_update = copy.deepcopy(security_system_sensor_2)
    new_states = [
        AferoState(
            functionClass="chirpMode",
            value="On",
            lastUpdateTime=None,
            functionInstance=None,
        ),
        AferoState(
            functionClass="triggerType",
            value="Away",
            lastUpdateTime=None,
            functionInstance=None,
        ),
        AferoState(
            functionClass="bypassType",
            value="Manual",
            lastUpdateTime=None,
            functionInstance=None,
        ),
        AferoState(
            functionClass="top-level-key",
            value="security-sensor-config-v2",
            lastUpdateTime=None,
            functionInstance=None,
        ),
        AferoState(
            functionClass="tampered",
            value="On",
            lastUpdateTime=None,
            functionInstance=None,
        ),
        AferoState(
            functionClass="triggered",
            value="Off",
            lastUpdateTime=None,
            functionInstance=None,
        ),
        AferoState(
            functionClass="available",
            value=False,
            lastUpdateTime=None,
            functionInstance=None,
        ),
    ]
    for state in new_states:
        utils.modify_state(dev_update, state)
    updates = await mocked_controller.update_elem(dev_update)
    await mocked_controller._bridge.async_block_until_done()
    assert updates == {
        "select-('bypassType', None)",
        "select-('chirpMode', None)",
        "binary-tampered|None",
        "select-('triggerType', None)",
        "binary-triggered|None",
        "available",
    }
    dev = mocked_controller[security_system_sensor_2.id]
    assert dev.available is False
    assert dev.sensors == {}
    assert dev.binary_sensors == {
        "tampered|None": AferoBinarySensor(
            id="tampered|None",
            owner="7f4e4c01-e799-45c5-9b1a-385433a78edc-sensor-2",
            current_value="On",
            _error="On",
            unit=None,
            instance=None,
        ),
        "triggered|None": AferoBinarySensor(
            id="triggered|None",
            owner="7f4e4c01-e799-45c5-9b1a-385433a78edc-sensor-2",
            current_value="Off",
            _error="On",
            unit=None,
            instance=None,
        ),
    }
    assert dev.selects == {
        ("bypassType", None): features.SelectFeature(
            function_class="bypassType",
            function_instance=None,
            selected="Manual",
            selects={
                "Off",
                "Manual",
                "On",
            },
            name="Bypass",
        ),
        ("chirpMode", None): features.SelectFeature(
            function_class="chirpMode",
            function_instance=None,
            selected="On",
            selects={
                "Off",
                "On",
            },
            name="Chime",
        ),
        ("triggerType", None): features.SelectFeature(
            function_class="triggerType",
            function_instance=None,
            selected="Away",
            selects={
                "Away",
                "Home",
                "Home/Away",
                "Off",
            },
            name="Alarming State",
        ),
    }


@pytest.mark.asyncio
async def test_update_security_sensor_no_updates(mocked_controller):
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("security-system.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    updates = await mocked_controller.update_elem(security_system_sensor_2)
    assert updates == set()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    (
        "device",
        "updates",
    ),
    [
        # Selects are updated
        (
            security_system_sensor_2,
            {
                "selects": {
                    ("chirpMode", None): "On",
                    ("triggerType", None): "Away",
                    ("bypassType", None): "On",
                    ("doesnt_exist", None): "On",
                }
            },
        ),
    ],
)
async def test_set_state(device, updates, mocked_controller, mocker):
    bridge = mocked_controller._bridge
    await bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("security-system.json")
    )
    await bridge.async_block_until_done()
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_state(device.id, **updates)
    await bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        security_system.id,
        [
            {
                "functionClass": "sensor-config",
                "functionInstance": "sensor-2",
                "value": {
                    "security-sensor-config-v2": {
                        "chirpMode": 1,
                        "triggerType": 2,
                        "bypassType": 4,
                    }
                },
                "lastUpdateTime": mocker.ANY,
            }
        ],
    )
    dev = mocked_controller["7f4e4c01-e799-45c5-9b1a-385433a78edc-sensor-2"]
    assert dev.selects[("chirpMode", None)].selected == "On"
    assert dev.selects[("triggerType", None)].selected == "Away"
    assert dev.selects[("bypassType", None)].selected == "On"


@pytest.mark.asyncio
async def test_set_state_bad_device(mocked_controller, mocker):
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_state(
        "bad device",
        selects={
            "selects": {
                ("sensor-2", "chirpMode"): "On",
                ("sensor-2", "triggerType"): "Away",
                ("sensor-2", "bypassType"): "On",
            }
        },
    )
    update_afero_api.assert_not_awaited()


@pytest.mark.asyncio
async def test_set_states_nothing(mocked_controller, mocker):
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("security-system.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_state(
        security_system_sensor_2.id,
    )
    update_afero_api.assert_not_awaited()


@pytest.mark.asyncio
async def test_emitting(mocked_bridge):
    # Simulate the discovery process
    await mocked_bridge.generate_devices_from_data([security_system])
    await mocked_bridge.async_block_until_done()
    assert len(mocked_bridge.security_systems_sensors._items) == 3
    dev_update = copy.deepcopy(security_system)
    # Simulate an update
    utils.modify_state(
        dev_update,
        AferoState(
            functionClass="sensor-state",
            functionInstance="sensor-2",
            value={
                "security-sensor-state": {
                    "deviceType": 2,
                    "tampered": 0,
                    "triggered": 1,
                    "missing": 1,
                    "versionBuild": 3,
                    "versionMajor": 2,
                    "versionMinor": 0,
                    "batteryLevel": 100,
                }
            },
        ),
    )
    await mocked_bridge.generate_devices_from_data([dev_update])
    await mocked_bridge.async_block_until_done()
    assert len(mocked_bridge.security_systems_sensors._items) == 3
    assert not mocked_bridge.security_systems_sensors._items[
        "7f4e4c01-e799-45c5-9b1a-385433a78edc-sensor-2"
    ].available


@pytest.fixture
async def unnamed_bypass(mocked_controller, mocker):
    """Return a sensor with a bypass that has no name, and what is sent."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("security-system-disarmed.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    (sensor,) = [item for item in mocked_controller if item.instance == 5]
    return sensor, utils.mock_update_api(mocked_controller, mocker)


BYPASS = ("bypassType", None)
NAMED = {"Off", "Manual", "On"}


@pytest.mark.parametrize(
    ("selects", "sent", "selected", "options"),
    [
        # Changing something else keeps it
        (
            {("chirpMode", None): "On"},
            {"chirpMode": 1, "triggerType": 2, "bypassType": 3},
            "Unknown (3)",
            NAMED | {"Unknown (3)"},
        ),
        # It is not offered once it is gone, as nobody knows what it does
        (
            {BYPASS: "Off"},
            {"chirpMode": 0, "triggerType": 2, "bypassType": 0},
            "Off",
            NAMED,
        ),
    ],
)
async def test_bypass_without_a_name(
    mocked_controller, unnamed_bypass, selects, sent, selected, options
):
    """It is shown by its number, and is an option for as long as it is selected."""
    sensor, update_afero_api = unnamed_bypass
    assert sensor.selects[BYPASS].selected == "Unknown (3)"
    assert sensor.selects[BYPASS].selects == NAMED | {"Unknown (3)"}
    await mocked_controller.set_state(sensor.id, selects=selects)
    await mocked_controller._bridge.async_block_until_done()
    ((_, (state,)), _) = update_afero_api.await_args
    assert state["value"]["security-sensor-config-v2"] == sent
    assert sensor.selects[BYPASS].selected == selected
    assert sensor.selects[BYPASS].selects == options


@pytest.mark.parametrize(
    ("selects", "warning"),
    [
        ({BYPASS: "Bogus"}, "Unknown bypassType Bogus. Available values: Manual, Off,"),
        ({BYPASS: "Unknown (7)"}, "Unknown bypassType Unknown (7). Available"),
        # The value it has, or something it does not have
        ({BYPASS: "Unknown (3)"}, ""),
        ({("nope", None): "On"}, ""),
    ],
)
async def test_nothing_to_set(
    mocked_controller, unnamed_bypass, caplog, selects, warning
):
    """Only values that the sensor offers are sent."""
    sensor, update_afero_api = unnamed_bypass
    caplog.clear()
    await mocked_controller.set_state(sensor.id, selects=selects)
    update_afero_api.assert_not_awaited()
    assert warning in caplog.text
    assert bool(caplog.records) is bool(warning)


@pytest.mark.parametrize(
    "reported",
    [
        None,
        {},
        "zz-unknown",
        {"security-sensor-config-v2": None},
        {"security-sensor-config-v2": "zz-unknown"},
        {"security-sensor-config-v2": {"chirpMode": 0}},
        # Not in the list of states at all
        ...,
    ],
)
async def test_panel_does_not_report_the_settings(
    mocked_controller, unnamed_bypass, caplog, reported
):
    """All settings are sent together, so nothing is sent if one is not known."""
    sensor, update_afero_api = unnamed_bypass
    panel = mocked_controller._bridge.get_afero_device(sensor.update_id)
    (config,) = [
        state
        for state in panel.states
        if (state.functionClass, state.functionInstance)
        == ("sensor-config", "sensor-5")
    ]
    if reported is ...:
        panel.states.remove(config)
    else:
        config.value = reported
    await mocked_controller.set_state(sensor.id, selects={("chirpMode", None): "On"})
    update_afero_api.assert_not_awaited()
    assert "the panel does not report its settings" in caplog.text


async def test_settings_changed_in_a_row(mocked_controller, unnamed_bypass):
    """A change starts from the one before it, also when nothing was polled since."""
    sensor, update_afero_api = unnamed_bypass
    for name, selected in (("chirpMode", "On"), ("triggerType", "Home")):
        await mocked_controller.set_state(sensor.id, selects={(name, None): selected})
        await mocked_controller._bridge.async_block_until_done()
    ((_, (state,)), _) = update_afero_api.await_args
    assert state["value"]["security-sensor-config-v2"] == {
        "chirpMode": 1,
        "triggerType": 1,
        "bypassType": 3,
    }


def panel_state(raw: list[dict], function_class: str, sensor: int) -> dict:
    """Return what the panel reports of a sensor."""
    (state,) = [
        state
        for device in raw
        for state in device["state"]["values"]
        if (state["functionClass"], state["functionInstance"])
        == (function_class, f"sensor-{sensor}")
    ]
    return state


def errors(caplog) -> list[str]:
    """Return the errors that were logged."""
    return [rec.getMessage() for rec in caplog.records if rec.levelname == "ERROR"]


@pytest.mark.usefixtures("no_waiting")
@pytest.mark.parametrize(
    ("function_class", "available"), [("sensor-state", False), ("sensor-config", True)]
)
@pytest.mark.parametrize("odd", ["zz-unknown", {}, {"zz-unknown": {}}, {"zz": None}])
async def test_odd_sensor_does_not_freeze_the_others(
    mocked_controller, mocker, caplog, function_class, available, odd
):
    """The panel reports all sensors, and only one of them has to wait."""
    bridge = mocked_controller._bridge
    raw = utils.create_hs_raw_from_dump("security-system.json")
    await poll(bridge, raw)
    odd_sensor, other = sorted(mocked_controller, key=lambda item: item.instance)[:2]
    announced = []
    mocked_controller.subscribe(
        lambda _, item: announced.append((item.instance, item.available)),
        id_filter=odd_sensor.id,
    )
    good = panel_state(raw, function_class, odd_sensor.instance)["value"]
    panel_state(raw, function_class, odd_sensor.instance)["value"] = odd
    ((_, reported),) = panel_state(raw, "sensor-state", other.instance)["value"].items()
    for triggered in (0, 1, 0):
        reported["triggered"] = triggered
        await poll(bridge, raw)
        assert other.binary_sensors["triggered|None"].value is bool(triggered)
        assert odd_sensor.available is available
    assert other.available
    assert announced == [(odd_sensor.instance, available)]
    (error,) = errors(caplog)
    assert error.startswith(
        f"Unable to update {odd_sensor.device_information.name} [{odd_sensor.id}]: "
        f"SecuritySystemError"
    )
    assert function_class in error

    # A change to another sensor stays
    utils.mock_update_api(mocked_controller, mocker)
    assert other.selects[("chirpMode", None)].selected == "Off"
    await mocked_controller.set_state(other.id, selects={("chirpMode", None): "On"})
    await settle(bridge)
    assert other.selects[("chirpMode", None)].selected == "On"

    panel_state(raw, function_class, odd_sensor.instance)["value"] = good
    await poll(bridge, raw)
    assert odd_sensor.available
    assert odd_sensor.id not in mocked_controller._failing


@pytest.mark.usefixtures("no_waiting")
async def test_sensor_is_found_with_an_odd_state(mocked_controller, caplog):
    """It is added when it can be read, as its alerts are not known until then."""
    raw = utils.create_hs_raw_from_dump("security-system.json")
    state = panel_state(raw, "sensor-state", 2)
    good, state["value"] = state["value"], {"security-sensor-state": {"triggered": 0}}
    for _ in range(2):
        await poll(mocked_controller._bridge, raw)
        assert sorted(item.instance for item in mocked_controller) == [1, 4]
    (error,) = errors(caplog)
    assert error.startswith("Unable to load Helms Deep - ")
    state["value"] = good
    await poll(mocked_controller._bridge, raw)
    assert sorted(item.instance for item in mocked_controller) == [1, 2, 4]


@pytest.mark.usefixtures("no_waiting")
async def test_sensor_is_found_with_odd_settings(mocked_controller, caplog):
    """Its alerts work, and the settings are added when they can be read."""
    raw = utils.create_hs_raw_from_dump("security-system.json")
    state = panel_state(raw, "sensor-config", 2)
    good, state["value"] = state["value"], {"security-sensor-config-v2": {}}
    await poll(mocked_controller._bridge, raw)
    (sensor,) = [item for item in mocked_controller if item.instance == 2]
    assert sensor.available
    assert sensor.binary_sensors["triggered|None"].value
    assert sensor.selects == {}
    assert sensor.config_key is None
    await poll(mocked_controller._bridge, raw)
    assert (
        "SecuritySystemError(\"sensor-config: KeyError('chirpMode')\")" in caplog.text
    )
    state["value"] = good
    await poll(mocked_controller._bridge, raw)
    assert {name for name, _ in sensor.selects} == {
        "chirpMode",
        "triggerType",
        "bypassType",
    }
    assert sensor.config_key == "security-sensor-config-v2"
