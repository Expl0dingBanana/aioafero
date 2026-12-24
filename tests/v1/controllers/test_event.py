import asyncio
import contextlib
import copy
from datetime import UTC, datetime, timedelta
import logging
from unittest.mock import AsyncMock

from aiohttp.web_exceptions import HTTPForbidden, HTTPTooManyRequests
import pytest

from aioafero import InvalidAuth
from aioafero.device import AferoDevice, AferoState, SplitDeviceId
from aioafero.v1.controllers import (
    event,
    exhaust_fan,
    light,
    portable_ac,
    security_system,
)
from aioafero.v1.models.resource import ResourceTypes
from aioafero.v1.v1_const import VERSION_POLL_INTERVAL_SECONDS
from tests.v1 import dump_tools, utils

a21_light = utils.create_devices_from_data("light-a21.json")[0]
switch = utils.create_devices_from_data("switch-HPDA311CWB.json")[0]


def test_callback_response_has_immutable_empty_default():
    response = event.CallbackResponse()

    assert response.split_devices == ()
    assert response.remove_original is False


@pytest.mark.asyncio
async def test_properties(bridge):
    stream = bridge.events
    assert len(stream._scheduled_tasks) == 3
    stream._status = event.EventStreamStatus.CONNECTING
    assert stream.connected is False
    assert stream.status == event.EventStreamStatus.CONNECTING
    stream._status = event.EventStreamStatus.CONNECTED
    assert stream.connected is True
    stream.polling_interval = 1
    assert stream._polling_interval == 1
    assert stream.polling_interval == 1
    assert stream.registered_multiple_devices == {
        "exhaust-fan": exhaust_fan.exhaust_fan_callback,
        "light": light.light_callback,
        "portable-air-conditioner": portable_ac.portable_ac_callback,
        "security-system-sensor": security_system.security_system_callback,
    }
    stream._version_poll_time = None
    assert stream.poll_version is True
    assert stream.poll_version is False
    stream._version_poll_time = datetime.now(UTC) - timedelta(
        seconds=VERSION_POLL_INTERVAL_SECONDS
    )
    assert stream.poll_version is True
    stream._version_poll_time = datetime.now(UTC) - timedelta(
        seconds=VERSION_POLL_INTERVAL_SECONDS
    )
    stream._version_poll_enabled = False
    assert stream.poll_version is False


@pytest.mark.asyncio
async def test_initialize(bridge):
    stream = bridge.events
    assert len(stream._scheduled_tasks) == 3
    await stream.initialize()
    assert len(stream._scheduled_tasks) == 3


@pytest.mark.asyncio
async def test_stop(bridge):
    stream = bridge.events
    await stream.stop()
    assert len(stream._scheduled_tasks) == 0


@pytest.mark.asyncio
async def test_stop_awaits_cancelled_tasks(bridge):
    """stop() must await cancelled loops so HTTP work cannot outlive close()."""
    stream = bridge.events
    started = asyncio.Event()
    finished = asyncio.Event()

    async def hang():
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            finished.set()

    task = asyncio.create_task(hang())
    stream._scheduled_tasks = [task]
    await started.wait()
    await stream.stop()
    assert stream._scheduled_tasks == []
    assert task.done()
    assert finished.is_set()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("call", "event_filter", "resource_filter", "expected"),
    [
        (min, None, None, (min, None, None)),
        (
            min,
            event.EventType.RESOURCE_UPDATED,
            max,
            (min, (event.EventType.RESOURCE_UPDATED,), (max,)),
        ),
        (
            min,
            (event.EventType.RESOURCE_UPDATED, event.EventType.RESOURCE_DELETED),
            max,
            (
                min,
                (event.EventType.RESOURCE_UPDATED, event.EventType.RESOURCE_DELETED),
                (max,),
            ),
        ),
    ],
)
async def test_subscribe(
    call, event_filter, resource_filter, expected, mocked_bridge_req
):
    events = mocked_bridge_req.events
    unsub = events.subscribe(call, event_filter, resource_filter)
    assert callable(unsub)
    assert len(events._subscribers) == 1
    assert events._subscribers[0] == expected
    unsub()
    assert len(events._subscribers) == 0


@pytest.mark.asyncio
async def test_event_discovery_dev_add(bridge, mocker):
    stream = bridge.events
    stream._subscribers = []
    await stream.stop()

    light_raw = utils.get_raw_dump("light-a21-raw.json")

    mocker.patch.object(
        bridge, "fetch_discovery_data", AsyncMock(return_value=light_raw)
    )
    await stream.initialize_discovery()
    max_retry = 10
    retry = 0
    while True:
        if retry >= max_retry:
            raise AssertionError("Item never added")
        if stream._event_queue.qsize() == 0:
            retry += 1
            await asyncio.sleep(0.1)
        else:
            break
    await stream._bridge.async_block_until_done()
    assert stream._event_queue.qsize() != 0
    polled_data = await stream._event_queue.get()
    assert polled_data["type"] == event.EventType.POLLED_DATA
    polled_devices = await stream._event_queue.get()
    assert polled_devices["type"] == event.EventType.POLLED_DEVICES
    assert len(polled_devices["polled_devices"]) == 1
    event_to_process = await stream._event_queue.get()
    assert event_to_process == {
        "type": event.EventType.RESOURCE_ADDED,
        "device_id": a21_light.id,
        "device": a21_light,
        "force_forward": False,
    }


