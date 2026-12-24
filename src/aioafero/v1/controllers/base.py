"""Base class for Controllers."""

import asyncio
from collections.abc import Awaitable, Callable, Iterator
import copy
from dataclasses import dataclass, fields, is_dataclass
from inspect import iscoroutinefunction
import re
from typing import TYPE_CHECKING, Any, NamedTuple

import aiohttp

from aioafero.device import (
    AferoDevice,
    AferoResource,
    AferoState,
    convert_state,
    get_afero_device,
    merge_afero_states,
)
from aioafero.errors import DeviceNotFound, ExceededMaximumRetries
from aioafero.types import TemperatureUnit
from aioafero.util import get_afero_base_time_ms, process_function
from aioafero.v1 import v1_const
from aioafero.v1.models.features import NumbersFeature, SelectFeature
from aioafero.v1.models.resource import ResourceTypes
from aioafero.v1.models.sensor import AferoBinarySensor, AferoSensor
from aioafero.v1.models.update_comparison import (
    features_equivalent_for_update,
    resolve_feature_for_update_comparison,
)

from .event import AferoEvent, EventCallBackType, EventType

if TYPE_CHECKING:  # pragma: no cover
    from aioafero.v1 import AferoBridgeV1


EventSubscriptionType = tuple[
    EventCallBackType,
    "tuple[EventType] | None",
]

ID_FILTER_ALL = "*"

unit_extractor = re.compile(r"(\d*)(\D*)")


class NumbersName(NamedTuple):
    """Data used for displaying a Number."""

    unit: str
    display_name: str | None = None


