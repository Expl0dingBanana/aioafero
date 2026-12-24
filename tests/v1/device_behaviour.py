"""Record what every device dump looks like to a user of the bridge.

The committed files in ``tests/v1/data/device_behaviour/`` are the contract that
``test_device_behaviour.py`` checks. Regenerate them after an intended change::

    uv run python -m tests.v1.device_behaviour --write

and review the diff: every changed line is a change callers can see.
"""

import argparse
import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import dataclasses
from enum import Enum
from functools import lru_cache
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import aiohttp

from aioafero.v1 import AferoBridgeV1
from aioafero.v1.auth import TokenData
from tests.v1 import utils

DUMPS_DIR = Path(__file__).parent / "device_dumps"
EXPECTED_DIR = Path(__file__).parent / "data" / "device_behaviour"
FEATURE_KINDS = ("numbers", "selects", "sensors", "binary_sensors")
# Bulky discovery input that is copied through untouched.
SKIPPED_INFORMATION = ("functions", "children")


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
    """Render a feature key as a JSON object key."""
    if isinstance(key, tuple):
        return "|".join(str(part) for part in key)
    return str(key)


def plain(value: Any) -> Any:
    """Convert a model value into deterministic JSON data."""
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
    """Return the numbers, selects and sensors of a resource.

    Only what a caller relies on is recorded, so internal fields can be added to
    the feature classes without touching the expected files.
    """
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


@lru_cache
def load_expected(dump: str) -> dict[str, dict[str, Any]]:
    """Return the committed description of a dump. Shared: do not modify it."""
    return json.loads((EXPECTED_DIR / dump).read_text())


@asynccontextmanager
async def offline_bridge() -> AsyncIterator[AferoBridgeV1]:
    """Yield a bridge that cannot reach the network."""
    async with aiohttp.ClientSession() as session:
        bridge = AferoBridgeV1("user", "mock-refresh-token", session)
        bridge._account_id = "mocked-account-id"
        bridge.set_token_data(TokenData("token", "access", "refresh", expiration=2**40))
        with (
            patch.object(bridge.events, "initialize_discovery"),
            patch.object(bridge.events, "_first_poll_completed", new=True),
            patch.object(bridge, "fetch_discovery_data", AsyncMock(return_value=[])),
            patch.object(bridge, "request", AsyncMock()),
        ):
            await bridge.initialize()
            # Controllers register their split callbacks in background jobs.
            await bridge.async_block_until_done()
            yield bridge
            await bridge.close()


async def build(dump: str) -> dict[str, dict[str, Any]]:
    """Discover a dump on an offline bridge."""
    async with offline_bridge() as bridge:
        await bridge.events.generate_events_from_data(raw_from_dump(dump))
        await bridge.async_block_until_done()
        return describe_bridge(bridge)


async def write_all() -> None:
    """Rewrite the committed description of every dump."""
    EXPECTED_DIR.mkdir(parents=True, exist_ok=True)
    for dump in dump_names():
        described = await build(dump)
        (EXPECTED_DIR / dump).write_text(json.dumps(described, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", required=True)
    parser.parse_args()
    asyncio.run(write_all())
