"""What we send: using every control of every device in the dumps.

There is no list of expected requests. Each has to follow these rules:

* it goes to the device that has the function,
* the function list of that device has the function and the value,
* it is only left out if the device already is what the caller asks for,
* the model then shows what was asked, and equals a device that reports what was sent.

A failure names the control and what it sent. Whether a device does what it is told is
up to the people who own one.
"""

from collections.abc import Callable, Iterator
import copy
from typing import Any, NamedTuple

import pytest

from aioafero.v1.models.features import CurrentPositionEnum
from tests.v1 import dump_tools
from tests.v1.dump_tools import described, found, poll, report, wrong

pytestmark = pytest.mark.usefixtures("no_waiting")

# Commands that nothing reports back, and that no list describes
UNLISTED = {"disarm", "siren-action"}


class Request(NamedTuple):
    """A write, with the states as (functionClass, functionInstance, value)."""

    device_id: str
    states: list[tuple[str, str | None, Any]]


class Control(NamedTuple):
    """A method to call, and how to tell from the model that it was done."""

    method: str
    arguments: dict[str, Any]
    # Commands such as stopping the blinds do not show, and are always sent
    done: Callable[[Any], bool] | None = None


@pytest.fixture
def sent(mocked_bridge, mocker) -> list[Request]:
    """Accept every write, and return what was sent."""
    requests = []

    async def request(method, url, **kwargs):
        assert method == "put"
        account, _, target = url.partition("/metadevices/")
        assert account == "https://api2.afero.net/v1/accounts/mocked-account-id"
        device_id, _, endpoint = target.partition("/")
        assert endpoint == "state"
        body = kwargs["json"]
        assert body["metadeviceId"] == device_id
        requests.append(
            Request(
                device_id,
                [
                    (state["functionClass"], state["functionInstance"], state["value"])
                    for state in body["values"]
                ],
            )
        )
        response = mocker.AsyncMock()
        response.status = 200
        response.json.return_value = copy.deepcopy(body)
        return response

    mocker.patch.object(mocked_bridge, "request", side_effect=request)
    return requests


def functions_of(raw: list[dict]) -> dict[str, dict[tuple, dict]]:
    """Return the function list of every device, by its ID."""
    functions = {}
    for device in raw:
        functions[device["id"]] = {
            (item["functionClass"], item.get("functionInstance")): item
            for item in device["description"]["functions"]
        }
        for item in device["capabilities"]:
            # The same function, with its limits in the unit the dump was taken in
            key = (item["functionClass"], item.get("functionInstance"))
            if key in functions[device["id"]] and item.get("range"):
                functions[device["id"]][key] = item | {"values": [item]}
    return functions


def states_of(raw: list[dict], device_id: str) -> dict[tuple, Any]:
    """Return what a device in a dump reports."""
    (device,) = (device for device in raw if device["id"] == device_id)
    return {
        (state["functionClass"], state["functionInstance"]): state["value"]
        for state in device["state"]["values"]
    }


def shape(value: Any) -> Any:
    """Return the fields of an object, without their values."""
    if isinstance(value, dict):
        return {key: shape(item) for key, item in value.items()}
    if isinstance(value, list):
        return [shape(item) for item in value[:1]]
    return None


def allowed(definition: dict, value: Any, reported: Any) -> bool:
    """Return if a device lists this value for a function."""
    if definition["type"] == "category":
        return value in [option["name"] for option in definition["values"]]
    if definition["type"] == "numeric":
        if definition["functionClass"] == "color-temperature":
            # The cloud reports a number, and has always been sent text
            if not isinstance(value, str):
                return False
            value = int(value)
        limits = definition["values"][0]["range"]
        steps = (value - limits["min"]) / (limits.get("step") or 1)
        return (
            limits["min"] <= value <= limits["max"] and abs(steps - round(steps)) < 0.01
        )
    if definition["type"] == "object" and reported:
        # Nothing lists what goes in an object, but the device reports one
        return shape(value) == shape(reported)
    return definition["functionClass"] in UNLISTED


