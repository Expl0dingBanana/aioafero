"""Controller holding and managing Afero IoT resources of type `fan`."""

from dataclasses import replace

from aioafero.device import AferoDevice, get_function_from_device
from aioafero.util import ordered_list_item_to_percentage
from aioafero.v1.models import features
from aioafero.v1.models.fan import Fan, FanPut
from aioafero.v1.models.resource import DeviceInformation, ResourceTypes

from .base import AferoBinarySensor, AferoSensor, BaseResourcesController, NumbersName

KNOWN_PRESETS = {"comfort-breeze"}


def is_stopped(speed: str) -> bool:
    """Return if this is the speed of a fan that does not turn (``fan-speed-6-000``)."""
    return speed.endswith("-000")


def speed_percentage(speeds: list[str], speed: str) -> int:
    """Return a speed as a percentage. ``speeds`` leaves out the one for stopped."""
    if is_stopped(speed):
        return 0
    return ordered_list_item_to_percentage(speeds, speed)


class FanController(BaseResourcesController[Fan]):
    """Fan devices on ``bridge.fans``."""

    ITEM_TYPE_ID = ResourceTypes.DEVICE
    ITEM_TYPES = [ResourceTypes.FAN]
    ITEM_CLS = Fan
    # Elements that map to numbers. func class / func instance to unit
    ITEM_NUMBERS: dict[tuple[str, str | None], NumbersName] = {
        ("timer", "fan-power"): NumbersName(unit="minutes", display_name="Timer"),
        ("power-off-timer", "fan-power"): NumbersName(
            unit="minutes", display_name="Timer"
        ),
    }

    async def turn_on(self, device_id: str) -> None:
        """Turn on the fan.

        Args:
            device_id: Device ID from this controller.

        """
        await self.set_state(device_id, on=True)

    async def turn_off(self, device_id: str) -> None:
        """Turn off the fan.

        Args:
            device_id: Device ID from this controller.

        """
        await self.set_state(device_id, on=False)

    async def set_speed(self, device_id: str, speed: int) -> None:
        """Set fan speed as a percentage.

        Args:
            device_id: Device ID from this controller.
            speed: Speed percentage (``0`` turns the fan off).

        """
        await self.set_state(device_id, on=True, speed=speed)

    async def set_direction(self, device_id: str, forward: bool) -> None:
        """Set fan rotation direction.

        Args:
            device_id: Device ID from this controller.
            forward: ``True`` for forward, ``False`` for reverse. Ignored if the fan
                is off (Hubspace API quirk).

        """
        cur_item = self.get_device(device_id)
        if not cur_item.is_on:
            # Thanks Hubspace for this one! Additionally, turning it on and setting
            # direction at the same time does not work as expected
            self._logger.info("Fan is not running so direction will not be set")
            return
        await self.set_state(device_id, forward=forward)

    async def set_preset(self, device_id: str, preset: bool) -> None:
        """Enable or disable the comfort-breeze preset.

        Args:
            device_id: Device ID from this controller.
            preset: ``True`` to enable the preset, ``False`` to disable.

        """
        await self.set_state(device_id, on=True, preset=preset)

    async def initialize_elem(self, afero_device: AferoDevice) -> Fan:
        """Initialize the element.

        :param afero_device: Afero Device that contains the updated states

        :return: Newly initialized resource
        """
        available: bool = False
        on: features.OnFeature | None = None
        speed: features.SpeedFeature | None = None
        direction: features.DirectionFeature | None = None
        preset: features.PresetFeature | None = None
        numbers: dict[tuple[str, str | None], features.NumbersFeature] = {}
        sensors: dict[str, AferoSensor] = {}
        binary_sensors: dict[str, AferoBinarySensor] = {}
        for state in afero_device.states:
            if state.functionClass == "power":
                on = features.OnFeature(
                    on=state.value == "on",
                    function_class=state.functionClass,
                    function_instance=state.functionInstance,
                )
            elif state.functionClass == "fan-speed":
                speeds = get_function_from_device(
                    afero_device.functions, state.functionClass, state.functionInstance
                )
                tmp_speed = set()
                for value in speeds["values"]:
                    if not is_stopped(value["name"]):
                        tmp_speed.add(value["name"])
                speeds = sorted(tmp_speed)
                percentage = speed_percentage(speeds, state.value)
                speed = features.SpeedFeature(
                    speed=percentage,
                    speeds=speeds,
                    function_class=state.functionClass,
                    function_instance=state.functionInstance,
                )
            elif state.functionClass == "fan-reverse":
                direction = features.DirectionFeature(
                    forward=state.value == "forward",
                    function_class=state.functionClass,
                    function_instance=state.functionInstance,
                )
            elif (
                state.functionClass == "toggle"
                and state.functionInstance in KNOWN_PRESETS
            ):
                # I have only seen fans with a single preset
                preset = features.PresetFeature(
                    enabled=state.value == "enabled",
                    function_class=state.functionClass,
                    function_instance=state.functionInstance,
                )
            elif state.functionClass == "available":
                available = state.value
            elif number := await self.initialize_number(
                get_function_from_device(
                    afero_device.functions, state.functionClass, state.functionInstance
                ),
                state,
            ):
                numbers[number[0]] = number[1]

        self._items[afero_device.id] = Fan(
            _id=afero_device.id,
            available=available,
            sensors=sensors,
            binary_sensors=binary_sensors,
            device_information=DeviceInformation(
                device_class=afero_device.device_class,
                default_image=afero_device.default_image,
                default_name=afero_device.default_name,
                manufacturer=afero_device.manufacturerName,
                model=afero_device.model,
                name=afero_device.friendly_name,
                parent_id=afero_device.device_id,
                children=afero_device.children,
                functions=afero_device.functions,
            ),
            on=on,
            speed=speed,
            direction=direction,
            preset=preset,
            numbers=numbers,
        )
        return self._items[afero_device.id]

    async def update_elem(self, afero_device: AferoDevice) -> set:
        """Update the Fan with the latest API data.

        :param afero_device: Afero Device that contains the updated states

        :return: States that have been modified
        """
        updated_keys = set()
        cur_item = self.get_device(afero_device.id)
        for state in afero_device.states:
            if state.functionClass == "power":
                new_val = state.value == "on"
                if cur_item.on.on != new_val:
                    cur_item.on.on = new_val
                    updated_keys.add("on")
            elif state.functionClass == "fan-speed":
                new_val = speed_percentage(cur_item.speed.speeds, state.value)
                if cur_item.speed.speed != new_val:
                    cur_item.speed.speed = new_val
                    updated_keys.add("speed")
            elif state.functionClass == "fan-reverse":
                new_val = state.value == "forward"
                if cur_item.direction.forward != new_val:
                    cur_item.direction.forward = new_val
                    updated_keys.add("direction")
            elif (
                state.functionClass == "toggle"
                and state.functionInstance in KNOWN_PRESETS
            ):
                new_val = state.value == "enabled"
                if cur_item.preset.enabled != new_val:
                    cur_item.preset.enabled = new_val
                    updated_keys.add("preset")
            elif state.functionClass == "available":
                if cur_item.available != state.value:
                    cur_item.available = state.value
                    updated_keys.add("available")
            elif update_key := await self.update_number(state, cur_item):
                updated_keys.add(update_key)

        return updated_keys

    async def set_state(
        self,
        device_id: str,
        *,
        on: bool | None = None,
        speed: int | None = None,
        forward: bool | None = None,
        preset: bool | None = None,
        numbers: dict[tuple[str, str | None], float] | None = None,
    ) -> None:
        """Update fan state in the cloud.

        Args:
            device_id: Device ID from this controller.
            on: Power state.
            speed: Fan speed percentage (``0`` turns off).
            forward: ``True`` for forward rotation, ``False`` for reverse.
            preset: Comfort-breeze preset enabled state.
            numbers: Number features keyed by ``(functionClass, functionInstance)``,
                e.g. ``{("timer", "fan-power"): 30}``.

        """
        update_obj = FanPut()
        cur_item = self.get_device(device_id)
        if on is not None:
            update_obj.on = replace(cur_item.on, on=on)
        if speed is not None and cur_item.speed is not None:
            if speed == 0:
                update_obj.on = replace(cur_item.on, on=False)
            else:
                update_obj.speed = replace(cur_item.speed, speed=speed)
        if preset is not None and cur_item.preset is not None:
            update_obj.preset = replace(cur_item.preset, enabled=preset)
        if forward is not None and cur_item.direction is not None:
            update_obj.direction = replace(cur_item.direction, forward=forward)
        if numbers:
            for key, val in numbers.items():
                if key not in cur_item.numbers:
                    continue
                # Home Assistant passes floats (30.0); the cloud only applies
                # whole minutes when they are sent as ints. Values are not
                # clamped to min/max on purpose: the cloud accepts timer
                # lengths the Hubspace app doesn't offer.
                minutes = (
                    int(val) if isinstance(val, float) and val.is_integer() else val
                )
                update_obj.numbers[key] = replace(cur_item.numbers[key], value=minutes)
        await self.update(device_id, obj_in=update_obj)
