import pytest

from aioafero import AferoDevice, AferoState, SplitDeviceId, get_afero_device
from aioafero.v1.controllers import event
from aioafero.v1.controllers.device import DeviceController
from aioafero.v1.models.resource import DeviceInformation
from aioafero.v1.models.sensor import AferoBinarySensor, AferoSensor
from tests.v1 import utils
from tests.v1.utils import modify_state

from .test_event import security_system_callback

a21_light = utils.create_devices_from_data("light-a21.json")[0]
zandra_light = utils.create_devices_from_data("fan-ZandraFan.json")[1]
freezer = utils.create_devices_from_data("freezer.json")[0]
door_lock = utils.create_devices_from_data("door-lock-TBD.json")[0]


@pytest.fixture
def mocked_controller(mocked_bridge, mocker):
    mocker.patch("time.time", return_value=12345)
    return mocked_bridge.devices


@pytest.fixture
def security_system_devices():
    data = utils.get_raw_dump("security-system-raw.json")
    devices = [get_afero_device(dev) for dev in data]
    assert len(devices) == 2
    multi_devs = []
    for dev in devices:
        multi_devs.extend(security_system_callback(dev).split_devices)
    devices.extend(multi_devs)
    assert len(devices) == 5
    return devices


@pytest.mark.asyncio
async def test_initialize_not_needed(mocked_controller):
    await mocked_controller.initialize()
    await mocked_controller.initialize()


@pytest.mark.asyncio
async def test_initialize_a21(mocked_controller):
    await mocked_controller.initialize_elem(a21_light)
    assert len(mocked_controller.items) == 1
    dev = mocked_controller.items[0]
    assert dev.id == a21_light.id
    assert dev.available is True
    assert dev.device_information == DeviceInformation(
        device_class=a21_light.device_class,
        default_image=a21_light.default_image,
        default_name=a21_light.default_name,
        manufacturer=a21_light.manufacturerName,
        model=a21_light.model,
        name=a21_light.friendly_name,
        parent_id=a21_light.device_id,
        wifi_mac="b31d2f3f-86f6-4e7e-b91b-4fbc161d410d",
        ble_mac="9c70c759-1d54-4f61-a067-bb4294bef7ae",
        functions=a21_light.functions,
        children=a21_light.children,
    )
    assert dev.sensors == {
        "wifi-rssi": AferoSensor(
            id="wifi-rssi",
            owner="dd883754-e9f2-4c48-b755-09bf6ce776be",
            value=-50,
            instance=None,
            unit="dB",
        )
    }
    assert dev.binary_sensors == {}


@pytest.mark.asyncio
async def test_initialize_door_lock(mocked_controller):
    await mocked_controller.initialize_elem(door_lock)
    assert len(mocked_controller.items) == 1
    dev = mocked_controller.items[0]
    assert dev.id == door_lock.id
    assert dev.available is True
    assert dev.device_information == DeviceInformation(
        device_class=door_lock.device_class,
        default_image=door_lock.default_image,
        default_name=door_lock.default_name,
        manufacturer=door_lock.manufacturerName,
        model=door_lock.model,
        name=door_lock.friendly_name,
        parent_id=door_lock.device_id,
        wifi_mac="6f6882f2-b35f-451f-bab1-4feafe33dbb3",
        ble_mac="1392f7cb-e23a-470e-b803-6be2e48ce5c0",
        functions=door_lock.functions,
        children=door_lock.children,
    )
    assert dev.sensors == {
        "battery-level": AferoSensor(
            id="battery-level",
            owner="698e8a63-e8cb-4335-ba6b-83ca69d378f2",
            value=80,
            unit="%",
            instance=None,
        ),
    }
    assert dev.binary_sensors == {}