def broken_rules(
    request: Request,
    device_id: str,
    functions: dict[tuple, dict],
    reported: dict[tuple, Any],
) -> Iterator[str]:
    """Yield what is wrong with a request."""
    if request.device_id != device_id:
        yield f"went to {request.device_id}"
    if not request.states:
        yield "has no states"
    for *function, value in request.states:
        key = tuple(function)
        if key not in functions:
            yield f"the device has no {key}"
        elif not allowed(functions[key], value, reported.get(key)):
            yield f"the device does not list {value!r} for {key}"


def with_sent(raw: list[dict], requests: list[Request]) -> list[dict]:
    """Return the next dump, if the devices do what they were told."""
    raw = copy.deepcopy(raw)
    for request in requests:
        (device,) = (device for device in raw if device["id"] == request.device_id)
        for function_class, instance, value in request.states:
            new = {
                "functionClass": function_class,
                "functionInstance": instance,
                "value": value,
                "lastUpdateTime": 0,
            }
            device["state"]["values"] = [
                state
                for state in device["state"]["values"]
                if (state["functionClass"], state["functionInstance"])
                != (function_class, instance)
            ] + [new]
    return raw


def shows_white(light: Any) -> bool:
    """Return if a light is white at 42%."""
    if not light.channels:
        return light.color_mode.mode == "white" and light.brightness == 42
    # The color channel stays as it is
    mode = "mixed" if light.channels["color"].on else "white"
    return light.color_mode.mode == mode and light.channels["white"].brightness == 42


def light_controls(light: Callable[[], Any]) -> Iterator[Control]:
    """Yield the controls of a light."""
    if light().on:
        yield Control("turn_off", {}, lambda item: not item.is_on)
        yield Control("turn_on", {}, lambda item: item.is_on)
    # With channels, the brightness is that of a channel
    if light().dimming and not light().channels:
        supported = light().dimming.supported
        for value in (supported[0], supported[-1]):
            yield Control(
                "set_brightness",
                {"brightness": value},
                lambda item, value=value: item.brightness == value,
            )
    if light().color_temperature:
        supported = sorted(light().color_temperature.supported)
        for value in (supported[0], supported[-1]):
            yield Control(
                "set_color_temperature",
                {"temperature": value},
                lambda item, value=value: item.color_temperature.temperature == value,
            )
    if light().color:
        yield Control(
            "set_rgb",
            {"red": 10, "green": 20, "blue": 30},
            lambda item: (
                (item.color.red, item.color.green, item.color.blue) == (10, 20, 30)
            ),
        )
    if light().supports_color_white:
        yield Control(
            "set_white",
            {"brightness": 42},
            shows_white,
        )
    if light().effect:
        for effects in light().effect.effects.values():
            for effect in sorted(effects):
                yield Control(
                    "set_effect",
                    {"effect": effect},
                    lambda item, effect=effect: item.effect.effect == effect,
                )
    for channel in sorted(light().channels, key=str):
        for on in (False, True):
            yield Control(
                "set_state",
                {"on": on, "channel": channel},
                lambda item, on=on, channel=channel: item.channels[channel].on is on,
            )
        for value in (1, 100):
            yield Control(
                "set_state",
                {"on": True, "brightness": value, "channel": channel},
                lambda item, value=value, channel=channel: (
                    item.channels[channel].brightness == value
                ),
            )
    if light().color_individual:
        for slot in sorted(light().color_individual.slots):
            yield Control(
                "activate_color_sequence_v2",
                {"slot": slot},
                lambda item, slot=slot: item.color_individual.slot == slot,
            )
            yield Control(
                "set_color_sequence_v2",
                {"slot": slot, "motion_speed": 7},
                lambda item, slot=slot: item.color_sequence_v2[slot].motion_speed == 7,
            )


