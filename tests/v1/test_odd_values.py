"""One odd value from the cloud costs a device no more than the time until it is gone.

Every state in the dumps is replaced by something the cloud does not document: null, an
unknown text, another type, an empty object, or no state at all. That happens once
while the device is known, and once when it is discovered.
"""

from collections import defaultdict
from collections.abc import Iterator
import copy
from functools import lru_cache
import re
from typing import Any, NamedTuple

import pytest

from aioafero.v1 import AferoBridgeV1
from tests.v1 import device_actions as actions, device_behaviour as behaviour

ODD = "zz-unknown"
ABSENT = object()


class Case(NamedTuple):
    """An odd value for one state of one device."""

    device: int
    place: int
    name: str
    value: Any


def odd_values(value: Any) -> Iterator[Any]:
    """Yield what could be reported instead of a value."""
    yield None
    yield ABSENT
    yield ODD
    if isinstance(value, int | float) and not isinstance(value, bool):
        yield str(value)
    elif isinstance(value, dict):
        yield {}


@lru_cache
def cases() -> dict[str, list[Case]]:
    """Return the cases of each dump.

    A function of a device class is tried once, and so is one of ``sensor-1`` to
    ``sensor-30``.
    """
    found = defaultdict(list)
    seen = set()
    for dump in behaviour.dump_names():
        for index, device in enumerate(behaviour.raw_from_dump(dump)):
            device_class = device["description"]["device"]["deviceClass"]
            for place, state in enumerate(device["state"]["values"]):
                name = behaviour.key_name(
                    (state["functionClass"], state["functionInstance"])
                )
                for value in odd_values(state["value"]):
                    shown = "absent" if value is ABSENT else repr(value)
                    if shown == repr(str(state["value"])):
                        shown = "number as text"
                    key = (device_class, re.sub(r"\d+", "N", name), shown)
                    if key not in seen:
                        seen.add(key)
                        title = f"{device_class} {name} = {shown}"
                        found[dump].append(Case(index, place, title, value))
    return found


def with_odd_value(raw: list[dict], case: Case) -> list[dict]:
    """Return what the cloud sends with the odd value."""
    changed = list(raw)
    changed[case.device] = device = raw[case.device] | {
        "state": copy.deepcopy(raw[case.device]["state"])
    }
    states = device["state"]["values"]
    if case.value is ABSENT:
        del states[case.place]
    else:
        states[case.place]["value"] = case.value
    return changed


def resource_ids(bridge: AferoBridgeV1) -> set[tuple[str, str]]:
    """Return every resource by controller and id."""
    return {
        (name, resource.id)
        for name, controller in behaviour.controller_names(bridge).items()
        for resource in controller
    }


def of_others(ids: set[tuple[str, str]], raw: list[dict], case: Case) -> set:
    """Return the resources that are not part of the device with the odd value."""
    physical = raw[case.device]["deviceId"]
    family = tuple(dev["id"] for dev in raw if dev["deviceId"] == physical)
    return {(name, item) for name, item in ids if not item.startswith(family)}


async def poll(bridge: AferoBridgeV1, raw: list[dict]) -> None:
    """Process one poll. The library changes states and children, so copy those."""
    await bridge.events.generate_events_from_data(
        [
            device
            | {
                "state": copy.deepcopy(device["state"]),
                "children": list(device["children"]),
            }
            for device in raw
        ]
    )
    await actions.settle(bridge)
    # They are all done, and would be waited for again and again
    bridge._adhoc_tasks.clear()


@pytest.fixture(autouse=True)
def no_waiting(mocker):
    """Do not sleep while the bridge waits for its own event queue."""
    mocker.patch("asyncio.sleep", actions.quick_sleep)


@pytest.mark.parametrize("dump", behaviour.dump_names())
async def test_odd_value_in_an_update(mocked_bridge, dump):
    """Nothing goes missing, and the next good poll repairs what changed."""
    raw = behaviour.raw_from_dump(dump)
    await poll(mocked_bridge, raw)
    good, ids = behaviour.describe_bridge(mocked_bridge), resource_ids(mocked_bridge)
    for case in cases()[dump]:
        await poll(mocked_bridge, with_odd_value(raw, case))
        others = of_others(ids, raw, case)
        assert others <= resource_ids(mocked_bridge), case.name
        await poll(mocked_bridge, raw)
        assert behaviour.describe_bridge(mocked_bridge) == good, case.name


@pytest.mark.parametrize("dump", behaviour.dump_names())
async def test_odd_value_at_discovery(mocked_bridge, dump):
    """The other devices are found, and the next good poll adds the one that is not."""
    raw = behaviour.raw_from_dump(dump)
    await poll(mocked_bridge, raw)
    ids = resource_ids(mocked_bridge)
    for case in cases()[dump]:
        await poll(mocked_bridge, [])
        await poll(mocked_bridge, with_odd_value(raw, case))
        others = of_others(ids, raw, case)
        assert others <= resource_ids(mocked_bridge), case.name
        await poll(mocked_bridge, raw)
        assert ids <= resource_ids(mocked_bridge), case.name
