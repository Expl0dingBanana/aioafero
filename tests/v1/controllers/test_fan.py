"""Test FanController"""

import pytest

from aioafero.device import AferoState
from aioafero.v1.conclave.events import translate_attr_change
from aioafero.v1.controllers import event
from aioafero.v1.controllers.fan import features
from tests.v1 import utils

zandra_fan = utils.create_devices_from_data("fan-ZandraFan.json")[0]


@pytest.fixture
def mocked_controller(mocked_bridge, mocker):
    mocker.patch("time.time", return_value=12345)
    return mocked_bridge.fans


@pytest.mark.asyncio
async def test_initialize_zandra(mocked_controller):
    await mocked_controller._bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(zandra_fan)]
    )
    await mocked_controller._bridge.async_block_until_done()
    assert len(mocked_controller.items) == 1
    dev = mocked_controller.items[0]
    assert dev.id == "066c0e38-c49b-4f60-b805-486dc07cab74"
    assert dev.on == features.OnFeature(
        on=True,
        function_class="power",
        function_instance="fan-power",
    )
    assert dev.speed == features.SpeedFeature(
        function_class="fan-speed",
        function_instance="fan-speed",
        speed=50,
        speeds=[
            "fan-speed-6-016",
            "fan-speed-6-033",
            "fan-speed-6-050",
            "fan-speed-6-066",
            "fan-speed-6-083",
            "fan-speed-6-100",
        ],
    )
    assert dev.direction == features.DirectionFeature(
        forward=False,
        function_class="fan-reverse",
        function_instance="fan-reverse",
    )
    assert dev.device_information.model == "Zandra"


@pytest.mark.asyncio
async def test_turn_on(mocked_controller, mocker):
    await mocked_controller._bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(zandra_fan)]
    )
    await mocked_controller._bridge.async_block_until_done()
    assert len(mocked_controller.items) == 1
    dev = mocked_controller.items[0]
    dev.on.on = False
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.turn_on(zandra_fan.id)
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        zandra_fan.id,
        [
            {
                "functionClass": "power",
                "functionInstance": "fan-power",
                "value": "on",
                "lastUpdateTime": mocker.ANY,
            }
        ],
    )
    assert dev.on.on is True


@pytest.mark.asyncio
async def test_turn_off(mocked_controller, mocker):
    await mocked_controller._bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(zandra_fan)]
    )
    await mocked_controller._bridge.async_block_until_done()
    assert len(mocked_controller.items) == 1
    dev = mocked_controller.items[0]
    dev.on.on = True
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.turn_off(zandra_fan.id)
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        zandra_fan.id,
        [
            {
                "functionClass": "power",
                "functionInstance": "fan-power",
                "value": "off",
                "lastUpdateTime": mocker.ANY,
            }
        ],
    )
    assert dev.on.on is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "speed",
    [
        # Speed of 0 should turn off
        (0),
        # Exact value
        (16),
    ],
)
async def test_set_speed(speed, mocked_controller, mocker):
    await mocked_controller._bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(zandra_fan)]
    )
    await mocked_controller._bridge.async_block_until_done()
    assert len(mocked_controller.items) == 1
    dev = mocked_controller.items[0]
    if speed:
        dev.on.on = False
    else:
        dev.on.on = True
    dev.speed.speed = "fan-speed-6-100"
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_speed(zandra_fan.id, speed)
    await mocked_controller._bridge.async_block_until_done()
    if not speed:
        update_afero_api.assert_awaited_once_with(
            zandra_fan.id,
            [
                {
                    "functionClass": "power",
                    "functionInstance": "fan-power",
                    "value": "off",
                    "lastUpdateTime": mocker.ANY,
                }
            ],
        )
        assert dev.on.on is False
    else:
        update_afero_api.assert_awaited_once_with(
            zandra_fan.id,
            [
                {
                    "functionClass": "power",
                    "functionInstance": "fan-power",
                    "value": "on",
                    "lastUpdateTime": mocker.ANY,
                },
                {
                    "functionClass": "fan-speed",
                    "functionInstance": "fan-speed",
                    "value": "fan-speed-6-016",
                    "lastUpdateTime": mocker.ANY,
                },
            ],
        )
        assert dev.on.on is True
        assert dev.speed.speed == speed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "on",
    [True, False],
)
@pytest.mark.parametrize(
    "forward",
    [
        (True),
        (False),
    ],
)
async def test_set_direction(on, forward, mocked_controller, mocker):
    await mocked_controller._bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(zandra_fan)]
    )
    await mocked_controller._bridge.async_block_until_done()
    assert len(mocked_controller.items) == 1
    dev = mocked_controller.items[0]
    dev.on.on = on
    dev.direction.forward = not forward
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_direction(zandra_fan.id, forward)
    await mocked_controller._bridge.async_block_until_done()
    if on:
        update_afero_api.assert_awaited_once_with(
            zandra_fan.id,
            [
                {
                    "functionClass": "fan-reverse",
                    "functionInstance": "fan-reverse",
                    "value": "forward" if forward else "reverse",
                    "lastUpdateTime": mocker.ANY,
                }
            ],
        )
        assert dev.direction.forward is forward
    else:
        update_afero_api.assert_not_awaited()
        assert dev.direction.forward is not forward


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "on",
    [
        True,
        False,
    ],
)
@pytest.mark.parametrize(
    "preset",
    [
        (True),
        (False),
    ],
)
async def test_set_preset(on, preset, mocked_controller, mocker):
    await mocked_controller._bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(zandra_fan)]
    )
    await mocked_controller._bridge.async_block_until_done()
    assert len(mocked_controller.items) == 1
    dev = mocked_controller.items[0]
    dev.on.on = on
    dev.preset.enabled = not preset
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_preset(zandra_fan.id, preset)
    await mocked_controller._bridge.async_block_until_done()
    if on:
        update_afero_api.assert_awaited_once_with(
            zandra_fan.id,
            [
                {
                    "functionClass": "toggle",
                    "functionInstance": "comfort-breeze",
                    "value": "enabled" if preset else "disabled",
                    "lastUpdateTime": mocker.ANY,
                }
            ],
        )
    else:
        update_afero_api.assert_awaited_once_with(
            zandra_fan.id,
            [
                {
                    "functionClass": "power",
                    "functionInstance": "fan-power",
                    "value": "on",
                    "lastUpdateTime": mocker.ANY,
                },
                {
                    "functionClass": "toggle",
                    "functionInstance": "comfort-breeze",
                    "value": "enabled" if preset else "disabled",
                    "lastUpdateTime": mocker.ANY,
                },
            ],
        )
    assert dev.preset.enabled is preset