@pytest.mark.asyncio
async def test_add_job(bridge, mocker):
    stream = bridge.events
    await stream.stop()
    stream.add_job(None)
    assert stream._event_queue.qsize() == 1


def gather_data_happy_path():
    yield []


def gather_data_timeout_gen():
    yield TimeoutError("blah blah blah")
    yield []


def gather_data_error_gen():
    yield HTTPForbidden()
    yield []


def gather_data_client_response_error_gen():
    yield utils.client_response_error(500)
    yield []


def gather_data_multi_error_gen():
    yield HTTPForbidden()
    yield HTTPTooManyRequests()
    yield []


def gather_data_bad_collection():
    yield TypeError(["bad data"])
    yield []


def gather_data_invalid_auth():
    yield InvalidAuth()
    yield []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "response_gen", "expected_messages", "expected_error", "expected_emits"),
    [
        # Successful with no issues
        (
            event.EventStreamStatus.CONNECTING,
            gather_data_happy_path,
            [],
            None,
            [event.EventType.CONNECTED],
        ),
        # Successful but already connected
        (
            event.EventStreamStatus.CONNECTED,
            gather_data_happy_path,
            [],
            None,
            [],
        ),
        # Timeout error
        (
            event.EventStreamStatus.CONNECTING,
            gather_data_timeout_gen,
            ["Timeout when contacting Afero IoT API", "Waiting 0.0 seconds"],
            None,
            [event.EventType.DISCONNECTED, event.EventType.RECONNECTED],
        ),
        # Unknown error
        (event.EventStreamStatus.CONNECTING, None, ["kaboom"], KeyError("kaboom"), []),
        # Retry error
        (
            event.EventStreamStatus.CONNECTING,
            gather_data_error_gen,
            [
                "seconds before next poll",
                "Lost connection to the Afero IoT API",
                "Error contacting Afero IoT API",
            ],
            None,
            [event.EventType.DISCONNECTED, event.EventType.RECONNECTED],
        ),
        # HTTP error from raise_for_status: logged without the request headers
        (
            event.EventStreamStatus.CONNECTING,
            gather_data_client_response_error_gen,
            ["Error contacting Afero IoT API: 500, message='Boom'"],
            None,
            [event.EventType.DISCONNECTED, event.EventType.RECONNECTED],
        ),
        # Ensure the messages only appears once
        (
            event.EventStreamStatus.CONNECTING,
            gather_data_multi_error_gen,
            ["Lost connection to the Afero IoT API"],
            None,
            [event.EventType.DISCONNECTED, event.EventType.RECONNECTED],
        ),
        # Data comes back incorrectly from Hubspace
        (
            event.EventStreamStatus.CONNECTING,
            gather_data_bad_collection,
            ["Unexpected data from Afero IoT API, ['bad data']"],
            None,
            [event.EventType.DISCONNECTED, event.EventType.RECONNECTED],
        ),
        # Invalid refresh token
        (
            event.EventStreamStatus.CONNECTING,
            gather_data_invalid_auth,
            ["Invalid credentials provided."],
            None,
            [event.EventType.DISCONNECTED, event.EventType.RECONNECTED],
        ),
    ],
)
async def test_gather_discovery_data(
    status,
    response_gen,
    expected_messages,
    expected_error,
    expected_emits,
    bridge,
    mocker,
    caplog,
):
    caplog.set_level(logging.DEBUG)
    stream = bridge.events
    stream.polling_interval = 0.0
    await stream.stop()
    stream._status = status

    if response_gen:
        mocker.patch.object(
            bridge,
            "fetch_discovery_data",
            side_effect=response_gen(),
        )
    else:
        mocker.patch.object(
            bridge,
            "fetch_discovery_data",
            side_effect=expected_error,
        )
    emit_calls = mocker.patch.object(stream, "emit")
    if response_gen:
        await stream.gather_discovery_data()
    else:
        with pytest.raises(expected_error.__class__):
            await stream.gather_discovery_data()
    assert emit_calls.call_count == len(expected_emits)
    for index, emit in enumerate(expected_emits):
        assert emit_calls.call_args_list[index][0][0] == emit, f"Issue at index {index}"
    for message in expected_messages:
        assert message in caplog.text
        assert caplog.text.count(message) == 1
    assert utils.SECRET_TOKEN not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("first_poll_completed", "attempt", "expected_sleep"),
    [
        # Before the first poll, backoff is capped so setup is not starved
        (False, 1, event.FIRST_POLL_MAX_BACKOFF_SECONDS),
        (False, 5, event.FIRST_POLL_MAX_BACKOFF_SECONDS),
        # After the first poll, normal backoff applies
        (True, 1, 600),
        (True, 5, 600),
    ],
)
async def test_process_backoff_first_poll_cap(
    first_poll_completed, attempt, expected_sleep, bridge, mocker
):
    stream = bridge.events
    await stream.stop()
    stream.polling_interval = 900
    stream._first_poll_completed = first_poll_completed
    sleep = mocker.patch.object(event.asyncio, "sleep", mocker.AsyncMock())
    await stream.process_backoff(attempt)
    sleep.assert_awaited_once_with(expected_sleep)


