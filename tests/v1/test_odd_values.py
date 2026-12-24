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
from tests.v1 import dump_tools
from tests.v1.dump_tools import poll, report, wrong

pytestmark = pytest.mark.usefixtures("no_waiting")

ODD = "zz-unknown"
ABSENT = object()
# Without the brightness of a zone, the light as a whole is taken for a zone. It is not
# removed when the brightness is there.
NOT_COMPLETED = {"light brightness|main = absent", "light brightness|trim = absent"}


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
    for dump in dump_tools.dump_names():
        for index, device in enumerate(dump_tools.raw_from_dump(dump)):
            device_class = device["description"]["device"]["deviceClass"]
            for place, state in enumerate(device["state"]["values"]):
                name = dump_tools.key_name(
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
        for name, controller in dump_tools.controller_names(bridge).items()
        for resource in controller
    }


def missing(ids: set[tuple[str, str]], bridge: AferoBridgeV1, title: str) -> list[str]:
    """Return a line for every resource that is gone."""
    gone = sorted(ids - resource_ids(bridge))
    return [f"{title}: {name} {resource_id} is gone" for name, resource_id in gone]


def failing(bridge: AferoBridgeV1, title: str) -> list[str]:
    """Return a line for every controller with a device that cannot be processed."""
    return [
        f"{title}: {name} fails on {sorted(controller._failing)}"
        for name, controller in dump_tools.controller_names(bridge).items()
        if controller._failing
    ]


def of_others(ids: set[tuple[str, str]], raw: list[dict], case: Case) -> set:
    """Return the resources that are not part of the device with the odd value."""
    physical = raw[case.device]["deviceId"]
    family = tuple(dev["id"] for dev in raw if dev["deviceId"] == physical)
    return {(name, item) for name, item in ids if not item.startswith(family)}


@pytest.mark.parametrize("dump", dump_tools.dump_names())
async def test_odd_value_in_an_update(mocked_bridge, dump):
    """Nothing goes missing, and the next good poll repairs what changed."""
    raw = dump_tools.raw_from_dump(dump)
    await poll(mocked_bridge, raw)
    good, ids = dump_tools.describe_bridge(mocked_bridge), resource_ids(mocked_bridge)
    problems = []
    for case in cases()[dump]:
        await poll(mocked_bridge, with_odd_value(raw, case))
        # Something that is not reported is gone, such as the sensor of an alarm
        expected = of_others(ids, raw, case) if case.value is ABSENT else ids
        problems += missing(expected, mocked_bridge, case.name)
        await poll(mocked_bridge, raw)
        repaired = dump_tools.describe_bridge(mocked_bridge)
        problems += wrong(repaired, good, f"{case.name}, and back")
    report(problems)


@pytest.mark.parametrize("dump", dump_tools.dump_names())
async def test_odd_value_at_discovery(mocked_bridge, dump):
    """The other devices are found, and the next good poll completes the odd one."""
    raw = dump_tools.raw_from_dump(dump)
    good = await dump_tools.found(mocked_bridge, raw)
    ids = resource_ids(mocked_bridge)
    problems = []
    for case in cases()[dump]:
        await poll(mocked_bridge, [])
        await poll(mocked_bridge, with_odd_value(raw, case))
        problems += missing(of_others(ids, raw, case), mocked_bridge, case.name)
        await poll(mocked_bridge, raw)
        title = f"{case.name}, and back"
        problems += missing(ids, mocked_bridge, title)
        problems += failing(mocked_bridge, title)
        if case.value in (None, ABSENT) and case.name not in NOT_COMPLETED:
            problems += wrong(dump_tools.described(mocked_bridge), good, title)
    report(problems)