@pytest.mark.asyncio
async def test_update_elem(mocked_controller):
    await mocked_controller._bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(zandra_fan)]
    )
    await mocked_controller._bridge.async_block_until_done()
    assert len(mocked_controller.items) == 1
    dev_update = utils.create_devices_from_data("fan-ZandraFan.json")[0]
    new_states = [
        AferoState(
            functionClass="toggle",
            value="disabled",
            lastUpdateTime=0,
            functionInstance="comfort-breeze",
        ),
        AferoState(
            functionClass="fan-speed",
            value="fan-speed-6-016",
            lastUpdateTime=0,
            functionInstance="fan-speed",
        ),
        AferoState(
            functionClass="fan-reverse",
            value="forward",
            lastUpdateTime=0,
            functionInstance="fan-reverse",
        ),
        AferoState(
            functionClass="power",
            value="off",
            lastUpdateTime=0,
            functionInstance="fan-power",
        ),
        AferoState(
            functionClass="toggle",
            value="disabled",
            lastUpdateTime=0,
            functionInstance="comfort-breeze",
        ),
        AferoState(
            functionClass="available",
            value=False,
            lastUpdateTime=0,
            functionInstance=None,
        ),
    ]
    for state in new_states:
        utils.modify_state(dev_update, state)
    updates = await mocked_controller.update_elem(dev_update)
    dev = mocked_controller.items[0]
    assert dev.preset.enabled is False
    assert dev.speed.speed == 16
    assert dev.direction.forward is True
    assert dev.on.on is False
    assert dev.available is False
    assert updates == {"speed", "direction", "on", "preset", "available"}


@pytest.mark.asyncio
async def test_update_elem_no_updates(mocked_controller):
    await mocked_controller._bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(zandra_fan)]
    )
    await mocked_controller._bridge.async_block_until_done()
    assert len(mocked_controller.items) == 1
    updates = await mocked_controller.update_elem(zandra_fan)
    assert updates == set()


# @TODO - Create tests for BaseResourcesController
@pytest.mark.asyncio
async def test_update(mocked_controller, mocker):
    await mocked_controller._bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(zandra_fan)]
    )
    await mocked_controller._bridge.async_block_until_done()
    assert len(mocked_controller.items) == 1
    dev = mocked_controller.items[0]
    assert dev.on.on is True
    manual_update = [
        {
            "functionClass": "power",
            "value": "off",
            "functionInstance": "fan-power",
        }
    ]
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.update(zandra_fan.id, states=manual_update)
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        zandra_fan.id,
        [
            {
                "functionClass": "power",
                "functionInstance": "fan-power",
                "value": "off",
                "lastUpdateTime": mocker.ANY,
            }
        ],
    )
    assert dev.on.on is False


@pytest.mark.asyncio
async def test_set_state_empty(mocked_controller, mocker):
    await mocked_controller.initialize_elem(zandra_fan)
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_state(zandra_fan.id)
    update_afero_api.assert_not_awaited()


@pytest.mark.asyncio
async def test_fan_emitting(bridge):
    dev_update = utils.create_devices_from_data("fan-ZandraFan.json")[0]
    add_event = {
        "type": "add",
        "device_id": dev_update.id,
        "device": dev_update,
    }
    # Simulate a poll
    bridge.events.emit(event.EventType.RESOURCE_ADDED, add_event)
    await bridge.async_block_until_done()
    assert len(bridge.fans._items) == 1
    # Simulate an update
    utils.modify_state(
        dev_update,
        AferoState(
            functionClass="available",
            functionInstance=None,
            value=False,
        ),
    )
    update_event = {
        "type": "update",
        "device_id": dev_update.id,
        "device": dev_update,
    }
    bridge.events.emit(event.EventType.RESOURCE_UPDATED, update_event)
    await bridge.async_block_until_done()
    assert len(bridge.fans._items) == 1
    assert not bridge.fans._items[dev_update.id].available