class BaseResourcesController[AferoResource]:
    """Base controller for device types registered on ``AferoBridgeV1``.

    Subclasses expose typed models and action methods. Use ``get_device`` to read
    state and ``subscribe`` for update callbacks.
    """

    ITEM_TYPE_ID: ResourceTypes | None = None
    ITEM_TYPES: list[ResourceTypes] | None = None
    ITEM_CLS = None
    # Sensors map functionClass -> Unit
    ITEM_SENSORS: dict[str, str] = {}
    # Binary sensors map key -> alerting value
    ITEM_BINARY_SENSORS: dict[str, str] = {}
    # Elements that map to numbers. func class / func instance to unit
    ITEM_NUMBERS: dict[tuple[str, str | None], NumbersName] = {}
    # Elements that map to selects func class / func instance to name
    ITEM_SELECTS: dict[tuple[str, str | None], str] = {}
    # Device Split Callbacks
    DEVICE_SPLIT_CALLBACKS: dict[str, callable] = {}

    def __init__(self, bridge: "AferoBridgeV1") -> None:
        """Initialize instance."""
        self._bridge = bridge
        self._items: dict[str, AferoResource] = {}
        self._logger = bridge.logger.getChild(self.ITEM_CLS.__name__)
        self._subscribers: dict[str, list[EventSubscriptionType]] = {ID_FILTER_ALL: []}
        self._initialized: bool = False
        self._item_values = [x.value for x in self.ITEM_TYPES]
        # Devices whose last event could not be processed
        self._failing: set[str] = set()
        # Functions that each item was built from
        self._reported: dict[str, set[tuple[str, str | None]]] = {}

    def __getitem__(self, device_id: str) -> AferoResource:
        """Get item by device_id."""
        return self._items[device_id]

    def __iter__(self) -> Iterator[AferoResource]:
        """Iterate items."""
        return iter(self._items.values())

    def __contains__(self, device_id: str) -> bool:
        """Return bool if device_id is in items."""
        return device_id in self._items

    @property
    def items(self) -> list[AferoResource]:
        """Return all items for this resource."""
        return list(self._items.values())

    @property
    def initialized(self) -> bool:
        """Determine if the controller has been initialized."""
        return self._initialized

    @property
    def subscribers(self) -> dict[str, list[EventSubscriptionType]]:
        """Get all subscribers aligned to this controller."""
        return self._subscribers

    async def _handle_event(
        self, evt_type: EventType, evt_data: AferoEvent | None
    ) -> None:
        """Handle incoming event for this resource."""
        if evt_data is None:
            return
        item_id = evt_data.get("device_id", None)
        failed_before = item_id in self._failing
        if failed_before and self._should_load_again(evt_type, item_id):
            evt_type = EventType.RESOURCE_ADDED
        before = copy.deepcopy(self._items.get(item_id)) if failed_before else None
        try:
            cur_item = await self._handle_event_type(evt_type, item_id, evt_data)
        except Exception as err:  # noqa: BLE001
            self._log_failure(item_id, evt_data, err)
            # The states before the one that failed are applied, so tell about them,
            # but not again on every poll that fails in the same way
            self._failing.add(item_id)
            cur_item = self._items.get(item_id)
            if failed_before and cur_item == before:
                return
        else:
            self._failing.discard(item_id)
        if evt_type == EventType.RESOURCE_UPDATE_RESPONSE:
            evt_type = EventType.RESOURCE_UPDATED
        if cur_item:
            await self.emit_to_subscribers(evt_type, item_id, cur_item)

    def _should_load_again(self, evt_type: EventType, item_id: str) -> bool:
        """Tell if this is a chance to load a device that failed when it was added."""
        return item_id not in self._items and evt_type in (
            EventType.RESOURCE_UPDATED,
            EventType.RESOURCE_UPDATE_RESPONSE,
        )

    def _log_failure(self, item_id: str, evt_data: AferoEvent, err: Exception) -> None:
        """Log a device that sent something unexpected, once until it is fine again."""
        log = self._logger.debug if item_id in self._failing else self._logger.error
        device = evt_data.get("device")
        log(
            "Unable to %s %s [%s]: %r. It is tried again when there is new data. "
            "Please open a bug report",
            "update" if item_id in self._items else "load",
            device.friendly_name if device else "device",
            item_id,
            err,
            exc_info=err,
        )

    async def _handle_event_type(
        self, evt_type: EventType, item_id: str, evt_data: AferoEvent
    ) -> AferoResource | list[AferoResource] | None:
        """Determine what to do with the incoming event.

        :param evt_type: Type of event
        :param item_id: ID of the item
        :param evt_data: Event data

        :return: Item after being processed
        """
        if evt_type == EventType.RESOURCE_ADDED:
            self._logger.info(
                "Initializing %s [%s] as a %s",
                evt_data["device"].friendly_name,
                evt_data["device"].id,
                self.ITEM_CLS.__name__,
            )
            cur_item = await self.initialize_elem(evt_data["device"])
            self._items[item_id] = cur_item
            self._reported[item_id] = reported_functions(evt_data["device"])
            self._bridge.add_device(evt_data["device"].id, self)
        elif evt_type == EventType.RESOURCE_DELETED:
            cur_item = self._items.pop(item_id, evt_data)
            self._reported.pop(item_id, None)
            self._bridge.remove_device(evt_data["device_id"])
        elif evt_type in [
            EventType.RESOURCE_UPDATED,
            EventType.RESOURCE_UPDATE_RESPONSE,
        ]:
            # existing item updated
            try:
                cur_item = self.get_device(item_id)
            except DeviceNotFound:
                return None
            added = await self._add_late_functions(cur_item, evt_data["device"])
            updated = await self.update_elem(evt_data["device"])
            if not (added or updated or evt_data.get("force_forward", False)):
                return None
        else:
            # Skip all other events
            return None
        return cur_item

    async def _add_late_functions(
        self, cur_item: AferoResource, device: AferoDevice
    ) -> bool:
        """Add what a device did not report yet when it was loaded.

        An update only changes what the item has. A light that was loaded without its
        brightness would fail on every update that has one.

        :return: True if something was added
        """
        known = self._reported.get(device.id)
        reported = reported_functions(device)
        if known is None or reported <= known:
            return False
        try:
            complete = await self.initialize_elem(device)
        except Exception as err:  # noqa: BLE001
            self._logger.debug("Unable to add to %s: %r", device.id, err)
            return False
        finally:
            # It was replaced by the complete one, but subscribers hold on to this one
            self._items[device.id] = cur_item
        self._reported[device.id] = known | reported
        return add_missing(cur_item, complete)

    async def emit_to_subscribers(
        self, evt_type: EventType, item_id: str, item: AferoResource
    ):
        """Emit updates to subscribers.

        :param evt_type: Type of event
        :param item_id: ID of the item
        :param item: Item to emit to subscribers
        """
        subscribers = (
            self._subscribers.get(item_id, []) + self._subscribers[ID_FILTER_ALL]
        )
        for callback, event_filter in subscribers:
            if event_filter is not None and evt_type not in event_filter:
                continue
            # dispatch the full resource object to the callback
            try:
                notification = callback(evt_type, item)
            except Exception:
                # The other subscribers still need to hear about it
                self._logger.exception("A subscriber failed on %s", item_id)
                continue
            if iscoroutinefunction(callback):
                self._bridge.add_job(
                    asyncio.create_task(self._await_subscriber(notification, item_id))
                )

    async def _await_subscriber(self, notification: Awaitable, item_id: str) -> None:
        """Wait for an async subscriber, and treat a failure like any other."""
        try:
            await notification
        except Exception:
            self._logger.exception("A subscriber failed on %s", item_id)

    def get_filtered_devices(self, initial_data: list[dict]) -> list[AferoDevice]:
        """Determine devices that align to the controller."""
        valid_devices: list[AferoDevice] = []
        for element in initial_data:
            if element["typeId"] != self.ITEM_TYPE_ID.value:
                self._logger.debug(
                    "TypeID [%s] does not match %s",
                    element["typeId"],
                    self.ITEM_TYPE_ID.value,
                )
                continue
            device = get_afero_device(element)
            if device.device_class not in self._item_values:
                self._logger.debug(
                    "Device Class [%s] is not contained in %s",
                    device.device_class,
                    self._item_values,
                )
                continue
            valid_devices.append(device)
        return valid_devices

    async def _get_valid_devices(self, initial_data: list[dict]) -> list[AferoDevice]:
        return self.get_filtered_devices(initial_data)

    async def initialize(self) -> None:
        """Initialize controller the controller.

        Initialization process should only occur once. During this process, it will
        subscribe to all updates for the given resources and register any device
        split callbacks for the event controller.
        """
        if self._initialized:
            return
        # subscribe to item updates
        res_filter = tuple(x.value for x in self.ITEM_TYPES)
        self._bridge.events.subscribe(
            self._handle_event,
            resource_filter=res_filter,
        )
        for name, callback in self.DEVICE_SPLIT_CALLBACKS.items():
            self._bridge.events.register_multi_device(name, callback)
        self._initialized = True

    async def initialize_number(
        self, func_def: dict, state: AferoState
    ) -> tuple[tuple[str, str | None], NumbersFeature] | None:
        """Initialize a number from the provided data."""
        key = (state.functionClass, state.functionInstance)
        if key in self.ITEM_NUMBERS:
            working_def = func_def["values"][0]
            primary_name = self.ITEM_NUMBERS[key].display_name
            if primary_name is None:
                fallback_name = f"{state.functionClass}"
                if state.functionInstance is not None:
                    fallback_name += f"-{state.functionInstance}"
                primary_name = working_def.get("name", fallback_name)
            return key, NumbersFeature(
                value=state.value,
                min=working_def["range"]["min"],
                max=working_def["range"]["max"],
                step=working_def["range"]["step"],
                name=primary_name,
                unit=self.ITEM_NUMBERS[key].unit,
                function_class=state.functionClass,
                function_instance=state.functionInstance,
            )
        return None

    async def initialize_select(
        self, functions: list[dict], state: AferoState
    ) -> tuple[tuple[str, str | None], SelectFeature] | None:
        """Initialize a select from the provided data."""
        key = (state.functionClass, state.functionInstance)
        if key in self.ITEM_SELECTS:
            return key, SelectFeature(
                selected=state.value,
                selects=set(
                    process_function(
                        functions, state.functionClass, state.functionInstance
                    )
                ),
                name=self.ITEM_SELECTS[key],
                function_class=state.functionClass,
                function_instance=state.functionInstance,
            )
        return None

    async def initialize_sensor(
        self, state: AferoState, child_id: str
    ) -> AferoSensor | AferoBinarySensor | None:
        """Initialize the sensor.

        :param state: State to update
        :param child_id: device_id of the parent device
        """
        if state.functionClass in self.ITEM_SENSORS:
            value, unit = await self.split_sensor_data(state)
            return AferoSensor(
                id=state.functionClass,
                owner=child_id,
                value=value,
                unit=unit,
            )
        if state.functionClass in self.ITEM_BINARY_SENSORS:
            value, _ = await self.split_sensor_data(state)
            key = f"{state.functionClass}|{state.functionInstance}"
            return AferoBinarySensor(
                id=key,
                owner=child_id,
                instance=state.functionInstance,
                current_value=value,
                _error=self.ITEM_BINARY_SENSORS[state.functionClass],
            )
        return None

    async def update_number(
        self, state: AferoState, cur_item: AferoResource
    ) -> str | None:
        """Update the number if its tracked and a change has been detected.

        :param state: State to update
        :param cur_item: Current item to update
        :return: Identifier of the number that was updated or None
        """
        key = (state.functionClass, state.functionInstance)
        if key in self.ITEM_NUMBERS:
            number = cur_item.numbers.get(key)
            if number is not None and number.value != state.value:
                number.value = state.value
                return f"number-{key}"
        return None

    async def update_select(
        self, state: AferoState, cur_item: AferoResource
    ) -> str | None:
        """Update the select if its tracked and a change has been detected.

        :param state: State to update
        :param cur_item: Current item to update
        :return: Identifier of the select that was updated or None
        """
        key = (state.functionClass, state.functionInstance)
        if key in self.ITEM_SELECTS:
            select = cur_item.selects.get(key)
            if select is not None and select.selected != state.value:
                select.selected = state.value
                return f"select-{key}"
        return None

    async def update_sensor(
        self, state: AferoState, cur_item: AferoResource
    ) -> str | None:
        """Update the sensor if its tracked and a change has been detected.

        :param state: State to update
        :param cur_item: Current item to update
        :return: Identifier of the sensor that was updated or None
        """
        if state.functionClass in self.ITEM_SENSORS:
            value, _ = await self.split_sensor_data(state)
            sensor = cur_item.sensors.get(state.functionClass)
            if sensor is not None and sensor.value != value:
                sensor.value = value
                return f"sensor-{state.functionClass}"
        elif state.functionClass in self.ITEM_BINARY_SENSORS:
            value, _ = await self.split_sensor_data(state)
            key = f"{state.functionClass}|{state.functionInstance}"
            sensor = cur_item.binary_sensors.get(key)
            if sensor is not None and sensor.current_value != value:
                sensor.current_value = value
                return f"binary-{key}"
        return None

    async def split_sensor_data(self, state: AferoState) -> tuple[Any, str | None]:
        """Split the sensor value and return a tuple of the sensor value and key."""
        if isinstance(state.value, str):
            match = unit_extractor.match(state.value)
            if match and match.group(1) and match.group(2):
                return int(match.group(1)), match.group(2)
        return state.value, self.ITEM_SENSORS.get(state.functionClass, None)

    async def initialize_elem(self, element: AferoDevice) -> None:  # pragma: no cover
        """Initialize the element.

        :param afero_device: Afero Device that contains the updated states

        :return: Newly initialized resource
        """
        raise NotImplementedError("Class should implement initialize_elem")

    async def update_elem(self, element: AferoDevice) -> None:  # pragma: no cover
        """Update the Portable AC with the latest API data.

        :param afero_device: Afero Device that contains the updated states

        :return: States that have been modified
        """
        raise NotImplementedError("Class should implement update_elem")

    def subscribe(
        self,
        callback: EventCallBackType,
        id_filter: str | tuple[str] | None = None,
        event_filter: EventType | tuple[EventType] | None = None,
    ) -> Callable:
        """Subscribe to status changes for this resource type.

        :param callback: callback function to call when an event emits.
        :param id_filter: Optionally provide resource ID(s) to filter events for.
        :param event_filter: Optionally provide EventType(s) as filter.

        Returns:
            function to unsubscribe.

        """
        if not isinstance(event_filter, None | list | tuple):
            event_filter = (event_filter,)

        if id_filter is None:
            id_filter = (ID_FILTER_ALL,)
        elif not isinstance(id_filter, list | tuple):
            id_filter = (id_filter,)

        subscription = (callback, event_filter)

        for id_key in id_filter:
            if id_key not in self._subscribers:
                self._subscribers[id_key] = []
            self._subscribers[id_key].append(subscription)

        # unsubscribe logic
        def unsubscribe():
            for id_key in id_filter:
                if id_key not in self._subscribers:
                    continue
                self._subscribers[id_key].remove(subscription)

        return unsubscribe

    async def _process_state_update(
        self, cur_item: AferoResource, device_id: str, states: list[dict]
    ) -> None:
        dev_states = [convert_state(state) for state in states]
        dummy_update = AferoDevice(
            id=device_id,
            device_id=cur_item.device_information.parent_id,
            model=cur_item.device_information.model,
            device_class=cur_item.device_information.device_class,
            default_image=cur_item.device_information.default_image,
            default_name=cur_item.device_information.default_name,
            friendly_name=cur_item.device_information.name,
            states=dev_states,
        )
        # Update now, but also trigger all chained updates
        await self.update_elem(dummy_update)
        self._bridge.events.add_job(
            AferoEvent(
                type=EventType.RESOURCE_UPDATED,
                device_id=device_id,
                device=dummy_update,
                force_forward=True,
            )
        )

    async def update_afero_api(
        self, device_id: str, states: list[dict]
    ) -> aiohttp.ClientResponse | bool:
        """Update Afero IoT API with the new states.

        :param device_id: Afero IoT Device ID
        :param states: States to manually set

        :return: Response if successful, False otherwise.
        """
        url = self._bridge.generate_api_url(
            v1_const.AFERO_GENERICS["API_DEVICE_STATE_ENDPOINT"].format(
                self._bridge.account_id, str(device_id)
            )
        )
        headers = {
            "host": v1_const.AFERO_CLIENTS[self._bridge.afero_client]["API_DATA_HOST"],
            "content-type": "application/json; charset=utf-8",
        }
        payload = {"metadeviceId": str(device_id), "values": states}
        params = {}
        if self._bridge.temperature_unit == TemperatureUnit.FAHRENHEIT:
            params["units"] = TemperatureUnit.FAHRENHEIT.value
        try:
            res = await self._bridge.request(
                "put", url, json=payload, headers=headers, params=params
            )
        except ExceededMaximumRetries:
            self._logger.warning("Maximum retries exceeded for %s", device_id)
            return False
        else:
            # Bad states provided
            if res.status == 400:
                self._logger.warning(
                    "Invalid update provided for %s using %s", device_id, states
                )
                return False
        return res

    async def update(
        self,
        device_id: str,
        obj_in: AferoResource | None = None,
        states: list[dict] | None = None,
        send_duplicate_states: bool = False,
    ) -> aiohttp.ClientResponse | None:
        """Update Afero IoT with the new data.

        :param device_id: Afero IoT Device ID
        :param obj_in: Afero IoT Resource elements to change
        :param states: States to manually set
        :param send_duplicate_states: Send all states, regardless if there's been a change
        """
        try:
            cur_item = self.get_device(device_id)
        except DeviceNotFound:
            self._logger.info(
                "Unable to update device %s as it does not exist", device_id
            )
            return None
        # split devices use <elem>.update_id to specify the correct device id
        update_id = getattr(cur_item, "update_id", device_id)
        if obj_in:
            device_states = dataclass_to_afero(cur_item, obj_in, send_duplicate_states)
            if not device_states:
                self._logger.debug("No states to send. Skipping")
                return None
        else:  # Manually setting states
            device_states = get_afero_states_from_list(states) if states else None
        # @TODO - Implement bluetooth logic for update
        if res := await self.update_afero_api(update_id, device_states):
            resp_json = await res.json()
            # Only apply fields we sent. Cloud responses sometimes echo unrelated
            # states (e.g. power:on on a mode-only PUT), which would flicker HA.
            # Key by (functionClass, functionInstance) like the rest of this
            # controller — class alone would still apply other instances.
            sent_keys = {
                (state["functionClass"], state.get("functionInstance"))
                for state in (device_states or [])
                if state.get("functionClass")
            }
            states = [
                convert_state(val)
                for val in resp_json.get("values", [])
                if (val.get("functionClass"), val.get("functionInstance")) in sent_keys
            ]
            # Always merge into the parent metadevice cache (update_id). Split clones
            # are cached separately; response metadeviceId may match update_id on API
            # responses but tests may echo the resource id instead.
            update_dev = self.generate_update_dev(update_id, states)
            update_dev.id = update_id
            await self._bridge.events.generate_events_from_update(update_dev)
            return res
        return None

    def generate_update_dev(
        self, device_id: str, states: list[AferoState]
    ) -> AferoDevice:
        """Generate update data for the event controller."""
        afero_dev = self._bridge.get_afero_device(device_id)
        afero_dev.states = merge_afero_states(afero_dev.states, states)
        return afero_dev

    def get_device(self, device_id: str) -> AferoResource:
        """Return the current model for a tracked device.

        Args:
            device_id: Device ID on this controller (split or parent metadevice ID).

        Returns:
            Resource model with parsed feature state.

        Raises:
            DeviceNotFound: If ``device_id`` is not tracked by this controller.

        """
        try:
            return self[device_id]
        except KeyError as err:
            raise DeviceNotFound(device_id) from err


