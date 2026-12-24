"""Load device dumps, and describe what a caller of the bridge sees of them."""

import asyncio
from collections.abc import Iterator
import copy
import dataclasses
from enum import Enum
from pathlib import Path
from typing import Any

import pytest

from aioafero.v1 import AferoBridgeV1
from tests.v1 import utils

DUMPS_DIR = Path(__file__).parent / "device_dumps"
FEATURE_KINDS = ("numbers", "selects", "sensors", "binary_sensors")
# Bulky discovery input that is copied through untouched.
SKIPPED_INFORMATION = ("functions", "children")

REAL_SLEEP = asyncio.sleep


def dump_names() -> list[str]:
    """Return the file name of every device dump."""
    return sorted(path.name for path in DUMPS_DIR.glob("*.json"))


def raw_from_dump(file_name: str) -> list[dict]:
    """Return a dump as the cloud sends it, capabilities included."""
    raw = []
    for device in utils.create_devices_from_data(file_name):
        entry = utils.create_hs_raw_from_device(device)
        entry["capabilities"] = [cap.raw_dump() for cap in device.capabilities]
        raw.append(entry)
    return raw


def key_name(key: Any) -> str:
    """Return the key of a feature as text."""
    if isinstance(key, tuple):
        return "|".join(str(part) for part in key)
    return str(key)


def plain(value: Any) -> Any:
    """Convert a model value into data that can be compared and shown."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            field.name: plain(getattr(value, field.name))
            for field in dataclasses.fields(value)
        }
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {key_name(key): plain(val) for key, val in sorted_items(value)}
    if isinstance(value, set | frozenset):
        return sorted((plain(item) for item in value), key=str)
    if isinstance(value, list | tuple):
        return [plain(item) for item in value]
    return value


def sorted_items(value: dict) -> list[tuple[Any, Any]]:
    """Return dictionary items in a stable order."""
    return sorted(value.items(), key=lambda item: key_name(item[0]))


def describe_features(resource: Any) -> dict[str, dict[str, dict]]:
    """Return what a caller can read from the numbers, selects and sensors."""
    return {
        "numbers": {
            key_name(key): {
                "value": number.value,
                "min": number.min,
                "max": number.max,
                "step": number.step,
                "name": number.name,
                "unit": number.unit,
            }
            for key, number in sorted_items(resource.numbers or {})
        },
        "selects": {
            key_name(key): {
                "selected": select.selected,
                "selects": plain(select.selects),
                "name": select.name,
            }
            for key, select in sorted_items(resource.selects or {})
        },
        "sensors": {
            key: {"value": sensor.value, "unit": sensor.unit}
            for key, sensor in sorted_items(resource.sensors or {})
        },
        "binary_sensors": {
            key: {"current_value": sensor.current_value, "is_on": sensor.value}
            for key, sensor in sorted_items(resource.binary_sensors or {})
        },
    }


def describe_resource(resource: Any) -> dict[str, Any]:
    """Return everything a caller can read from one resource."""
    described: dict[str, Any] = {
        "metadevice": resource.split.parent_id if resource.split else resource.id
    }
    for field in dataclasses.fields(resource):
        if field.name in FEATURE_KINDS or field.name == "_id":
            continue
        value = getattr(resource, field.name)
        if field.name == "device_information":
            value = {
                info.name: getattr(value, info.name)
                for info in dataclasses.fields(value)
                if info.name not in SKIPPED_INFORMATION
            }
        described[field.name] = plain(value)
    return described | describe_features(resource)


def controller_names(bridge: AferoBridgeV1) -> dict[str, Any]:
    """Return every controller by the bridge attribute callers use."""
    return dict(sorted(bridge._controllers.items()))


def describe_bridge(bridge: AferoBridgeV1) -> dict[str, dict[str, Any]]:
    """Return every resource on every controller, by controller and id."""
    described = {}
    for name, controller in controller_names(bridge).items():
        resources = {
            resource.id: describe_resource(resource)
            for resource in sorted(controller, key=lambda item: item.id)
        }
        if resources:
            described[name] = resources
    return described


def differences(before: Any, after: Any, path: str = "") -> Iterator[str]:
    """Yield a line for every value that differs between two descriptions."""
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(before.keys() | after.keys()):
            yield from differences(
                before.get(key), after.get(key), f"{path} {key}".strip()
            )
    elif before != after:
        yield f"{path}: {before!r} -> {after!r}"


async def quick_sleep(delay: float, *args: Any) -> None:
    """Yield instead of waiting while a bridge waits for its own event queue."""
    await REAL_SLEEP(0 if delay <= 0.01 else delay)


async def settle(bridge: AferoBridgeV1) -> None:
    """Wait for the queue, the tasks its events start, and the events those add."""
    for _ in range(3):
        await bridge.async_block_until_done()
        await REAL_SLEEP(0)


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
    await settle(bridge)
    # A bridge does this every second, in a task that is not running here
    bridge._adhoc_tasks.clear()


def described(bridge: AferoBridgeV1) -> dict[str, dict[str, Any]]:
    """Return every resource, without what depends on the past by design."""
    resources = describe_bridge(bridge)
    for name in ("portable_acs", "thermostats"):
        for resource in resources.get(name, {}).values():
            # The last mode that heated or cooled
            del resource["hvac_mode"]["previous_mode"]
    for resource in resources.get("security_systems", {}).values():
        # The panel leaves this out at times. It keeps its last value, and exists
        # once the panel has reported it.
        resource["sensors"].pop("disarmed-by", None)
    return resources


async def found(bridge: AferoBridgeV1, raw: list[dict]) -> dict[str, dict[str, Any]]:
    """Return every resource when the devices are discovered."""
    await poll(bridge, [])
    await poll(bridge, raw)
    return described(bridge)


def wrong(actual: dict, expected: dict, title: str) -> list[str]:
    """Return a line for every value that is not as expected."""
    return [f"{title}: {line}" for line in differences(expected, actual)]


def report(problems: list[str]) -> None:
    """Fail with everything that is wrong with a dump, not only the first."""
    if problems:
        pytest.fail("\n".join([f"{len(problems)} problems", *problems]), pytrace=False)