def _zandra_with_timer_class(function_class: str):
    """Zandra fan with its timer relabelled to ``function_class``.

    Ceiling fans report the same 0-1440 minute timer as either
    ``timer/fan-power`` or ``power-off-timer/fan-power`` depending on model.
    """
    dev = utils.create_devices_from_data("fan-ZandraFan.json")[0]
    for func in dev.functions:
        if func["functionClass"] == "timer":
            func["functionClass"] = function_class
    dev.states = [
        AferoState(
            functionClass=function_class,
            value=state.value,
            lastUpdateTime=state.lastUpdateTime,
            functionInstance=state.functionInstance,
        )
        if state.functionClass == "timer"
        else state
        for state in dev.states
    ]
    return dev


@pytest.mark.asyncio
@pytest.mark.parametrize("function_class", ["timer", "power-off-timer"])
async def test_initialize_timer_number(function_class, mocked_controller):
    await mocked_controller._bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(_zandra_with_timer_class(function_class))]
    )
    await mocked_controller._bridge.async_block_until_done()
    dev = mocked_controller.items[0]
    assert dev.numbers == {
        (function_class, "fan-power"): features.NumbersFeature(
            function_class=function_class,
            function_instance="fan-power",
            value=0,
            min=0,
            max=1440,
            step=1,
            name="Timer",
            unit="minutes",
        )
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("function_class", ["timer", "power-off-timer"])
async def test_update_elem_timer(function_class, mocked_controller):
    await mocked_controller._bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(_zandra_with_timer_class(function_class))]
    )
    await mocked_controller._bridge.async_block_until_done()
    key = (function_class, "fan-power")
    dev_update = _zandra_with_timer_class(function_class)
    utils.modify_state(
        dev_update,
        AferoState(
            functionClass=function_class,
            value=30,
            lastUpdateTime=0,
            functionInstance="fan-power",
        ),
    )
    updates = await mocked_controller.update_elem(dev_update)
    assert mocked_controller.items[0].numbers[key].value == 30
    assert updates == {f"number-{key}"}
    # The same value again is not a change
    assert await mocked_controller.update_elem(dev_update) == set()


@pytest.mark.asyncio
@pytest.mark.parametrize("function_class", ["timer", "power-off-timer"])
async def test_update_elem_timer_conclave_push(function_class, mocked_controller):
    """A Conclave timer push reaches the controller as the int REST would store.

    Guards the Conclave numeric coercion: if "120" got through as text, every
    repeat push would be reported as a change.
    """
    await mocked_controller._bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(_zandra_with_timer_class(function_class))]
    )
    await mocked_controller._bridge.async_block_until_done()
    key = (function_class, "fan-power")
    dev_update = _zandra_with_timer_class(function_class)
    # Attribute 50 is the timer in the Zandra semantics
    state = translate_attr_change(dev_update, {"id": 50, "value": "120"})
    assert state.functionClass == function_class
    assert state.value == 120
    utils.modify_state(dev_update, state)
    assert await mocked_controller.update_elem(dev_update) == {f"number-{key}"}
    number = mocked_controller.items[0].numbers[key]
    assert number.value == 120
    assert isinstance(number.value, int)
    assert await mocked_controller.update_elem(dev_update) == set()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "value",
    [
        45,
        # Home Assistant's NumberEntity passes floats; send whole minutes as int
        45.0,
    ],
)
@pytest.mark.parametrize("function_class", ["timer", "power-off-timer"])
async def test_set_state_timer(function_class, value, mocked_controller, mocker):
    fan = _zandra_with_timer_class(function_class)
    await mocked_controller._bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(fan)]
    )
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_state(
        zandra_fan.id,
        numbers={(function_class, "fan-power"): value, ("invalid", "state"): 5},
    )
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        zandra_fan.id,
        [
            {
                "functionClass": function_class,
                "functionInstance": "fan-power",
                "value": 45,
                "lastUpdateTime": mocker.ANY,
            }
        ],
    )
    sent = update_afero_api.await_args.args[1][0]["value"]
    assert type(sent) is int
    assert mocked_controller.items[0].numbers[(function_class, "fan-power")].value == 45


@pytest.mark.asyncio
async def test_discovered_with_speed_zero(mocked_bridge):
    """A stopped fan has a speed of zero, and is not left out."""
    device = next(
        dev
        for dev in utils.create_devices_from_data("fan-ZandraFan.json")
        if dev.device_class == "fan"
    )
    utils.modify_state(
        device,
        AferoState(
            functionClass="fan-speed",
            functionInstance="fan-speed",
            value="fan-speed-6-000",
        ),
    )
    await mocked_bridge.generate_devices_from_data([device])
    (fan,) = mocked_bridge.fans
    assert fan.speed.speed == 0