@pytest.mark.asyncio
async def test_generate_events_from_data(bridge, mocker):
    stream = bridge.events
    await stream.stop()
    raw_data = []
    raw_data.extend(utils.create_hs_raw_from_dump("light-a21.json"))
    raw_data.append(utils.create_hs_raw_from_dump("switch-HPDA311CWB.json")[0])
    bridge._known_devs = {
        switch.id: bridge.switches,
        "doesnt_exist_list": bridge.lights,
    }
    bad_device = utils.create_hs_raw_from_dump("switch-HPDA311CWB.json")[0]
    bad_device["description"]["device"]["deviceClass"] = ""
    raw_data.append(bad_device)
    # Show what happens when no multi-devs are found
    stream.register_multi_device("security-system-sensor", security_system_callback)
    await stream.generate_events_from_data(raw_data)
    await stream._bridge.async_block_until_done()
    assert stream._event_queue.qsize() == 5
    polled_data = await stream._event_queue.get()
    assert polled_data["type"] == event.EventType.POLLED_DATA
    polled_devices = await stream._event_queue.get()
    assert polled_devices["type"] == event.EventType.POLLED_DEVICES
    assert len(polled_devices["polled_devices"]) == 2
    assert await stream._event_queue.get() == {
        "type": event.EventType.RESOURCE_ADDED,
        "device_id": a21_light.id,
        "device": a21_light,
        "force_forward": False,
    }
    assert await stream._event_queue.get() == {
        "type": event.EventType.RESOURCE_UPDATED,
        "device_id": switch.id,
        "device": switch,
        "force_forward": False,
    }
    assert await stream._event_queue.get() == {
        "type": event.EventType.RESOURCE_DELETED,
        "device_id": "doesnt_exist_list",
    }


@pytest.mark.asyncio
async def test_generate_events_from_added_data_does_not_delete(bridge):
    stream = bridge.events
    await stream.stop()
    bridge._known_devs = {"stale-device": bridge.lights}
    raw_data = utils.create_hs_raw_from_dump("light-a21.json")
    devices = await stream.generate_events_from_added_data(raw_data)
    assert len(devices) == 1
    assert devices[0].id == a21_light.id
    # Only ADDED for the new light — stale tracked ids are left alone.
    assert stream._event_queue.qsize() == 1
    assert await stream._event_queue.get() == {
        "type": event.EventType.RESOURCE_ADDED,
        "device_id": a21_light.id,
        "device": a21_light,
        "force_forward": False,
    }
    assert "stale-device" in bridge.tracked_devices


def get_sensor_ids(device) -> set[int]:
    """Determine available sensors from the states"""
    sensor_ids = set()
    for state in device.states:
        if state.functionInstance is None:
            continue
        if state.functionInstance.startswith("sensor-") and state.value is not None:
            sensor_id = int(state.functionInstance.split("-", 1)[1])
            sensor_ids.add(sensor_id)
    return sensor_ids


def generate_sensor_name(afero_device, sensor_id: int) -> str:
    return f"{afero_device.id}-sensor-{sensor_id}"


def get_valid_states(afero_states: list, sensor_id: int) -> list:
    valid_states: list = []
    for state in afero_states:
        if (
            state.functionClass not in ["sensor-state", "sensor-config"]
            or state.value is None
        ):
            continue
        state_sensor_split = state.functionInstance.rsplit("-", 1)
        state_sensor_id = int(state_sensor_split[1])
        if state_sensor_id != sensor_id:
            continue
        valid_states.append(state)
    return valid_states


def security_system_callback(afero_device) -> event.CallbackResponse:
    multi_devs = []
    if afero_device.device_class == "security-system":
        for sensor_id in get_sensor_ids(afero_device):
            cloned = copy.deepcopy(afero_device)
            cloned.device_id = generate_sensor_name(afero_device, sensor_id)
            cloned.id = generate_sensor_name(afero_device, sensor_id)
            cloned.device_class = "security-system-sensor"
            cloned.friendly_name = f"{afero_device.friendly_name} - Sensor {sensor_id}"
            cloned.states = get_valid_states(afero_device.states, sensor_id)
            cloned.is_multi = True
            multi_devs.append(cloned)
    return event.CallbackResponse(
        split_devices=multi_devs,
        remove_original=False,
    )