def reported_functions(device: AferoDevice) -> set[tuple[str, str | None]]:
    """Return the functions that a device reports a value for."""
    return {
        (state.functionClass, state.functionInstance)
        for state in device.states
        if state.value is not None
    }


def add_missing(item: Any, complete: Any) -> bool:
    """Add what only the complete item has. What the item has stays as it is.

    :return: True if something was added
    """
    added = False
    for field in fields(item):
        current = getattr(item, field.name)
        new = getattr(complete, field.name)
        if current is None and new is not None:
            setattr(item, field.name, new)
            added = True
        elif isinstance(current, dict) and new:
            missing = {key: new[key] for key in new.keys() - current.keys()}
            current.update(missing)
            added = added or bool(missing)
        elif is_dataclass(current) and new is not None:
            added = add_missing(current, new) or added
    return added


def dataclass_to_afero(
    elem: AferoResource, cls: dataclass, send_duplicate_states: bool
) -> list[dict]:
    """Convert Put features into Afero IoT states.

    Each feature owns its ``function_class`` / ``function_instance`` identity.
    """
    states = []
    for f in fields(cls):
        put_feature = getattr(cls, f.name, None)
        if put_feature is None:
            continue
        if isinstance(put_feature, dict):
            if not put_feature:
                continue
            current_elems = getattr(elem, f.name, None) or {}
            for key, val in put_feature.items():
                cached = current_elems.get(key)
                if (
                    features_equivalent_for_update(val, cached)
                    and not send_duplicate_states
                ):
                    continue
                states.extend(_states_from_feature(val))
            continue
        cached = resolve_feature_for_update_comparison(elem, f.name, put_feature)
        if (
            features_equivalent_for_update(put_feature, cached)
            and not send_duplicate_states
        ):
            continue
        states.extend(_states_from_feature(put_feature))
    return states


def _states_from_feature(feature) -> list[dict]:
    """Serialize one feature into Afero state dictionaries."""
    if not hasattr(feature, "iter_afero_values"):
        raise TypeError(f"Unsupported Put feature type: {type(feature)!r}")
    return [
        get_afero_state_from_feature(
            emission.function_class,
            emission.function_instance,
            emission.value,
        )
        for emission in feature.iter_afero_values()
    ]


def get_afero_state_from_feature(
    function_class: str,
    function_instance: str | None,
    current_value: Any,
) -> dict:
    """Generate a single state from feature-owned identity and value."""
    return {
        "functionClass": function_class,
        "functionInstance": function_instance,
        "value": current_value,
        "lastUpdateTime": get_afero_base_time_ms(),
    }


def get_afero_states_from_list(states: list[dict]) -> list[dict]:
    """Add timestamp to manually supplied states.

    Assume each state already has functionClass, functionInstance, and value.
    """
    return [
        {
            **state,
            "functionInstance": state.get("functionInstance"),
            "lastUpdateTime": get_afero_base_time_ms(),
        }
        for state in states
    ]
