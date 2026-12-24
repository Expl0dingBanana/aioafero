"""What the cloud sends: a device dump going to a new device dump.

However a device gets into a state, it has to end up the same as a device that is found
in that state. That holds for the values that the functions in the dumps list, whether
they come in a poll or as a push, and for what owners did with their devices. Of a range,
only the ends are tried. Objects are only polled, see ``other_values``.

``tests/v1/data/device_sequences/`` holds the states from dumps that owners took one
after another while changing things: arming the alarm, removing a sensor and adding it
again, switching a thermostat from heat to fan. Each step lists what differs from the
device in a committed dump. ``scripts/make_sequence.py`` writes these files.
"""

from collections import Counter
from collections.abc import Iterator
import copy
import json
import logging
from pathlib import Path
from typing import Any, NamedTuple

import pytest

from aioafero.v1.conclave.events import apply_attr_change
from aioafero.v1.controllers.event import EventType
from tests.v1 import dump_tools
from tests.v1.dump_tools import described, found, poll, report, wrong

pytestmark = pytest.mark.usefixtures("no_waiting")

SEQUENCES_DIR = Path(__file__).parent / "data" / "device_sequences"
SEQUENCES = {
    path.stem: json.loads(path.read_text())
    for path in sorted(SEQUENCES_DIR.glob("*.json"))
}
# What a sensor of a security system can report, with a number no one knows
SENSOR_FIELDS = {
    "sensor-state": {"triggered": (0, 1), "tampered": (0, 1), "missing": (0, 1)},
    "sensor-config": {
        "chirpMode": (0, 1),
        "triggerType": (0, 1, 2, 3),
        "bypassType": (0, 1, 4, 99),
    },
}


class Change(NamedTuple):
    """Another value for one state, and how a push reports it."""

    device: int
    place: int
    value: Any
    attribute: str | None = None
    encoded: str | None = None


def other_values(definition: dict, current: Any) -> Iterator[tuple]:
    """Yield the other values of a function, with the attribute that pushes each."""
    values = definition.get("values") or []
    if definition["type"] == "category":
        for option in values:
            if option["name"] != current:
                encoded = (option.get("deviceValues") or [{}])[0]
                yield option["name"], encoded.get("key"), encoded.get("value")
        return
    encoded = (values[0].get("deviceValues") or [{}])[0] if values else {}
    if definition["type"] == "boolean":
        yield not current, encoded.get("key"), str(int(not current))
    elif definition["type"] == "numeric":
        limits = values[0].get("range") or {}
        for value in (limits.get("min"), limits.get("max")):
            if value not in (None, current):
                yield value, encoded.get("key"), str(value)
    elif definition["functionClass"] == "color-rgb":
        yield ({"color-rgb": {"r": 10, "g": 20, "b": 30}},)
    elif definition["functionClass"] in SENSOR_FIELDS and current:
        ((key, fields),) = current.items()
        for field, options in SENSOR_FIELDS[definition["functionClass"]].items():
            for value in options:
                if value != fields[field]:
                    yield ({key: fields | {field: value}},)


def push_target(device: dict) -> tuple[str, str]:
    """Return what a push is matched to."""
    return device["deviceId"], device["description"]["device"]["deviceClass"]


def changes(raw: list[dict]) -> Iterator[Change]:
    """Yield everything the devices of a dump can report instead."""
    targets = Counter(push_target(device) for device in raw)
    for index, device in enumerate(raw):
        # A few dumps list a device twice. A push would reach both.
        listed_twice = targets[push_target(device)] > 1
        states = device["state"]["values"]
        places = {
            (state["functionClass"], state["functionInstance"]): place
            for place, state in enumerate(states)
        }
        if (place := places.get(("available", None))) is not None:
            yield Change(index, place, not states[place]["value"])
        for definition in device["description"]["functions"]:
            function = (definition["functionClass"], definition.get("functionInstance"))
            place = places.get(function)
            # The type of a heating system is read once
            if place is None or function[0] == "system-type":
                continue
            for value, *push in other_values(definition, states[place]["value"]):
                if value == "custom" and (function[0], "custom") not in places:
                    # The effect it stands for would be missing
                    continue
                yield Change(index, place, value, *([] if listed_twice else push))


def with_change(raw: list[dict], change: Change) -> list[dict]:
    """Return a new dump with one other value."""
    changed = list(raw)
    device = raw[change.device]
    changed[change.device] = device | {"state": copy.deepcopy(device["state"])}
    changed[change.device]["state"]["values"][change.place]["value"] = change.value
    return changed