def climate_controls(climate: Callable[[], Any]) -> Iterator[Control]:
    """Yield the controls of a thermostat or a portable AC."""
    for mode in sorted(climate().hvac_mode.supported_modes):
        yield Control(
            "set_state",
            {"hvac_mode": mode},
            lambda item, mode=mode: item.hvac_mode.mode == mode,
        )
        if climate().target_temperature is None:
            continue
        for value in (
            climate().target_temperature_min,
            climate().target_temperature_max,
        ):
            yield Control(
                "set_state",
                {"target_temperature": value},
                lambda item, value=value: item.target_temperature == value,
            )
    if climate().supports_fan_mode:
        for mode in sorted(climate().fan_mode.modes):
            yield Control(
                "set_fan_mode",
                {"fan_mode": mode},
                lambda item, mode=mode: item.fan_mode.mode == mode,
            )
    if climate().supports_temperature_range:
        yield Control(
            "set_temperature_range",
            {"temp_low": 18, "temp_high": 25},
            lambda item: item.target_temperature_range == (18, 25),
        )


def humidity_controls(device: Callable[[], Any]) -> Iterator[Control]:
    """Yield the controls of a humidifier or a dehumidifier."""
    yield Control("turn_off", {}, lambda item: not item.on.on)
    yield Control("turn_on", {}, lambda item: item.on.on)
    for mode in sorted(device().mode.modes):
        yield Control(
            "set_state",
            {"mode": mode},
            lambda item, mode=mode: item.mode.mode == mode,
        )
    for value in (device().target_humidity.min, device().target_humidity.max):
        yield Control(
            "set_state",
            {"target_humidity": value},
            lambda item, value=value: item.target_humidity.value == value,
        )


