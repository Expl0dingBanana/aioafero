"""Record what the main functions of every device in the dumps do.

For each device, ``tests/v1/data/device_actions/`` lists

* ``cloud``: which properties change when the cloud reports another state, first in a
  poll and then as a Conclave push, or that the device went offline,
* ``call``: what a controller method sends to the cloud, and what changes after it.

Every step starts from the state in the dump. Regenerate after an intended change,
and review the diff::

    uv run python -m tests.v1.device_actions --write
"""

import argparse
import asyncio
from collections.abc import Awaitable, Callable, Iterator
import copy
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

from aioafero.v1 import AferoBridgeV1
from aioafero.v1.conclave.events import apply_attr_change
from tests.v1 import device_behaviour as behaviour

ACTIONS_DIR = Path(__file__).parent / "data" / "device_actions"
# Enough to see that options are told apart without listing every effect
MAX_OPTIONS = 8

# What a sensor of a security system can report, with a number no one knows
SENSOR_FIELDS = {
    "sensor-state": {"triggered": (0, 1), "tampered": (0, 1), "missing": (0, 1)},
    "sensor-config": {
        "chirpMode": (0, 1),
        "triggerType": (0, 1, 2, 3),
        "bypassType": (0, 1, 4, 99),
    },
}

REAL_SLEEP = asyncio.sleep

PUSHED = ", pushed"

OPPOSITES = {"turn_on": "turn_off", "turn_off": "turn_on"}

type Step = tuple[str, list[str]]


def actions_path(dump: str) -> Path:
    """Return the committed recording of a dump."""
    return ACTIONS_DIR / Path(dump).with_suffix(".txt")