@pytest.mark.asyncio
async def test_initialize_binary_sensors(mocked_controller):
    await mocked_controller.initialize_elem(freezer)
    assert len(mocked_controller.items) == 1
    dev = mocked_controller.items[0]
    assert dev.id == freezer.id
    assert dev.available is True
    assert dev.device_information == DeviceInformation(
        device_class=freezer.device_class,
        default_image=freezer.default_image,
        default_name=freezer.default_name,
        manufacturer=freezer.manufacturerName,
        model=freezer.model,
        name=freezer.friendly_name,
        parent_id=freezer.device_id,
        wifi_mac="351cccd0-87ff-41b3-b18c-568cf781d56d",
        ble_mac="c2e189e8-c80c-4948-9492-14ac390f480d",
        functions=freezer.functions,
        children=freezer.children,
    )
    assert dev.sensors == {
        "wifi-rssi": AferoSensor(
            id="wifi-rssi",
            owner="eacfca4b-4f4b-4ee2-aa64-e1052fa9cea7",
            value=-71,
            instance=None,
            unit="dB",
        )
    }
    assert dev.binary_sensors == {
        "error|freezer-high-temperature-alert": AferoBinarySensor(
            id="error|freezer-high-temperature-alert",
            owner="eacfca4b-4f4b-4ee2-aa64-e1052fa9cea7",
            current_value="normal",
            _error="alerting",
            instance="freezer-high-temperature-alert",
        ),
        "error|fridge-high-temperature-alert": AferoBinarySensor(
            id="error|fridge-high-temperature-alert",
            owner="eacfca4b-4f4b-4ee2-aa64-e1052fa9cea7",
            current_value="alerting",
            _error="alerting",
            instance="fridge-high-temperature-alert",
        ),
        "error|mcu-communication-failure": AferoBinarySensor(
            id="error|mcu-communication-failure",
            owner="eacfca4b-4f4b-4ee2-aa64-e1052fa9cea7",
            current_value="normal",
            _error="alerting",
            instance="mcu-communication-failure",
        ),
        "error|temperature-sensor-failure": AferoBinarySensor(
            id="error|temperature-sensor-failure",
            owner="eacfca4b-4f4b-4ee2-aa64-e1052fa9cea7",
            current_value="normal",
            _error="alerting",
            instance="temperature-sensor-failure",
        ),
    }


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        (
            "hs_data.json",
            [
                "82a71f6f-3689-424c-9f12-db0552b2726f",
                "14ff1a25-c945-4827-bfa2-e292297d27c3",
                "3624a09a-ba5e-4f27-846a-916a0527dd5b",
                "5e87cd46-4b4e-4ac0-9a13-f65ab9546001",
            ],
        ),
        (
            "water-timer.json",
            [
                "86114564-7acd-4542-9be9-8fd798a22b06",
            ],
        ),
    ],
)
def test_get_filtered_devices(filename, expected, mocked_controller):
    data = utils.create_devices_from_data(filename)
    res = mocked_controller.get_filtered_devices(data)
    actual_devs = [x.device_id for x in res]
    assert len(actual_devs) == len(expected)
    for key in expected:
        assert key in actual_devs


def test_get_filtered_devices_security_system(
    mocked_controller, security_system_devices
):
    assert len(mocked_controller.get_filtered_devices(security_system_devices)) == 5
    assert security_system_devices[0].friendly_name == "Main Keypad"
    assert security_system_devices[1].friendly_name == "Helms Deep"
    assert security_system_devices[2].friendly_name == "Helms Deep - Sensor 1"
    assert security_system_devices[3].friendly_name == "Helms Deep - Sensor 2"
    assert security_system_devices[4].friendly_name == "Helms Deep - Sensor 4"


@pytest.mark.asyncio
async def test__process_polled_devices(
    mocked_controller, security_system_devices, mocker
):
    evt = event.AferoEvent(
        type=event.EventType.POLLED_DEVICES, polled_devices=security_system_devices
    )
    await mocked_controller._process_polled_devices(evt["type"], evt)
    assert len(mocked_controller.items) == 5