@pytest.mark.asyncio
async def test_generate_events_from_data_defers_delete_for_mid_poll_adds(bridge):
    """Discovery must not delete devices Conclave added while the poll ran."""
    stream = bridge.events
    await stream.stop()
    bridge.add_device(a21_light.id, bridge.lights)
    assert a21_light.id in bridge.tracked_devices
    raw_data = utils.create_hs_raw_from_dump("switch-HPDA311CWB.json")
    await stream.generate_events_from_data(raw_data, reconcile_deletes_from=set())
    deleted = []
    while not stream._event_queue.empty():
        evt = stream._event_queue.get_nowait()
        if evt["type"] == event.EventType.RESOURCE_DELETED:
            deleted.append(evt["device_id"])
    assert a21_light.id not in deleted
    assert a21_light.id in bridge.tracked_devices


@pytest.mark.asyncio
async def test_generate_events_from_data_skips_readd_after_mid_poll_remove(bridge):
    """Stale discovery must not revive devices Conclave removed mid-poll."""
    stream = bridge.events
    await stream.stop()
    raw_data = utils.create_hs_raw_from_dump("light-a21.json")
    await stream.generate_events_from_data(raw_data, skip_readd_ids={a21_light.id})
    added = []
    while not stream._event_queue.empty():
        evt = stream._event_queue.get_nowait()
        if evt["type"] == event.EventType.RESOURCE_ADDED:
            added.append(evt["device_id"])
    assert a21_light.id not in added
    assert a21_light.id not in bridge._known_afero_devices


@pytest.mark.asyncio
async def test_generate_events_from_data_skip_readd_keeps_unrelated(bridge):
    stream = bridge.events
    await stream.stop()
    raw_data = utils.create_hs_raw_from_dump("light-a21.json")
    await stream.generate_events_from_data(raw_data, skip_readd_ids={"other-id"})
    added = []
    while not stream._event_queue.empty():
        evt = stream._event_queue.get_nowait()
        if evt["type"] == event.EventType.RESOURCE_ADDED:
            added.append(evt["device_id"])
    assert a21_light.id in added


@pytest.mark.asyncio
async def test_discovery_tombstone_blocks_stale_readd(bridge):
    """Tombstones from Conclave remove survive beyond the in-flight poll window."""
    stream = bridge.events
    await stream.stop()
    stream.tombstone_device(a21_light.id)
    raw_data = utils.create_hs_raw_from_dump("light-a21.json")
    await stream.generate_events_from_data(
        raw_data, skip_readd_ids=stream.active_discovery_tombstones()
    )
    added = []
    while not stream._event_queue.empty():
        evt = stream._event_queue.get_nowait()
        if evt["type"] == event.EventType.RESOURCE_ADDED:
            added.append(evt["device_id"])
    assert a21_light.id not in added


def test_discovery_tombstone_expires(bridge, monkeypatch):
    stream = bridge.events
    stream._discovery_interval = 60
    now = {"t": 1000.0}
    monkeypatch.setattr(
        "aioafero.v1.controllers.event.time.monotonic", lambda: now["t"]
    )
    stream.tombstone_device(a21_light.id)
    assert a21_light.id in stream.active_discovery_tombstones()
    now["t"] += 121.0  # past max(120, 2*60)
    assert a21_light.id not in stream.active_discovery_tombstones()


def test_clear_discovery_tombstone_clears_split_clones(bridge):
    stream = bridge.events
    parent = a21_light.id
    stream.tombstone_device(parent)
    stream.tombstone_device(f"{parent}-light-trim")
    stream.clear_discovery_tombstone(parent)
    assert stream._discovery_tombstones == {}


@pytest.mark.asyncio
async def test_generate_events_from_added_data_clears_tombstone(bridge):
    stream = bridge.events
    await stream.stop()
    stream.tombstone_device(a21_light.id)
    raw_data = utils.create_hs_raw_from_dump("light-a21.json")
    await stream.generate_events_from_added_data(raw_data)
    assert a21_light.id not in stream._discovery_tombstones


