"""End-to-end behaviour of every device dump, from the cloud payload to the model.

Each test drives the real bridge: a discovery payload, a second poll, a Conclave
push or an outgoing HTTP request. The expected results are committed in
``tests/v1/data/device_behaviour/`` (see ``device_behaviour.py``), and the cases
come from those files and the dumps, never from the controllers' own tables. A
feature that disappears from the library therefore fails here.
"""

from collections.abc import Iterator
import copy
import re
from typing import Any, NamedTuple

import pytest

from aioafero.types import EventType
from aioafero.v1.conclave.events import apply_attr_change
from tests.v1 import device_behaviour as behaviour

DUMPS = behaviour.dump_names()
WIFI_STATES = {"wifi-steady-state", "wifi-setup-state"}
# Reported by the cloud without a function definition, so never pushed.
SYSTEM_STATES = WIFI_STATES | {"wifi-rssi"}


class Case(NamedTuple):
    """One feature of one resource."""

    dump: str
    controller: str
    resource_id: str
    kind: str
    key: str

    @property
    def function(self) -> tuple[str, str | None]:
        """Return the functionClass and functionInstance behind the feature."""
        function_class, _, instance = self.key.partition("|")
        return function_class, None if instance in ("", "None") else instance

    @property
    def feature_key(self) -> tuple[str, str | None]:
        """Return the key numbers and selects are stored under."""
        return self.function


class Change(NamedTuple):
    """A value the cloud can report, and how each transport encodes it."""

    state: Any  # value in a REST state
    attribute_id: str | None = None  # Conclave attribute
    attribute_value: str | None = None


def feature_cases(*kinds: str) -> Iterator[Case]:
    """Yield every committed feature of the given kinds."""
    for dump in DUMPS:
        for controller, resources in behaviour.load_expected(dump).items():
            for resource_id, resource in resources.items():
                for kind in kinds:
                    for key in resource[kind]:
                        yield Case(dump, controller, resource_id, kind, key)


def expected_feature(case: Case) -> dict[str, Any]:
    """Return the committed description of one feature."""
    resource = behaviour.load_expected(case.dump)[case.controller][case.resource_id]
    return resource[case.kind][case.key]


def raw_device(raw: list[dict], case: Case) -> dict:
    """Return the discovery entry that feeds a resource."""
    resource = behaviour.load_expected(case.dump)[case.controller][case.resource_id]
    return next(dev for dev in raw if dev["id"] == resource["metadevice"])


def raw_state(device: dict, function: tuple[str, str | None]) -> dict | None:
    """Return the state of one function in a discovery entry."""
    for state in device["state"]["values"]:
        if (state["functionClass"], state["functionInstance"]) == function:
            return state
    return None


def possible_changes(device: dict, case: Case) -> list[Change]:
    """Return every other value the dump says a feature can take."""
    function_class, function_instance = case.function
    current = raw_state(device, case.function)["value"]
    definition = next(
        (
            func
            for func in device["description"]["functions"]
            if func["functionClass"] == function_class
            and func.get("functionInstance") == function_instance
        ),
        None,
    )
    if definition is None:
        # System states have no function definition.
        if function_class in WIFI_STATES:
            return [Change("not-connected")]
        assert function_class == "wifi-rssi"
        return [Change(current - 7)]
    if definition["type"] == "numeric":
        limits = definition["values"][0]["range"]
        value = limits["min"] if current != limits["min"] else limits["max"]
        attribute = definition["values"][0]["deviceValues"][0]["key"]
        return [Change(value, attribute, str(value))]
    return [
        Change(
            option["name"],
            option["deviceValues"][0]["key"],
            option["deviceValues"][0]["value"],
        )
        for option in definition["values"]
        if option["name"] != current
    ]


def is_panel_sensor(case: Case) -> bool:
    """Return whether a security panel object, not a state, feeds the feature."""
    return "-sensor-" in case.resource_id


def cloud_cases(*kinds: str) -> list[Case]:
    """Return the features backed one-to-one by a cloud state."""
    return [case for case in feature_cases(*kinds) if not is_panel_sensor(case)]


def case_id(case: Case) -> str:
    """Return a readable test id."""
    return f"{case.dump.removesuffix('.json')}-{case.controller}-{case.resource_id[:4]}-{case.key}"


def after_change(case: Case, change: Change) -> dict[str, Any]:
    """Return the committed feature with a new value applied."""
    feature = expected_feature(case)
    if case.kind == "numbers":
        return feature | {"value": change.state}
    if case.kind == "selects":
        return feature | {"selected": change.state}
    if case.kind == "binary_sensors":
        # Every binary sensor in the dumps has two values, so a change flips it.
        return {"current_value": change.state, "is_on": not feature["is_on"]}
    value = change.state
    if isinstance(value, str) and re.fullmatch(r"\d+V", value):
        value = int(value.removesuffix("V"))
    return feature | {"value": value}