@pytest.mark.asyncio
async def test_update_elem_sensor(mocked_controller):
    await mocked_controller.initialize_elem(a21_light)
    assert len(mocked_controller.items) == 1
    dev = mocked_controller.items[0]
    assert dev.id == a21_light.id
    dev_update: utils.AferoDevice = utils.create_devices_from_data("light-a21.json")[0]
    unavail = AferoState(
        functionClass="available",
        value=False,
    )
    utils.modify_state(dev_update, unavail)
    rssi = AferoState(
        functionClass="wifi-rssi",
        value="40db",
    )
    utils.modify_state(dev_update, rssi)
    updates = await mocked_controller.update_elem(dev_update)
    assert dev.available is False
    assert dev.sensors["wifi-rssi"].value == 40
    assert updates == {"available", "sensor-wifi-rssi"}


@pytest.mark.asyncio
async def test_update_elem_binary_sensor(mocked_controller):
    await mocked_controller.initialize_elem(freezer)
    assert len(mocked_controller.items) == 1
    dev = mocked_controller.items[0]
    assert dev.id == freezer.id
    dev_update: utils.AferoDevice = utils.create_devices_from_data("freezer.json")[0]
    temp_sensor_failure = AferoState(
        functionClass="error",
        functionInstance="temperature-sensor-failure",
        value="alerting",
    )
    utils.modify_state(dev_update, temp_sensor_failure)
    updates = await mocked_controller.update_elem(dev_update)
    assert dev.binary_sensors["error|temperature-sensor-failure"].value is True
    assert updates == {"binary-error|temperature-sensor-failure"}


@pytest.mark.asyncio
async def test_update_lifecycle(bridge, caplog):
    caplog.set_level(0)
    polled_devices = utils.create_devices_from_data("freezer.json")
    # Simulate a new poll with a new device
    polled_devices_event = event.AferoEvent(
        type=event.EventType.POLLED_DEVICES,
        polled_devices=polled_devices,
    )
    bridge.events.emit(polled_devices_event["type"], polled_devices_event)
    await bridge.async_block_until_done()
    assert len(bridge.devices.items) == 1
    assert bridge.devices._known_parents == {
        "596c120d-4e0d-4e33-ae9a-6330dcf2cbb5": "eacfca4b-4f4b-4ee2-aa64-e1052fa9cea7"
    }
    assert (
        "Initializing friendly-device-0 [eacfca4b-4f4b-4ee2-aa64-e1052fa9cea7] as a Device"
        in caplog.text
    )
    dev = bridge.devices["eacfca4b-4f4b-4ee2-aa64-e1052fa9cea7"]
    assert dev.available
    assert dev.sensors["wifi-rssi"].value == -71
    assert dev.binary_sensors["error|temperature-sensor-failure"].value is False
    # Simulate an update
    modify_state(
        polled_devices[0],
        AferoState(
            functionClass="available",
            functionInstance=None,
            value=False,
        ),
    )
    modify_state(
        polled_devices[0],
        AferoState(
            functionClass="wifi-rssi",
            functionInstance=None,
            value=-42,
        ),
    )
    modify_state(
        polled_devices[0],
        AferoState(
            functionClass="error",
            functionInstance="temperature-sensor-failure",
            value="alerting",
        ),
    )
    polled_devices_event = event.AferoEvent(
        type=event.EventType.POLLED_DEVICES,
        polled_devices=polled_devices,
    )
    bridge.events.emit(polled_devices_event["type"], polled_devices_event)
    await bridge.async_block_until_done()
    assert len(bridge.devices.items) == 1
    assert bridge.devices._known_parents == {
        "596c120d-4e0d-4e33-ae9a-6330dcf2cbb5": "eacfca4b-4f4b-4ee2-aa64-e1052fa9cea7"
    }
    dev = bridge.devices["eacfca4b-4f4b-4ee2-aa64-e1052fa9cea7"]
    assert not dev.available
    assert dev.sensors["wifi-rssi"].value == -42
    assert dev.binary_sensors["error|temperature-sensor-failure"].current_value
    # Simulate removal
    polled_devices_event = event.AferoEvent(
        type=event.EventType.POLLED_DEVICES,
        polled_devices=[],
    )
    bridge.events.emit(polled_devices_event["type"], polled_devices_event)
    await bridge.async_block_until_done()
    assert (
        "Device 596c120d-4e0d-4e33-ae9a-6330dcf2cbb5 was not polled. Removing"
        in caplog.text
    )
    assert len(bridge.devices.items) == 0
    assert bridge.devices._known_parents == {}