@pytest.mark.asyncio
async def test_generate_events_from_data_multi(bridge):
    stream = bridge.events
    await stream.stop()
    afero_data = utils.get_raw_dump("security-system-raw.json")
    stream.register_multi_device("security-system-sensor", security_system_callback)
    await stream.generate_events_from_data(afero_data)
    assert stream._event_queue.qsize() == 7
    polled_data = await stream._event_queue.get()
    assert polled_data["type"] == event.EventType.POLLED_DATA
    polled_devices = await stream._event_queue.get()
    assert polled_devices["type"] == event.EventType.POLLED_DEVICES
    assert len(polled_devices["polled_devices"]) == 5
    security_keypad_event = await stream._event_queue.get()
    assert security_keypad_event["type"] == event.EventType.RESOURCE_ADDED
    assert security_keypad_event["device_id"] == "1f31be19-b9b9-4ca8-8a22-20d0015ec2dd"
    security_system_event = await stream._event_queue.get()
    assert security_system_event["type"] == event.EventType.RESOURCE_ADDED
    assert security_system_event["device_id"] == "7f4e4c01-e799-45c5-9b1a-385433a78edc"
    assert security_system_event["device"].children == [
        "7f4e4c01-e799-45c5-9b1a-385433a78edc-sensor-1",
        "7f4e4c01-e799-45c5-9b1a-385433a78edc-sensor-2",
        "7f4e4c01-e799-45c5-9b1a-385433a78edc-sensor-4",
    ]
    sensor_one = await stream._event_queue.get()
    assert sensor_one["type"] == event.EventType.RESOURCE_ADDED
    assert sensor_one["device_id"] == "7f4e4c01-e799-45c5-9b1a-385433a78edc-sensor-1"
    assert len(sensor_one["device"].states) == 2
    sensor_two = await stream._event_queue.get()
    assert sensor_two["type"] == event.EventType.RESOURCE_ADDED
    assert sensor_two["device_id"] == "7f4e4c01-e799-45c5-9b1a-385433a78edc-sensor-2"
    assert len(sensor_two["device"].states) == 2
    sensor_four = await stream._event_queue.get()
    assert sensor_four["type"] == event.EventType.RESOURCE_ADDED
    assert sensor_four["device_id"] == "7f4e4c01-e799-45c5-9b1a-385433a78edc-sensor-4"
    assert len(sensor_four["device"].states) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    (
        "gather_data_return",
        "gather_data_side_effect",
        "generate_events_from_data_side_effect",
        "expected_emits",
        "expected_queue",
        "clears_state_fetch_failures",
    ),
    [
        # Happy path
        (
            utils.get_raw_dump("test_event_polled.json"),
            None,
            None,
            [],
            [
                {
                    "type": event.EventType.POLLED_DATA,
                    "polled_data": None,
                    "force_forward": False,
                },
                {
                    "type": event.EventType.POLLED_DEVICES,
                    "polled_devices": None,
                    "force_forward": False,
                },
                {
                    "type": event.EventType.RESOURCE_ADDED,
                    "device_id": a21_light.id,
                    "device": a21_light,
                    "force_forward": False,
                },
                {
                    "type": event.EventType.RESOURCE_UPDATED,
                    "device_id": switch.id,
                    "device": switch,
                    "force_forward": False,
                },
                {
                    "type": event.EventType.RESOURCE_DELETED,
                    "device_id": "doesnt_exist_list",
                },
            ],
            True,
        ),
        # Issue collecting data — discovery failed; leave Forbidden pause in place.
        (None, KeyError, None, [event.EventType.DISCONNECTED], [], False),
        # Issue processing collected data — cache not refreshed; keep pauses.
        (None, None, KeyError, [], [], False),
    ],
)
async def test_perform_discovery_poll(
    gather_data_return,
    gather_data_side_effect,
    generate_events_from_data_side_effect,
    expected_emits,
    expected_queue,
    clears_state_fetch_failures,
    bridge,
    mocker,
):
    stream = bridge.events
    await stream.stop()
    if gather_data_side_effect:
        mocker.patch.object(
            stream, "gather_discovery_data", side_effect=gather_data_side_effect
        )
    else:
        mocker.patch.object(
            stream, "gather_discovery_data", AsyncMock(return_value=gather_data_return)
        )
    if generate_events_from_data_side_effect:
        mocker.patch.object(
            stream,
            "generate_events_from_data",
            side_effect=generate_events_from_data_side_effect,
        )

    bridge._known_devs = {
        switch.id: bridge.switches,
        "doesnt_exist_list": bridge.lights,
    }
    bridge._state_fetch_forbidden["paused-dev"] = 3
    bridge._state_fetch_paused.add("paused-dev")
    emit_calls = mocker.patch.object(stream, "emit")
    await stream.perform_discovery_poll()
    await stream._bridge.async_block_until_done()
    assert emit_calls.call_count == len(expected_emits)
    for index, emit in enumerate(expected_emits):
        assert emit_calls.call_args_list[index][0][0] == emit, f"Issue at index {index}"
    assert stream._event_queue.qsize() == len(expected_queue)
    for index, event_to_process in enumerate(expected_queue):
        if event_to_process["type"] == event.EventType.POLLED_DATA:
            event_to_process["polled_data"] = mocker.ANY
        elif event_to_process["type"] == event.EventType.POLLED_DEVICES:
            event_to_process["polled_devices"] = mocker.ANY
        assert await stream._event_queue.get() == event_to_process, (
            f"Issue at index {index}"
        )
    if clears_state_fetch_failures:
        assert "paused-dev" not in bridge._state_fetch_forbidden
        assert "paused-dev" not in bridge._state_fetch_paused
    else:
        assert bridge._state_fetch_forbidden["paused-dev"] == 3
        assert "paused-dev" in bridge._state_fetch_paused