def fan_controls(fan: Callable[[], Any]) -> Iterator[Control]:
    """Yield the controls of a fan."""
    yield Control("turn_off", {}, lambda item: not item.is_on)
    yield Control("turn_on", {}, lambda item: item.is_on)
    if fan().supports_speed:
        speeds = len(fan().speed.speeds)
        for speed in (1, 50, 100):
            # The first of the evenly spread speeds that is at least this fast
            nearest = next(
                percentage
                for step in range(1, speeds + 1)
                if (percentage := step * 100 // speeds) >= speed
            )
            yield Control(
                "set_speed",
                {"speed": speed},
                lambda item, speed=nearest: item.is_on and item.current_speed == speed,
            )
    if fan().supports_direction:
        for forward in (False, True):
            yield Control(
                "set_direction",
                {"forward": forward},
                lambda item, forward=forward: item.current_direction is forward,
            )
    if fan().supports_presets:
        for preset in (True, False):
            yield Control(
                "set_preset",
                {"preset": preset},
                lambda item, preset=preset: item.preset.enabled is preset,
            )


def blinds_controls(blinds: Callable[[], Any]) -> Iterator[Control]:
    """Yield the controls of blinds."""
    yield Control("open", {}, lambda item: item.position.position == 100)
    yield Control("close", {}, lambda item: item.position.position == 0)
    # Every blind in the dumps moves in steps of 25
    for position, nearest in ((25, 25), (42, 50), (75, 75)):
        yield Control(
            "set_position",
            {"position": position},
            lambda item, position=nearest: item.position.position == position,
        )
    yield Control("stop", {})
    for direction in ("up", "down"):
        for fine in (True, False):
            yield Control("move", {"direction": direction, "fine": fine})
    for limit in ("top", "bottom"):
        yield Control("start_limit_setting", {"limit": limit})
    yield Control("confirm_limit", {})
    yield Control("clear_limits", {})
    yield Control("toggle_motor_direction", {})


def outlet_controls(attribute: str, value: str) -> Callable[..., Iterator[Control]]:
    """Return the controls of something with several outlets."""

    def controls(item: Callable[[], Any]) -> Iterator[Control]:
        for instance in getattr(item(), attribute):

            def is_on(item: Any, instance: str | None = instance) -> bool:
                return getattr(getattr(item, attribute)[instance], value)

            yield Control(
                "turn_off", {"instance": instance}, lambda item, on=is_on: not on(item)
            )
            yield Control("turn_on", {"instance": instance}, is_on)

    return controls


def lock_controls(_lock: Callable[[], Any]) -> Iterator[Control]:
    """Yield the controls of a lock."""
    for method, position in (
        ("unlock", CurrentPositionEnum.UNLOCKING),
        ("lock", CurrentPositionEnum.LOCKING),
    ):
        yield Control(
            method, {}, lambda item, value=position: item.position.position == value
        )


def panel_controls(panel: Callable[[], Any]) -> Iterator[Control]:
    """Yield the controls of a security system."""
    yield Control("alarm_trigger", {}, lambda item: item.siren_action.command == 5)
    if panel().alarm_state.mode == "disarmed":
        # Arming needs closed sensors, and disarming an answer of the panel.
        # The tests of the controller have those.
        yield Control("disarm", {"disarm_pin": 1234})


CONTROLS = {
    "blinds": blinds_controls,
    "dehumidifiers": humidity_controls,
    "fans": fan_controls,
    "humidifiers": humidity_controls,
    "lights": light_controls,
    "locks": lock_controls,
    "portable_acs": climate_controls,
    "security_systems": panel_controls,
    "switches": outlet_controls("on", "on"),
    "thermostats": climate_controls,
    "valves": outlet_controls("open", "open"),
}


def feature_controls(item: Callable[[], Any]) -> Iterator[Control]:
    """Yield the numbers and selects that any device can have."""
    for kind, value_name in (("numbers", "value"), ("selects", "selected")):
        for key, feature in (getattr(item(), kind, None) or {}).items():
            for value in (
                (feature.min, feature.max)
                if kind == "numbers"
                else sorted(feature.selects)
            ):

                def done(
                    item: Any,
                    kind: str = kind,
                    key: tuple = key,
                    value_name: str = value_name,
                    value: Any = value,
                ) -> bool:
                    return getattr(getattr(item, kind)[key], value_name) == value

                if kind == "numbers" or value in getattr(item(), kind)[key].selects:
                    yield Control("set_state", {kind: {key: value}}, done)


def controls_of(name: str, item: Callable[[], Any]) -> Iterator[Control]:
    """Yield every control of a resource. It changes while they are used."""
    if name in CONTROLS:
        yield from CONTROLS[name](item)
    if name not in ("devices", "blinds_gateways"):
        yield from feature_controls(item)


@pytest.mark.parametrize("dump", dump_tools.dump_names())
async def test_every_control(mocked_bridge, sent, mocker, dump):
    """Use the controls of every device one after another, like its owner would."""
    raw = dump_tools.raw_from_dump(dump)
    functions = functions_of(raw)
    mocker.patch.object(
        mocked_bridge,
        "fetch_device_states",
        side_effect=lambda device_id: copy.deepcopy(
            mocked_bridge.get_afero_device(device_id).states
        ),
    )
    await poll(mocked_bridge, raw)
    problems = []
    for name, controller in dump_tools.controller_names(mocked_bridge).items():
        for resource_id in sorted(item.id for item in controller):
            device_id = getattr(controller[resource_id], "update_id", resource_id)
            for control in controls_of(name, lambda c=controller, i=resource_id: c[i]):
                was_done = control.done and control.done(controller[resource_id])
                sent.clear()
                call = getattr(controller, control.method)
                await call(resource_id, **control.arguments)
                await dump_tools.settle(mocked_bridge)
                title = (
                    f"{name} {resource_id} {control.method}({control.arguments}) "
                    f"sent {[request.states for request in sent]}"
                )

                if not sent and not was_done:
                    problems.append(f"{title}: nothing was sent")
                reported = states_of(raw, device_id)
                problems += [
                    f"{title}: {rule}"
                    for request in sent
                    for rule in broken_rules(
                        request, device_id, functions[device_id], reported
                    )
                ]
                if control.done and not control.done(controller[resource_id]):
                    problems.append(f"{title}: the model does not show it")

                raw = with_sent(raw, sent)
                shown = described(mocked_bridge)
                problems += wrong(shown, await found(mocked_bridge, raw), title)
    report(problems)