def render(value: Any) -> str:
    """Render a value on one line. A push has whole numbers where a poll has floats."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return json.dumps(value, sort_keys=True)


def function_name(function: dict) -> str:
    """Render the identifiers of a function or state."""
    instance = function.get("functionInstance")
    return function["functionClass"] + (f"|{instance}" if instance else "")


def differences(before: Any, after: Any, path: str = "") -> Iterator[str]:
    """Yield a line for every value that differs between two descriptions."""
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(before.keys() | after.keys()):
            yield from differences(
                before.get(key), after.get(key), f"{path} {key}".strip()
            )
    elif before != after:
        yield f"{path}: {render(before)} -> {render(after)}"


def other_states(definition: dict, current: Any) -> Iterator[tuple[Any, str, str]]:
    """Yield other states of a function, and the attribute that pushes each."""
    values = definition.get("values") or []
    if definition["type"] == "category":
        options = [option for option in values if option["name"] != current]
        for option in options[:MAX_OPTIONS]:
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
        yield {"color-rgb": {"r": 10, "g": 20, "b": 30}}, None, ""
    elif definition["functionClass"] in SENSOR_FIELDS and current:
        ((key, fields),) = current.items()
        for field, values in SENSOR_FIELDS[definition["functionClass"]].items():
            for value in values:
                if value != fields[field]:
                    yield {key: fields | {field: value}}, None, ""


async def quick_sleep(delay: float, *args: Any) -> None:
    """Yield instead of waiting while a bridge waits for its own event queue."""
    await REAL_SLEEP(0 if delay <= 0.01 else delay)


async def settle(bridge: AferoBridgeV1) -> None:
    """Wait for the queue, the tasks its events start, and the events those add."""
    for _ in range(3):
        await bridge.async_block_until_done()
        await REAL_SLEEP(0)


def light_calls(light: Any) -> Iterator[tuple[str, dict]]:
    """Yield the calls that make sense for a light."""
    yield "set_brightness", {"brightness": 42}
    if light.color_temperature:
        supported = sorted(light.color_temperature.supported)
        yield "set_color_temperature", {"temperature": supported[0]}
        yield "set_color_temperature", {"temperature": supported[-1]}
    if light.supports_color:
        yield "set_rgb", {"red": 10, "green": 20, "blue": 30}
    if light.supports_color_white:
        yield "set_white", {"brightness": 42}
    if light.effect:
        for effects in light.effect.effects.values():
            yield "set_effect", {"effect": min(effects)}
    for channel in sorted(light.channels, key=str):
        for on in (True, False):
            yield "set_state", {"on": on, "channel": channel}
        yield "set_state", {"on": True, "brightness": 42, "channel": channel}
    if light.color_individual:
        for slot in sorted(light.color_individual.slots):
            yield "activate_color_sequence_v2", {"slot": slot}
            yield "set_color_sequence_v2", {"slot": slot, "motion_speed": 7}


def climate_calls(climate: Any) -> Iterator[tuple[str, dict]]:
    """Yield the calls that make sense for a thermostat or portable AC."""
    for mode in sorted(climate.hvac_mode.supported_modes):
        yield "set_state", {"hvac_mode": mode}
    yield "set_state", {"target_temperature": 21}
    if getattr(climate, "fan_mode", None):
        for mode in sorted(climate.fan_mode.modes):
            yield "set_fan_mode", {"fan_mode": mode}
        yield "set_temperature_range", {"temp_low": 18, "temp_high": 25}


def humidity_calls(device: Any) -> Iterator[tuple[str, dict]]:
    """Yield the calls that make sense for a humidifier or dehumidifier."""
    for mode in sorted(device.mode.modes):
        yield "set_state", {"mode": mode}
    yield "set_state", {"target_humidity": 45}


def fan_calls(fan: Any) -> Iterator[tuple[str, dict]]:
    """Yield the calls that make sense for a fan."""
    for speed in (0, 34, 100):
        yield "set_speed", {"speed": speed}
    for forward in (True, False):
        yield "set_direction", {"forward": forward}
    for preset in (True, False):
        yield "set_preset", {"preset": preset}


def blinds_calls(blinds: Any) -> Iterator[tuple[str, dict]]:
    """Yield the calls that make sense for blinds."""
    for method in ("open", "close", "stop", "confirm_limit", "clear_limits"):
        yield method, {}
    yield "toggle_motor_direction", {}
    yield "set_position", {"position": 42}
    for direction in ("up", "down"):
        for fine in (True, False):
            yield "move", {"direction": direction, "fine": fine}
    for limit in ("top", "bottom"):
        yield "start_limit_setting", {"limit": limit}


def instance_calls(resource: Any, attribute: str) -> Iterator[tuple[str, dict]]:
    """Yield turning every outlet of a switch or valve on and off."""
    for instance in getattr(resource, attribute):
        for method in ("turn_on", "turn_off"):
            yield method, {"instance": instance}


CALLS: dict[str, Callable[[Any], Iterator[tuple[str, dict]]]] = {
    "blinds": blinds_calls,
    "dehumidifiers": humidity_calls,
    "fans": fan_calls,
    "humidifiers": humidity_calls,
    "lights": light_calls,
    "portable_acs": climate_calls,
    "switches": lambda switch: instance_calls(switch, "on"),
    "thermostats": climate_calls,
    "valves": lambda valve: instance_calls(valve, "open"),
}
TURNS_ON = ("dehumidifiers", "fans", "humidifiers", "lights")


def calls(name: str, resource: Any) -> Iterator[tuple[str, dict]]:
    """Yield the methods to call for a resource, and their arguments."""
    if name in TURNS_ON:
        yield "turn_on", {}
        yield "turn_off", {}
    if name in CALLS:
        yield from CALLS[name](resource)
    elif name == "locks":
        yield "lock", {}
        yield "unlock", {}
    elif name == "security_systems":
        for method in ("arm_home", "arm_away", "alarm_trigger"):
            yield method, {}
        yield "disarm", {"disarm_pin": 1234}


async def record(bridge: AferoBridgeV1, dump: str) -> list[Step]:
    """Run every step of a dump on an offline bridge."""
    raw = behaviour.raw_from_dump(dump)
    sent: list[str] = []
    dirty = True

    async def poll(data: list[dict]) -> None:
        await bridge.events.generate_events_from_data(copy.deepcopy(data))
        await settle(bridge)

    async def attempt(action: Awaitable) -> list[str]:
        """Return what an action sent, raised and changed."""
        nonlocal dirty
        raised = []
        try:
            await action
            await settle(bridge)
        except Exception as err:  # noqa: BLE001
            raised.append(f"raised {type(err).__name__}: {err}")
            # A failed event stays in the list and would raise again
            bridge._adhoc_tasks.clear()
            await settle(bridge)
        changed = differences(initial, behaviour.describe_bridge(bridge))
        outcome = [*sent, *raised, *changed]
        dirty = bool(outcome)
        return outcome

    async def reset() -> None:
        """Discover the devices again, unless the last action did nothing."""
        if dirty:
            await poll([])
            await poll(raw)
        sent.clear()

    async def cloud(method: str, url: str, **kwargs: Any) -> AsyncMock:
        """Accept a write by returning the states, like the cloud."""
        body = kwargs["json"]
        target = url.partition("/metadevices/")[2]
        sent.extend(
            f"sent {method} {target} {function_name(state)}={render(state['value'])}"
            for state in body["values"]
        )
        response = AsyncMock(status=200)
        response.json.return_value = copy.deepcopy(body)
        return response

    async def states_of(device_id: str) -> list:
        return copy.deepcopy(bridge.get_afero_device(device_id).states)

    steps: list[Step] = []
    with (
        patch.object(bridge, "request", side_effect=cloud),
        patch.object(bridge, "fetch_device_states", side_effect=states_of),
        patch("aioafero.v1.controllers.security_system.UPDATE_TIME", 0),
        patch("asyncio.sleep", quick_sleep),
    ):
        await reset()
        initial = behaviour.describe_bridge(bridge)
        for index, device in enumerate(raw):
            for state in device["state"]["values"]:
                if state["functionClass"] != "available":
                    continue
                changed = copy.deepcopy(raw)
                for other in changed[index]["state"]["values"]:
                    if other["functionClass"] == "available":
                        other["value"] = not state["value"]
                await reset()
                title = f"cloud {device['id']} available={render(not state['value'])}"
                steps.append((title, await attempt(poll(changed))))
                back = await attempt(poll(raw))
                assert back == [], f"{title} is undone when the cloud undoes it"
            for definition in device["description"]["functions"]:
                name = function_name(definition)
                position = next(
                    (
                        place
                        for place, state in enumerate(device["state"]["values"])
                        if function_name(state) == name
                    ),
                    None,
                )
                if position is None:
                    continue
                current = device["state"]["values"][position]["value"]
                for value, attribute, encoded in other_states(definition, current):
                    changed = copy.deepcopy(raw)
                    changed[index]["state"]["values"][position]["value"] = value
                    await reset()
                    polled = await attempt(poll(changed))
                    title = f"cloud {device['id']} {name}={render(value)}"
                    steps.append((title, polled))
                    if attribute is None:
                        continue
                    await reset()
                    push = {
                        "id": device["deviceId"],
                        "attribute": {"id": attribute, "value": encoded},
                    }
                    pushed = await attempt(apply_attr_change(bridge, push))
                    steps.append((title + PUSHED, pushed))
        await reset()
        plan = [
            (name, resource.id, method, kwargs)
            for name, controller in behaviour.controller_names(bridge).items()
            for resource in sorted(controller, key=lambda item: item.id)
            for method, kwargs in calls(name, resource)
        ]
        for name, resource_id, method, kwargs in plan:
            await reset()
            action = getattr(bridge._controllers[name], method)
            arguments = ", ".join(f"{key}={val!r}" for key, val in kwargs.items())
            title = f"call {name} {resource_id} {method}({arguments})"
            outcome = await attempt(action(resource_id, **kwargs))
            steps.append((title, outcome))
            if outcome or method not in OPPOSITES:
                continue
            # It is already in that state, so start from the other one
            opposite = OPPOSITES[method]
            await getattr(bridge._controllers[name], opposite)(resource_id)
            await settle(bridge)
            sent.clear()
            dirty = True
            await action(resource_id)
            steps.append((f"{title} after {opposite}", [*sent]))
    return steps


def format_steps(steps: list[Step]) -> str:
    """Render a recording. A push is only listed if it differs from the poll."""
    lines = []
    previous = None
    for title, outcome in steps:
        if not title.endswith(PUSHED) or outcome != previous:
            lines.append(title)
            lines.extend(f"  {line}" for line in outcome or ["nothing"])
        previous = outcome
    return "\n".join(lines) + "\n"


async def write_all() -> None:
    """Rewrite the recording of every dump."""
    ACTIONS_DIR.mkdir(parents=True, exist_ok=True)
    for dump in behaviour.dump_names():
        async with behaviour.offline_bridge() as bridge:
            actions_path(dump).write_text(format_steps(await record(bridge, dump)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", required=True)
    parser.parse_args()
    asyncio.run(write_all())
