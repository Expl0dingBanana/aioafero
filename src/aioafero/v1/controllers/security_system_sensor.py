"""Controller holding and managing Afero IoT resources of type `security-system`."""

from aioafero.device import AferoDevice, AferoState
from aioafero.errors import DeviceNotFound, SecuritySystemError
from aioafero.v1.models import SecuritySystemSensor, SecuritySystemSensorPut, features
from aioafero.v1.models.resource import DeviceInformation, ResourceTypes

from .base import AferoBinarySensor, AferoSensor, BaseResourcesController
from .security_system import BYPASS_MODES, GENERIC_MODES, TRIGGER_MODES, UNREADABLE

# The panel does not list the values of these settings
CONFIG_MODES = {
    "chirpMode": GENERIC_MODES,
    "triggerType": TRIGGER_MODES,
    "bypassType": BYPASS_MODES,
}


class SecuritySystemSensorController(BaseResourcesController[SecuritySystemSensor]):
    """Security sensors split from a system on ``bridge.security_systems_sensors``."""

    ITEM_TYPE_ID = ResourceTypes.DEVICE
    ITEM_TYPES = [ResourceTypes.SECURITY_SYSTEM_SENSOR]
    ITEM_CLS = SecuritySystemSensor

    SENSOR_TYPES = {
        1: "Motion Sensor",
        2: "Door/Window Sensor",
    }

    # Binary sensors map key -> alerting value
    ITEM_BINARY_SENSORS: dict[str, str] = {
        "tampered": "On",
        "triggered": "On",
    }
    # Elements that map to selects. func class / func instance to name
    ITEM_SELECTS = {
        ("chirpMode", None): "Chime",
        ("triggerType", None): "Alarming State",
        ("bypassType", None): "Bypass",
    }

    async def initialize_select(
        self, functions: list[dict], state: AferoState
    ) -> tuple[tuple[str, str | None], features.SelectFeature] | None:
        """Initialize a setting from the provided data."""
        if select := await super().initialize_select(functions, state):
            self._list_selected(select[1])
        return select

    async def update_select(
        self, state: AferoState, cur_item: SecuritySystemSensor
    ) -> str | None:
        """Update a setting if it changed."""
        if update_key := await super().update_select(state, cur_item):
            self._list_selected(
                cur_item.selects[(state.functionClass, state.functionInstance)]
            )
        return update_key

    @staticmethod
    def _list_selected(select: features.SelectFeature) -> None:
        """Offer a value without a name for as long as the sensor has it."""
        known = CONFIG_MODES[select.function_class].values()
        select.selects = {*known, select.selected}

    async def initialize_elem(self, device: AferoDevice):
        """Initialize the element.

        :param afero_device: Afero Device that contains the updated states

        :return: Newly initialized resource
        :raises SecuritySystemError: The state of the sensor cannot be read. Without its
            settings it is loaded, so that its alerts are not missed.
        """
        available: bool = False
        numbers: dict[tuple[str, str | None], features.NumbersFeature] | None = {}
        selects: dict[tuple[str, str | None], features.SelectFeature] | None = {}
        sensors: dict[str, AferoSensor] = {}
        binary_sensors: dict[str, AferoBinarySensor] = {}
        device_type: int | None = None
        config_key: str | None = None
        for state in device.states:
            if select := await self.initialize_select(device.functions, state):
                selects[select[0]] = select[1]
            elif state.functionClass == "available":
                available = state.value
            elif sensor := await self.initialize_sensor(state, device.id):
                # Security System Sensors only have binary sensors
                binary_sensors[sensor.id] = sensor
            elif state.functionClass == "top-level-key":
                config_key = state.value
            elif (state.functionClass, state.functionInstance) == (
                UNREADABLE,
                "sensor-state",
            ):
                raise SecuritySystemError(f"{state.functionInstance}: {state.value}")
        self._items[device.id] = SecuritySystemSensor(
            _id=device.id,
            split=device.split,
            config_key=config_key,
            available=available,
            sensors=sensors,
            binary_sensors=binary_sensors,
            numbers=numbers,
            selects=selects,
            device_information=DeviceInformation(
                device_class=device.device_class,
                default_image=device.default_image,
                default_name=device.default_name,
                manufacturer=device.manufacturerName,
                model=self.SENSOR_TYPES.get(device_type, "Unknown"),
                name=device.friendly_name,
                parent_id=device.device_id,
                functions=device.functions,
            ),
        )
        return self._items[device.id]

    async def update_elem(self, afero_device: AferoDevice) -> set[str]:
        """Update the Security System Sensor with the latest API data.

        :param afero_device: Afero Device that contains the updated states

        :return: States that have been modified
        :raises SecuritySystemError: Something cannot be read. The rest is updated.
        """
        cur_item = self.get_device(afero_device.id)
        updated_keys = set()
        unreadable: list[str] = []
        for state in afero_device.states:
            if state.functionClass == "available":
                if cur_item.available != state.value:
                    updated_keys.add("available")
                cur_item.available = state.value
            elif state.functionClass == UNREADABLE:
                unreadable.append(f"{state.functionInstance}: {state.value}")
                if state.functionInstance == "sensor-state":
                    # Its alerts are not known, so do not show the last ones as current
                    cur_item.available = False
            elif (update_key := await self.update_sensor(state, cur_item)) or (
                update_key := await self.update_select(state, cur_item)
            ):
                updated_keys.add(update_key)
        if unreadable:
            raise SecuritySystemError(", ".join(unreadable))
        return updated_keys

    async def set_state(
        self,
        device_id: str,
        *,
        selects: dict[tuple[str, str | None], str] | None = None,
    ) -> None:
        """Update security sensor selects in the cloud.

        Args:
            device_id: Device ID from this controller.
            selects: Select values keyed by ``(functionClass, functionInstance)``.
                Supported keys include ``chirpMode``, ``triggerType``, and
                ``bypassType``. A value that is not in ``selects`` is ignored,
                and settings that are left out keep what the panel reported.

        """
        update_obj = SecuritySystemSensorPut()
        try:
            cur_item: SecuritySystemSensor = self.get_device(device_id)
        except DeviceNotFound:
            self._logger.info("Unable to find device %s", device_id)
            return
        if selects:
            changes = self._changed_settings(cur_item, selects)
            if not changes:
                return
            # All settings are sent together, so start from what the panel reported.
            # That also keeps a value that has no name.
            function_instance = f"sensor-{cur_item.instance}"
            reported = self._reported_settings(cur_item, function_instance)
            if not reported:
                self._logger.warning(
                    "Unable to change %s [%s]: the panel does not report its settings",
                    cur_item.device_information.name,
                    cur_item.id,
                )
                return
            update_obj.sensor_config = features.SecuritySensorConfigFeature(
                sensor_id=cur_item.instance,
                key_name=cur_item.config_key,
                function_class="sensor-config",
                function_instance=function_instance,
                **{name: changes.get(name, reported[name]) for name in CONFIG_MODES},
            )
            await self.update(cur_item.id, obj_in=update_obj)

    def _reported_settings(
        self, cur_item: SecuritySystemSensor, function_instance: str
    ) -> dict[str, int] | None:
        """Return the numbers the panel reported, or None if one is missing."""
        panel = self._bridge.get_afero_device(cur_item.update_id)
        for state in panel.states:
            if (state.functionClass, state.functionInstance) == (
                "sensor-config",
                function_instance,
            ) and isinstance(state.value, dict):
                reported = state.value.get(cur_item.config_key)
                if (
                    isinstance(reported, dict)
                    and CONFIG_MODES.keys() <= reported.keys()
                ):
                    return reported
        return None

    def _changed_settings(
        self,
        cur_item: SecuritySystemSensor,
        selects: dict[tuple[str, str | None], str],
    ) -> dict[str, int]:
        """Return the numbers of the settings to change."""
        changes = {}
        for (name, _), selected in selects.items():
            numbers = {label: num for num, label in CONFIG_MODES.get(name, {}).items()}
            if selected in numbers:
                changes[name] = numbers[selected]
            elif (name, None) not in cur_item.selects:
                self._logger.debug("%s has no setting %s", cur_item.id, name)
            elif selected != cur_item.selects[(name, None)].selected:
                self._logger.warning(
                    "Unknown %s %s. Available values: %s",
                    name,
                    selected,
                    ", ".join(sorted(cur_item.selects[(name, None)].selects)),
                )
        return changes