@pytest.mark.asyncio
async def test__process_update_response(mocked_controller, mocker):
    bridge = mocked_controller._bridge
    await bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(a21_light)]
    )
    await bridge.async_block_until_done()
    handle_event = mocker.patch.object(
        mocked_controller, "_handle_event", return_value=None
    )
    dev = utils.create_devices_from_data("light-a21.json")[0]
    await mocked_controller._process_update_response(
        event.EventType.RESOURCE_UPDATE_RESPONSE,
        event.AferoEvent(
            type=event.EventType.RESOURCE_UPDATE_RESPONSE,
            device=dev,
        ),
    )
    handle_event.assert_called_once()
    handle_event.reset_mock()
    dev.device_id = "beans"
    await mocked_controller._process_update_response(
        event.EventType.RESOURCE_UPDATE_RESPONSE,
        event.AferoEvent(
            type=event.EventType.RESOURCE_UPDATE_RESPONSE,
            device=dev,
        ),
    )
    handle_event.assert_not_called()


def test_instanced_known_devs(mocked_bridge):
    """Test that there is no overlap between sensor and binary_sensor IDs."""
    c1 = DeviceController(mocked_bridge)
    c2 = DeviceController(mocked_bridge)
    assert id(c1._known_parents) != id(c2._known_parents)


@pytest.mark.asyncio
async def test_process_resource_lifecycle_add_and_delete(mocked_controller):
    # Direct ADDED (e.g. Conclave invalidate) should track the parent.
    await mocked_controller._process_resource_lifecycle(
        event.EventType.RESOURCE_ADDED,
        event.AferoEvent(
            type=event.EventType.RESOURCE_ADDED,
            device_id=a21_light.id,
            device=a21_light,
        ),
    )
    assert a21_light.device_id in mocked_controller._known_parents
    assert a21_light.id in mocked_controller

    await mocked_controller._process_resource_lifecycle(
        event.EventType.RESOURCE_ADDED,
        event.AferoEvent(
            type=event.EventType.RESOURCE_ADDED,
            device_id=a21_light.id,
            device=a21_light,
        ),
    )
    assert a21_light.id in mocked_controller

    await mocked_controller._process_resource_lifecycle(
        event.EventType.RESOURCE_DELETED,
        event.AferoEvent(
            type=event.EventType.RESOURCE_DELETED,
            device_id=a21_light.id,
        ),
    )
    assert a21_light.device_id not in mocked_controller._known_parents
    assert a21_light.id not in mocked_controller


@pytest.mark.asyncio
async def test_process_resource_lifecycle_delete_item_without_known_parent(
    mocked_controller,
):
    await mocked_controller._process_resource_lifecycle(
        event.EventType.RESOURCE_ADDED,
        event.AferoEvent(
            type=event.EventType.RESOURCE_ADDED,
            device_id=a21_light.id,
            device=a21_light,
        ),
    )
    mocked_controller._known_parents.clear()
    await mocked_controller._process_resource_lifecycle(
        event.EventType.RESOURCE_DELETED,
        event.AferoEvent(
            type=event.EventType.RESOURCE_DELETED,
            device_id=a21_light.id,
        ),
    )
    assert a21_light.id not in mocked_controller