@pytest.mark.asyncio
async def test_event_discovery_dev_update(bridge, mocker):
    stream = bridge.events
    await bridge.lights.initialize()
    await bridge.lights.initialize_elem(a21_light)
    bridge.add_device(a21_light.id, bridge.lights)
    await stream.stop()

    mocker.patch.object(
        stream,
        "gather_discovery_data",
        AsyncMock(return_value=utils.create_hs_raw_from_dump("light-a21.json")),
    )
    await stream.initialize_discovery()
    max_retry = 10
    retry = 0
    while True:
        if retry >= max_retry:
            raise AssertionError("Item never added")
        if stream._event_queue.qsize() == 0:
            retry += 1
            await asyncio.sleep(0.1)
        else:
            break
    await stream._bridge.async_block_until_done()
    assert stream._event_queue.qsize() != 0
    polled_data = await stream._event_queue.get()
    assert polled_data["type"] == event.EventType.POLLED_DATA
    polled_devices = await stream._event_queue.get()
    assert polled_devices["type"] == event.EventType.POLLED_DEVICES
    assert len(polled_devices["polled_devices"]) == 1
    event_to_process = await stream._event_queue.get()
    assert event_to_process == {
        "type": event.EventType.RESOURCE_UPDATED,
        "device_id": a21_light.id,
        "device": a21_light,
        "force_forward": False,
    }


@pytest.mark.asyncio
async def test_event_discovery_dev_delete(bridge, mocker):
    stream = bridge.events
    await bridge.lights.initialize()
    await bridge.lights.initialize_elem(a21_light)
    bridge.add_device(a21_light.id, bridge.lights)
    await stream.stop()

    def afero_dev(dev):
        return dev

    mocker.patch.object(bridge, "fetch_discovery_data", AsyncMock(return_value=[]))
    mocker.patch.object(event, "get_afero_device", side_effect=afero_dev)
    await stream.initialize_discovery()
    max_retry = 10
    retry = 0
    while True:
        if retry >= max_retry:
            raise AssertionError("Item never added")
        if stream._event_queue.qsize() == 0:
            retry += 1
            await asyncio.sleep(0.1)
        else:
            break
    await stream._bridge.async_block_until_done()
    assert stream._event_queue.qsize() != 0
    polled_data = await stream._event_queue.get()
    assert polled_data["type"] == event.EventType.POLLED_DATA
    polled_devices = await stream._event_queue.get()
    assert polled_devices["type"] == event.EventType.POLLED_DEVICES
    event_to_process = await stream._event_queue.get()
    assert event_to_process == {
        "type": event.EventType.RESOURCE_DELETED,
        "device_id": a21_light.id,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("pop_event", "has_exception"),
    [
        (
            {
                "type": event.EventType.RESOURCE_UPDATED,
                "device_id": a21_light.id,
                "device": a21_light,
                "force_forward": False,
            },
            False,
        ),
        (
            {
                "type": event.EventType.RESOURCE_UPDATED,
                "device_id": a21_light.id,
                "device": a21_light,
                "force_forward": False,
            },
            True,
        ),
    ],
)
async def test_process_event(pop_event, has_exception, bridge, mocker, caplog):
    stream = bridge.events
    await stream.stop()
    await stream._event_queue.put(pop_event)
    if not has_exception:
        emit_calls = mocker.patch.object(stream, "emit")
        await stream.process_event()
        assert emit_calls.call_count == 1
    else:
        mocker.patch.object(stream, "emit", side_effect=KeyError)
        await stream.process_event()
        assert "Unhandled exception. Please open a bug report" in caplog.text


@pytest.mark.asyncio
async def test___event_processor(bridge, mocker):
    stream = bridge.events
    emit = mocker.patch.object(stream, "emit")
    exp_event = event.AferoEvent(
        type=event.EventType.RESOURCE_DELETED, device_id="1234"
    )
    stream._event_queue.put_nowait(exp_event)
    await stream.initialize_processor()
    max_retry = 10
    retry = 0
    while True:
        if retry >= max_retry:
            raise AssertionError("Item never removed")
        if stream._event_queue.qsize() == 1:
            retry += 1
            await asyncio.sleep(0.1)
        else:
            break
    assert stream._event_queue.qsize() == 0
    emit.assert_called_once_with(exp_event["type"], exp_event)