async def discover(bridge, dump: str) -> list[dict]:
    """Feed a dump to the bridge as a discovery payload and return the payload."""
    raw = behaviour.raw_from_dump(dump)
    await poll(bridge, raw)
    return raw


async def poll(bridge, raw: list[dict]) -> None:
    """Process one REST poll."""
    await bridge.events.generate_events_from_data(copy.deepcopy(raw))
    await bridge.async_block_until_done()


def record_events(controller) -> list[tuple[EventType, str]]:
    """Collect everything a subscriber of the controller is told."""
    seen: list[tuple[EventType, str]] = []
    controller.subscribe(lambda evt_type, item: seen.append((evt_type, item.id)))
    return seen


def assert_only_feature_changed(bridge, case: Case, expected: dict) -> None:
    """Check the feature moved and every other feature of the resource did not."""
    resource = bridge._controllers[case.controller][case.resource_id]
    committed = behaviour.load_expected(case.dump)[case.controller][case.resource_id]
    wanted = {kind: committed[kind] for kind in behaviour.FEATURE_KINDS}
    wanted[case.kind] = wanted[case.kind] | {case.key: expected}
    assert behaviour.describe_features(resource) == wanted


def test_every_dump_is_recorded():
    """A new dump needs a committed description, and a removed one leaves none."""
    recorded = {path.name for path in behaviour.EXPECTED_DIR.glob("*.json")}
    assert recorded == set(DUMPS)


@pytest.mark.parametrize("dump", DUMPS)
async def test_discovery(mocked_bridge, dump):
    """Discovery builds exactly the committed resources."""
    await discover(mocked_bridge, dump)
    # Compared per resource so a failure names the device that changed.
    actual = behaviour.describe_bridge(mocked_bridge)
    expected = behaviour.load_expected(dump)
    assert {name: set(items) for name, items in actual.items()} == {
        name: set(items) for name, items in expected.items()
    }
    for controller, resources in expected.items():
        for resource_id, resource in resources.items():
            assert actual[controller][resource_id] == resource, (
                f"{controller} {resource_id} changed. If that is intended, run "
                "'uv run python -m tests.v1.device_behaviour --write' and review the diff"
            )


@pytest.mark.parametrize("dump", DUMPS)
async def test_unchanged_poll_is_silent(mocked_bridge, dump):
    """Polling the same data again changes nothing and notifies nobody."""
    raw = await discover(mocked_bridge, dump)
    seen = [record_events(ctrl) for ctrl in mocked_bridge._controllers.values()]
    await poll(mocked_bridge, raw)
    assert [events for events in seen if events] == []
    assert behaviour.describe_bridge(mocked_bridge) == behaviour.load_expected(dump)


@pytest.mark.parametrize("case", cloud_cases(*behaviour.FEATURE_KINDS), ids=case_id)
async def test_poll_updates_feature(mocked_bridge, case):
    """A poll with a new value updates one feature and notifies subscribers."""
    raw = await discover(mocked_bridge, case.dump)
    device = raw_device(raw, case)
    changes = possible_changes(device, case)
    assert changes
    for change in changes:
        raw_state(device, case.function)["value"] = change.state
        seen = record_events(mocked_bridge._controllers[case.controller])
        await poll(mocked_bridge, raw)
        assert (EventType.RESOURCE_UPDATED, case.resource_id) in seen
        assert_only_feature_changed(mocked_bridge, case, after_change(case, change))


@pytest.mark.parametrize(
    "case",
    [
        case
        for case in cloud_cases(*behaviour.FEATURE_KINDS)
        if case.function[0] not in SYSTEM_STATES
    ],
    ids=case_id,
)
async def test_push_updates_feature(mocked_bridge, case):
    """A Conclave push of one attribute has the same effect as a poll."""
    raw = await discover(mocked_bridge, case.dump)
    device = raw_device(raw, case)
    change = possible_changes(device, case)[0]
    seen = record_events(mocked_bridge._controllers[case.controller])
    assert await apply_attr_change(
        mocked_bridge,
        {
            "id": device["deviceId"],
            "attribute": {"id": change.attribute_id, "value": change.attribute_value},
        },
    )
    await mocked_bridge.async_block_until_done()
    assert (EventType.RESOURCE_UPDATED, case.resource_id) in seen
    assert_only_feature_changed(mocked_bridge, case, after_change(case, change))


@pytest.mark.parametrize("case", cloud_cases("numbers", "selects"), ids=case_id)
async def test_write_feature(mocked_bridge, mocker, case):
    """Setting a value sends one state to the parent device and updates the model."""
    raw = await discover(mocked_bridge, case.dump)
    device = raw_device(raw, case)
    change = possible_changes(device, case)[0]
    requests = mock_put(mocked_bridge, mocker)
    controller = mocked_bridge._controllers[case.controller]

    await controller.set_state(
        case.resource_id, **{case.kind: {case.feature_key: change.state}}
    )
    await mocked_bridge.async_block_until_done()

    assert [(url, sent_values(body)) for url, body in requests] == [
        (state_url(device["id"]), [(*case.function, change.state)])
    ]
    assert_only_feature_changed(mocked_bridge, case, after_change(case, change))


