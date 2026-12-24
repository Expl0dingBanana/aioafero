"""Replay what device owners did, in the order they reported it.

``tests/v1/data/device_sequences/`` holds series of dumps of one device, taken by
its owner while changing things: arming the alarm, removing a sensor and adding it
again, switching a thermostat from heat to fan. Each step lists what differs from
the device in a committed dump.

Reaching a state through polls has to end the same as finding the device in it.
"""

import copy
from functools import lru_cache
import json
import logging
from pathlib import Path
from typing import Any

import pytest

from tests.v1 import device_behaviour as behaviour

SEQUENCES_DIR = Path(__file__).parent / "data" / "device_sequences"


@lru_cache
def load_sequence(name: str) -> dict[str, Any]:
    """Return a sequence. Shared: do not modify it."""
    return json.loads((SEQUENCES_DIR / f"{name}.json").read_text())


SEQUENCES = sorted(path.stem for path in SEQUENCES_DIR.glob("*.json"))
STARTS = [
    (name, start)
    for name in SEQUENCES
    for start in range(len(load_sequence(name)["steps"]))
]


def payloads(name: str) -> list[list[dict]]:
    """Return the discovery payload of every step."""
    sequence = load_sequence(name)
    base = behaviour.raw_from_dump(sequence["dump"])
    result = []
    for step in sequence["steps"]:
        raw = copy.deepcopy(base)
        changes = {
            (change["functionClass"], change["functionInstance"]): change
            for change in step["changes"]
        }
        gone = {tuple(function) for function in step["missing"]}
        states = raw[sequence["device"]]["state"]["values"]
        kept = [
            state
            for state in states
            if (state["functionClass"], state["functionInstance"])
            not in changes.keys() | gone
        ]
        states[:] = kept + [
            {"lastUpdateTime": 0, **change} for change in step["changes"]
        ]
        result.append(raw)
    return result


def described(bridge) -> dict[str, dict[str, Any]]:
    """Return every resource, without what depends on the past by design."""
    resources = behaviour.describe_bridge(bridge)
    for resource in resources.get("thermostats", {}).values():
        # The last mode that heated or cooled
        del resource["hvac_mode"]["previous_mode"]
    for resource in resources.get("security_systems", {}).values():
        # The panel leaves this out at times. It keeps its last value, and only
        # exists if it was there when the panel was found.
        resource["sensors"].pop("disarmed-by", None)
    return resources


async def poll(bridge, raw: list[dict]) -> dict[str, dict[str, Any]]:
    """Return every resource after a poll."""
    await bridge.events.generate_events_from_data(copy.deepcopy(raw))
    await bridge.async_block_until_done()
    return described(bridge)


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "start"), STARTS)
async def test_sequence(name, start, caplog):
    """From any step, polls lead through all the others and back."""
    steps = payloads(name)
    found = []
    for raw in steps:
        async with behaviour.offline_bridge() as bridge:
            found.append(await poll(bridge, raw))
    async with behaviour.offline_bridge() as bridge:
        assert await poll(bridge, steps[start]) == found[start]
        for step in [*range(start + 1, len(steps)), *range(start + 1)]:
            assert await poll(bridge, steps[step]) == found[step], f"step {step}"
    assert [rec for rec in caplog.records if rec.levelno >= logging.ERROR] == []


@pytest.mark.parametrize("name", SEQUENCES)
def test_steps_differ(name):
    """Every step of a sequence is a state of its own."""
    steps = load_sequence(name)["steps"]
    assert len(steps) > 1
    assert len({json.dumps(step, sort_keys=True) for step in steps}) == len(steps)