@pytest.mark.asyncio
@pytest.mark.parametrize("is_coroutine", [True, False])
@pytest.mark.parametrize(
    ("event_type", "event_filter", "expected"),
    [
        (event.EventType.RESOURCE_ADDED, (event.EventType.RESOURCE_ADDED,), True),
        (event.EventType.RESOURCE_UPDATED, (event.EventType.RESOURCE_ADDED,), False),
    ],
)
async def test_emit_event_type(
    event_type, event_filter, expected, is_coroutine, bridge, mocker
):
    stream = bridge.events
    stream._subscribers = []
    await stream.stop()

    event_to_emit = event.AferoEvent(
        type=event_type, device_id=a21_light.id, device=a21_light
    )

    callback = mocker.AsyncMock() if is_coroutine else mocker.Mock()
    stream.subscribe(callback, event_filter=event_filter)
    stream.emit(event_type, event_to_emit)
    if expected:
        callback.assert_called_once()
    else:
        callback.assert_not_called()


@pytest.mark.asyncio
async def test_emit_invalid_auth(bridge, mocker):
    stream = bridge.events
    stream._subscribers = []
    await stream.stop()
    callback = mocker.AsyncMock()
    event_type = event.EventType.INVALID_AUTH
    stream.subscribe(callback, event_filter=(event_type,))
    event_to_emit = event.AferoEvent(type=event_type)
    stream.emit(event_type, event_to_emit)
    callback.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("is_coroutine", [True, False])
@pytest.mark.parametrize(
    ("device", "resource_filter", "expected"),
    [
        (a21_light, (ResourceTypes.LIGHT,), True),
        (a21_light, (ResourceTypes.FAN,), False),
        (
            switch,
            (
                ResourceTypes.LIGHT,
                ResourceTypes.FAN,
            ),
            True,
        ),
    ],
)
async def test_emit_resource_filter(
    device, resource_filter, expected, is_coroutine, bridge, mocker
):
    stream = bridge.events
    await stream.stop()

    event_to_emit = event.AferoEvent(
        type=event.EventType.RESOURCE_UPDATED, device_id=device.id, device=device
    )

    callback = mocker.AsyncMock() if is_coroutine else mocker.Mock()
    res_filter = tuple(x.value for x in resource_filter)
    stream.subscribe(callback, resource_filter=res_filter)
    stream.emit(event.EventType.RESOURCE_UPDATED, event_to_emit)
    if expected:
        callback.assert_called_once()
    else:
        callback.assert_not_called()


@pytest.mark.asyncio
async def test_emit_resource_filter_exception(bridge, caplog):
    stream = bridge.events
    event_to_emit = event.AferoEvent(
        type=event.EventType.RESOURCE_UPDATED,
        device_id="cool_id",
        device="im not a hubspace device",
    )
    stream.subscribe(min, resource_filter=(ResourceTypes.LIGHT.value,))
    stream.emit(event.EventType.RESOURCE_UPDATED, event_to_emit)
    assert "Unhandled exception. Please open a bug report" in caplog.text


@pytest.mark.asyncio
async def test_wait_for_first_poll(bridge):
    stream = bridge.events
    await stream.stop()
    assert stream._first_poll_completed is True
    stream._first_poll_completed = False
    task = asyncio.create_task(stream.wait_for_first_poll())
    await asyncio.sleep(0.1)
    assert task.done() is False
    stream._first_poll_completed = True
    await asyncio.sleep(0.1)
    assert task.done() is True


@pytest.mark.asyncio
async def test_device_polling(bridge, mocker):
    stream = bridge.events
    await stream.stop()
    stream._first_poll_completed = True
    stream._polling_interval = 0.01

    dev = mocker.Mock(spec=event.AferoDevice)
    dev.id = "dev1"
    mocker.patch.object(
        bridge, "fetch_all_device_states", AsyncMock(return_value=[dev])
    )
    mocker.patch.object(stream, "split_devices", AsyncMock(return_value=[dev]))

    task = asyncio.create_task(stream._EventStream__device_polling())
    event_obj = await stream._event_queue.get()
    assert event_obj["type"] == event.EventType.RESOURCE_UPDATE_RESPONSE
    assert event_obj["device_id"] == "dev1"
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
async def test_device_polling_exception(bridge, mocker, caplog):
    stream = bridge.events
    await stream.stop()
    stream._first_poll_completed = True
    stream._polling_interval = 0.01

    mocker.patch.object(
        bridge, "fetch_all_device_states", side_effect=Exception("Polling failed")
    )

    task = asyncio.create_task(stream._EventStream__device_polling())
    await asyncio.sleep(0.05)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert "Unable to poll device states" in caplog.text


@pytest.mark.asyncio
async def test_emit_resource_filter_edge_cases(bridge, mocker):
    stream = bridge.events
    await stream.stop()
    callback = mocker.Mock()
    stream.subscribe(callback, resource_filter=(ResourceTypes.LIGHT.value,))

    # Case 1: data is None
    stream.emit(event.EventType.RESOURCE_UPDATED, None)
    callback.assert_called_once()
    callback.reset_mock()

    # Case 2: data has no 'device' key
    stream.emit(
        event.EventType.RESOURCE_UPDATED, {"type": event.EventType.RESOURCE_UPDATED}
    )
    callback.assert_called_once()
    callback.reset_mock()

    # Case 3: device has no device_class attribute
    class Dummy:
        pass

    event_to_emit = event.AferoEvent(
        type=event.EventType.RESOURCE_UPDATED,
        device_id="cool_id",
        device=Dummy(),
    )
    stream.emit(event.EventType.RESOURCE_UPDATED, event_to_emit)
    callback.assert_called_once()