def mock_put(bridge, mocker) -> list[tuple[str, dict]]:
    """Accept every state write like the cloud does and record the requests."""
    requests: list[tuple[str, dict]] = []

    async def request(method, url, **kwargs):
        assert method == "put"
        requests.append((url, kwargs["json"]))
        response = mocker.AsyncMock()
        response.status = 200
        response.json.return_value = copy.deepcopy(kwargs["json"])
        return response

    mocker.patch.object(bridge, "request", side_effect=request)
    return requests


def state_url(metadevice_id: str) -> str:
    """Return the endpoint that accepts state writes for a device."""
    return (
        "https://api2.afero.net/v1/accounts/mocked-account-id/"
        f"metadevices/{metadevice_id}/state"
    )


def sent_values(body: dict) -> list[tuple[str, str | None, Any]]:
    """Return the states in a write request without their timestamps."""
    return [
        (state["functionClass"], state["functionInstance"], state["value"])
        for state in body["values"]
    ]


PANEL = "7f4e4c01-e799-45c5-9b1a-385433a78edc"
PANEL_SENSOR = f"{PANEL}-sensor-2"
PANEL_CONFIG = {"chirpMode": 0, "triggerType": 3, "bypassType": 0}


@pytest.mark.parametrize(
    ("function_class", "field", "value", "controller", "kind", "key", "expected"),
    [
        (
            "sensor-state",
            "batteryLevel",
            40,
            "devices",
            "sensors",
            "battery-level",
            {"value": 40, "unit": "%"},
        ),
        (
            "sensor-state",
            "tampered",
            1,
            "security_systems_sensors",
            "binary_sensors",
            "tampered|None",
            {"current_value": "On", "is_on": True},
        ),
        (
            "sensor-state",
            "triggered",
            0,
            "security_systems_sensors",
            "binary_sensors",
            "triggered|None",
            {"current_value": "Off", "is_on": False},
        ),
        (
            "sensor-config",
            "chirpMode",
            1,
            "security_systems_sensors",
            "selects",
            "chirpMode|None",
            {"selected": "On", "selects": ["Off", "On"], "name": "Chime"},
        ),
        (
            "sensor-config",
            "triggerType",
            1,
            "security_systems_sensors",
            "selects",
            "triggerType|None",
            {
                "selected": "Home",
                "selects": ["Away", "Home", "Home/Away", "Off"],
                "name": "Alarming State",
            },
        ),
        (
            "sensor-config",
            "bypassType",
            4,
            "security_systems_sensors",
            "selects",
            "bypassType|None",
            {
                "selected": "On",
                "selects": ["Manual", "Off", "On"],
                "name": "Bypass",
            },
        ),
    ],
)
async def test_poll_updates_panel_sensor(
    mocked_bridge, function_class, field, value, controller, kind, key, expected
):
    """One field of a panel object updates one feature of the split sensor."""
    raw = await discover(mocked_bridge, "security-system.json")
    device = next(dev for dev in raw if dev["id"] == PANEL)
    state = raw_state(device, (function_class, "sensor-2"))
    next(iter(state["value"].values()))[field] = value
    seen = record_events(mocked_bridge._controllers[controller])
    await poll(mocked_bridge, raw)
    assert seen == [(EventType.RESOURCE_UPDATED, PANEL_SENSOR)]
    assert_only_feature_changed(
        mocked_bridge,
        Case("security-system.json", controller, PANEL_SENSOR, kind, key),
        expected,
    )


@pytest.mark.parametrize(
    ("field", "selected", "sent"),
    [("chirpMode", "On", 1), ("triggerType", "Away", 2), ("bypassType", "Manual", 1)],
)
async def test_write_panel_sensor(mocked_bridge, mocker, field, selected, sent):
    """Setting one select sends the whole object with the other fields unchanged."""
    await discover(mocked_bridge, "security-system.json")
    requests = mock_put(mocked_bridge, mocker)
    controller = mocked_bridge.security_systems_sensors
    await controller.set_state(PANEL_SENSOR, selects={(field, None): selected})
    await mocked_bridge.async_block_until_done()
    assert [(url, sent_values(body)) for url, body in requests] == [
        (
            state_url(PANEL),
            [
                (
                    "sensor-config",
                    "sensor-2",
                    {"security-sensor-config-v2": PANEL_CONFIG | {field: sent}},
                )
            ],
        )
    ]
    selects = controller[PANEL_SENSOR].selects
    assert selects[(field, None)].selected == selected