def not_told(before: dict, after: dict, told: set, title: str) -> list[str]:
    """Return a line for every resource that changed without telling subscribers."""
    return [
        f"{title}: the subscribers of {name} {resource_id} were not told"
        for name, resources in after.items()
        for resource_id, resource in resources.items()
        if before.get(name, {}).get(resource_id, resource) != resource
        and (name, resource_id) not in told
    ]


@pytest.fixture(autouse=True)
def no_errors(caplog):
    """Everything here is something a device can report, so nothing may fail."""
    yield
    # caplog.records is empty again by now
    records = caplog.get_records("call")
    assert [rec.getMessage() for rec in records if rec.levelno >= logging.ERROR] == []


@pytest.mark.parametrize("dump", dump_tools.dump_names())
async def test_every_value(mocked_bridge, dump):
    """A new value in a poll or a push has the same result as finding it there."""
    raw = dump_tools.raw_from_dump(dump)
    old = await found(mocked_bridge, raw)
    told = set()
    problems = []
    for name, controller in dump_tools.controller_names(mocked_bridge).items():
        controller.subscribe(
            lambda _, item, name=name: told.add((name, item.id)),
            event_filter=(EventType.RESOURCE_ADDED, EventType.RESOURCE_UPDATED),
        )

    for change in changes(raw):
        state = raw[change.device]["state"]["values"][change.place]
        title = f"{state['functionClass']} {state['functionInstance']}={change.value}"
        new_raw = with_change(raw, change)
        new = await found(mocked_bridge, new_raw)

        await poll(mocked_bridge, raw)
        problems += wrong(described(mocked_bridge), old, f"{title}, and back")
        told.clear()
        await poll(mocked_bridge, new_raw)
        problems += wrong(described(mocked_bridge), new, title)
        problems += not_told(old, new, told, title)

        if change.attribute is None:
            continue
        await found(mocked_bridge, raw)
        attribute = {"id": change.attribute, "value": change.encoded}
        device_id = raw[change.device]["deviceId"]
        told.clear()
        await apply_attr_change(
            mocked_bridge, {"id": device_id, "attribute": attribute}
        )
        await dump_tools.settle(mocked_bridge)
        problems += wrong(described(mocked_bridge), new, f"{title}, pushed")
        problems += not_told(old, new, told, f"{title}, pushed")
    report(problems)


@pytest.mark.parametrize("dump", dump_tools.dump_names())
async def test_same_poll_is_silent(mocked_bridge, dump):
    """Polling the same data again changes nothing and tells nobody."""
    raw = dump_tools.raw_from_dump(dump)
    old = await found(mocked_bridge, raw)
    told = []
    for controller in dump_tools.controller_names(mocked_bridge).values():
        controller.subscribe(lambda evt_type, item: told.append((evt_type, item)))
    await poll(mocked_bridge, raw)
    assert told == []
    report(wrong(described(mocked_bridge), old, dump))


def steps_of(sequence: dict[str, Any]) -> list[list[dict]]:
    """Return the new dump of every step."""
    raw = dump_tools.raw_from_dump(sequence["dump"])
    steps = []
    for step in sequence["steps"]:
        replaced = {tuple(function) for function in step["missing"]} | {
            (change["functionClass"], change["functionInstance"])
            for change in step["changes"]
        }
        device = raw[sequence["device"]]
        states = [
            state
            for state in device["state"]["values"]
            if (state["functionClass"], state["functionInstance"]) not in replaced
        ] + [{"lastUpdateTime": 0, **change} for change in step["changes"]]
        changed = list(raw)
        changed[sequence["device"]] = device | {"state": {"values": states}}
        steps.append(changed)
    return steps


@pytest.mark.parametrize("name", SEQUENCES)
async def test_sequence(mocked_bridge, name):
    """From any state of an owner, polls lead through all the others and back."""
    steps = steps_of(SEQUENCES[name])
    expected = [await found(mocked_bridge, raw) for raw in steps]
    problems = []
    for start in range(len(steps)):
        await found(mocked_bridge, steps[start])
        for step in [*range(start + 1, len(steps)), *range(start + 1)]:
            await poll(mocked_bridge, steps[step])
            title = f"from step {start} to {step}"
            problems += wrong(described(mocked_bridge), expected[step], title)
    report(problems)