@pytest.mark.asyncio
async def test_device_polling_not_ready(bridge, mocker):
    """Test that device polling is skipped if the first poll is not complete."""
    stream = bridge.events
    await stream.stop()
    stream._first_poll_completed = False
    stream._polling_interval = 0.01

    mock_fetch = mocker.patch.object(
        bridge, "fetch_all_device_states", new_callable=AsyncMock
    )

    task = asyncio.create_task(stream._EventStream__device_polling())
    await asyncio.sleep(0.05)  # Let it run for a few cycles to ensure it continues

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    mock_fetch.assert_not_called()


@pytest.mark.asyncio
async def test_generate_events_from_update_refreshes_clones_and_dedupes(bridge, mocker):
    """Parent patch fans out once per unique id and refreshes split clone states."""
    stream = bridge.events
    parent = AferoDevice(
        id="8866648e-ef12-47b1-a7af-16c86214933e",
        device_id="aabbccddeeff0011",
        model="m",
        device_class="light",
        default_name="n",
        default_image="i",
        friendly_name="n",
        states=[
            AferoState(functionClass="power", functionInstance="trim", value="on"),
            AferoState(functionClass="power", functionInstance="other", value="off"),
        ],
    )
    clone = AferoDevice(
        id=f"{parent.id}-light-trim",
        device_id=parent.device_id,
        model="m",
        device_class="light",
        default_name="n",
        default_image="i",
        friendly_name="Split light",
        states=[],
        split=SplitDeviceId(parent.id, "light", "trim"),
    )
    stream.split_devices = AsyncMock(return_value=[parent, clone, clone])
    add_dev = mocker.patch.object(bridge, "add_afero_dev")
    jobs: list = []

    def _capture(event_msg):
        jobs.append(event_msg)

    stream._event_queue.put_nowait = _capture

    await stream.generate_events_from_update(parent)

    assert len(jobs) == 2
    assert {job["device_id"] for job in jobs} == {parent.id, clone.id}
    assert all(job["type"] == event.EventType.RESOURCE_UPDATE_RESPONSE for job in jobs)
    assert len(clone.states) == 1
    assert clone.states[0].functionInstance == "trim"
    add_dev.assert_called_once_with(clone, clone.id)


@pytest.mark.asyncio
async def test_device_that_cannot_be_split_does_not_hide_the_others(
    mocked_bridge, caplog
):
    """One device with data nobody expected used to drop the whole account."""
    raw = utils.create_hs_raw_from_dump("security-system.json")
    raw += utils.create_hs_raw_from_dump("light-a21.json")
    sensors = mocked_bridge.security_systems_sensors
    splits = mocked_bridge.events._multiple_device_finder
    ((name, split),) = [
        item
        for item in splits.items()
        if item[1] is security_system.security_system_callback
    ]

    def failing_split(device: AferoDevice):
        if device.device_class == ResourceTypes.SECURITY_SYSTEM.value:
            raise ValueError("nobody expected this")
        return split(device)

    async def poll(callback) -> int:
        """Process a poll, and return how many errors were logged for splits."""
        caplog.clear()
        splits[name] = callback
        await mocked_bridge.events.generate_events_from_data(copy.deepcopy(raw))
        await mocked_bridge.async_block_until_done()
        assert len(mocked_bridge.lights.items) == 1
        assert len(mocked_bridge.security_systems.items) == 1
        errors = [rec for rec in caplog.records if rec.levelname == "ERROR"]
        assert all(
            rec.getMessage().startswith("Unable to split Helms Deep [")
            for rec in errors
        )
        return len(errors)

    assert await poll(failing_split) == 1
    assert sensors.items == []
    # Only logged again if it was fine in the meantime
    assert await poll(failing_split) == 0
    assert await poll(split) == 0
    parts = sensors.items
    assert len(parts) == 3
    states = [dump_tools.describe_resource(part) for part in parts]
    assert await poll(failing_split) == 1
    # The parts it had are still there, also when the panel is pushed or written to.
    # They are unavailable, as their states are not known.
    (panel,) = mocked_bridge.security_systems.items
    for _ in range(2):
        assert sensors.items == parts
        assert [part.available for part in parts] == [False] * 3
        assert panel.available
        await mocked_bridge.events.generate_events_from_update(
            mocked_bridge.get_afero_device(panel.id)
        )
        await mocked_bridge.async_block_until_done()
    assert await poll(split) == 0
    assert sensors.items == parts
    assert [dump_tools.describe_resource(part) for part in parts] == states
