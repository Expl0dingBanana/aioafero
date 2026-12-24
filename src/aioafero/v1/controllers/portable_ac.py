"""Controller holding and managing Afero IoT resources of type `portable-air-conditioner`."""

import copy
from dataclasses import replace

from aioafero.device import AferoDevice
from aioafero.errors import DeviceNotFound
from aioafero.v1.models.portable_ac import PortableAC, PortableACPut
from aioafero.v1.models.resource import DeviceInformation, ResourceTypes

from .callback import CallbackResponse
from .climate import ClimateController

SPLIT_IDENTIFIER: str = "portable-ac"


def get_valid_states(afero_dev: AferoDevice) -> list:
    """Find states associated with the element."""
    return [
        state
        for state in afero_dev.states
        if state.functionClass in ["available", "power"]
    ]


def portable_ac_callback(afero_device: AferoDevice) -> CallbackResponse:
    """Convert an AferoDevice into multiple devices."""
    multi_devs: list[AferoDevice] = []
    if afero_device.device_class == ResourceTypes.PORTABLE_AC.value:
        instance = "power"
        cloned = copy.deepcopy(afero_device)
        cloned.apply_split(SPLIT_IDENTIFIER, instance)
        cloned.friendly_name = f"{afero_device.friendly_name} - {instance}"
        cloned.states = get_valid_states(afero_device)
        cloned.device_class = ResourceTypes.SWITCH.value
        cloned.children = []
        multi_devs.append(cloned)
    return CallbackResponse(
        split_devices=multi_devs,
        remove_original=False,
    )


class PortableACController(ClimateController[PortableAC]):
    """Portable air conditioners on ``bridge.portable_acs``.

    The power toggle is split onto ``bridge.switches``.
    """

    ITEM_TYPE_ID = ResourceTypes.DEVICE
    ITEM_TYPES = [ResourceTypes.PORTABLE_AC]
    ITEM_CLS = PortableAC
    # Elements that map to Select. func class / func instance to name
    ITEM_SELECTS = {
        ("fan-speed", "ac-fan-speed"): "Fan Speed",
        ("sleep", None): "Sleep Mode",
        ("air-swing", None): "Swing",
        ("eco-mode", None): "Eco Mode",
    }
    DEVICE_SPLIT_CALLBACKS: dict[str, callable] = {
        ResourceTypes.PORTABLE_AC.value: portable_ac_callback
    }

    async def initialize_elem(self, afero_device: AferoDevice) -> PortableAC:
        """Initialize the element.

        :param afero_device: Afero Device that contains the updated states

        :return: Newly initialized resource
        """
        climate_data = await self.initialize_climate_elem(afero_device)

        self._items[afero_device.id] = PortableAC(
            _id=afero_device.id,
            available=climate_data["available"],
            current_temperature=climate_data["current_temperature"],
            hvac_mode=climate_data["hvac_mode"],
            target_temperature_heating=climate_data["target_temperature_heating"],
            target_temperature_cooling=climate_data["target_temperature_cooling"],
            numbers={},
            selects=climate_data["selects"],
            binary_sensors={},
            sensors={},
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
        )
        return self._items[afero_device.id]

    async def update_elem(self, afero_device: AferoDevice) -> set:
        """Update the Portable AC with the latest API data.

        :param afero_device: Afero Device that contains the updated states

        :return: States that have been modified
        """
        return await self.update_climate_elem(afero_device)

    async def set_state(self, device_id: str, **kwargs) -> None:
        """Update portable AC climate state in the cloud.

        Args:
            device_id: Device ID from this controller.
            hvac_mode: HVAC mode name from ``hvac_mode.supported_modes``.
            target_temperature: Shorthand for the setpoint of the active mode, or of
                ``hvac_mode`` when that is set too. This is the heating setpoint in
                ``heat`` mode (when supported), and the cooling setpoint otherwise.
            target_temperature_cooling: Cooling setpoint.
            target_temperature_heating: Heating setpoint (when supported).
            selects: Select features keyed by ``(functionClass, functionInstance)``.
            **kwargs: Remaining climate fields forwarded to ``set_climate_state``.

        """
        update_obj = PortableACPut()
        hvac_mode: str | None = kwargs.get("hvac_mode")
        target_temperature: float | None = kwargs.get("target_temperature")
        selects: dict[tuple[str, str | None], str] | None = kwargs.get("selects", {})
        try:
            cur_item = self.get_device(device_id)
        except DeviceNotFound:
            self._logger.info("Unable to find device %s", device_id)
            return
        if hvac_mode:
            if hvac_mode in cur_item.hvac_mode.supported_modes:
                update_obj.hvac_mode = replace(
                    cur_item.hvac_mode,
                    mode=hvac_mode,
                    previous_mode=cur_item.hvac_mode.mode,
                )
            else:
                self._logger.debug(
                    "Unknown hvac mode %s. Available modes: %s",
                    hvac_mode,
                    ", ".join(sorted(cur_item.hvac_mode.modes)),
                )
        if target_temperature is not None:
            mode_feature = update_obj.hvac_mode or cur_item.hvac_mode
            heats = (
                mode_feature is not None
                and mode_feature.mode == "heat"
                and cur_item.target_temperature_heating is not None
            )
            setpoint = (
                "target_temperature_heating" if heats else "target_temperature_cooling"
            )
            kwargs[setpoint] = kwargs.pop("target_temperature")

        for key, val in selects.items():
            if key not in cur_item.selects:
                continue
            update_obj.selects[key] = replace(
                cur_item.selects[key],
                selected=val,
            )
        await self.set_climate_state(device_id, update_obj, **kwargs)