@pytest.mark.asyncio
async def test_process_resource_lifecycle_none_and_missing(mocked_controller):
    await mocked_controller._process_resource_lifecycle(
        event.EventType.RESOURCE_ADDED, None
    )
    await mocked_controller._process_resource_lifecycle(
        event.EventType.RESOURCE_ADDED,
        event.AferoEvent(type=event.EventType.RESOURCE_ADDED, device_id="x"),
    )
    await mocked_controller._process_resource_lifecycle(
        event.EventType.RESOURCE_DELETED,
        event.AferoEvent(type=event.EventType.RESOURCE_DELETED, device_id=""),
    )


@pytest.mark.asyncio
async def test_process_resource_lifecycle_add_skips_non_parent(
    mocked_controller, mocker
):
    mocker.patch.object(mocked_controller, "get_filtered_devices", return_value=[])
    await mocked_controller._process_resource_lifecycle(
        event.EventType.RESOURCE_ADDED,
        event.AferoEvent(
            type=event.EventType.RESOURCE_ADDED,
            device_id=a21_light.id,
            device=a21_light,
        ),
    )
    assert a21_light.id not in mocked_controller


@pytest.mark.asyncio
async def test_process_resource_lifecycle_add_skips_split_clone(mocked_controller):
    """Conclave inventory must not key ``_known_parents`` to a split clone id."""
    clone = AferoDevice(
        id=f"{a21_light.id}-light-trim",
        device_id=a21_light.device_id,
        model=a21_light.model,
        device_class="light",
        default_name=a21_light.default_name,
        default_image=a21_light.default_image,
        friendly_name="Trim",
        functions=a21_light.functions,
        states=[],
        split=SplitDeviceId(a21_light.id, "light", "trim"),
    )
    await mocked_controller._process_resource_lifecycle(
        event.EventType.RESOURCE_ADDED,
        event.AferoEvent(
            type=event.EventType.RESOURCE_ADDED,
            device_id=clone.id,
            device=clone,
        ),
    )
    assert clone.device_id not in mocked_controller._known_parents
    assert clone.id not in mocked_controller

    await mocked_controller._process_resource_lifecycle(
        event.EventType.RESOURCE_ADDED,
        event.AferoEvent(
            type=event.EventType.RESOURCE_ADDED,
            device_id=a21_light.id,
            device=a21_light,
        ),
    )
    assert mocked_controller._known_parents[a21_light.device_id] == a21_light.id
    assert a21_light.id in mocked_controller


@pytest.mark.asyncio
async def test_process_resource_lifecycle_delete_skips_unrelated_parent(
    mocked_controller,
):
    await mocked_controller._process_resource_lifecycle(
        event.EventType.RESOURCE_ADDED,
        event.AferoEvent(
            type=event.EventType.RESOURCE_ADDED,
            device_id=a21_light.id,
            device=a21_light,
        ),
    )
    await mocked_controller._process_resource_lifecycle(
        event.EventType.RESOURCE_DELETED,
        event.AferoEvent(
            type=event.EventType.RESOURCE_DELETED,
            device_id="not-this-device",
        ),
    )
    assert a21_light.id in mocked_controller
    assert a21_light.device_id in mocked_controller._known_parents


async def test_states_missing_at_discovery(mocked_controller):
    """What shows up later is added to the device."""
    bridge = mocked_controller._bridge
    raw = utils.create_hs_raw_from_dump("light-a21.json")
    complete = raw[0]["state"]["values"]
    raw[0]["state"]["values"] = [
        state
        for state in complete
        if state["functionClass"] not in ("wifi-rssi", "wifi-mac-address")
    ]
    await bridge.events.generate_events_from_data(raw)
    await bridge.async_block_until_done()
    (device,) = mocked_controller
    assert "wifi-rssi" not in device.sensors
    assert device.device_information.wifi_mac is None
    raw[0]["state"]["values"] = complete
    await bridge.events.generate_events_from_data(raw)
    await bridge.async_block_until_done()
    assert device.sensors["wifi-rssi"].value == -50
    assert device.device_information.wifi_mac == "b31d2f3f-86f6-4e7e-b91b-4fbc161d410d"
