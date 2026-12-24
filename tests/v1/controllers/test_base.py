import copy
from dataclasses import dataclass, field, fields, replace
import logging

from aiohttp import web_exceptions
import pytest
import pytest_asyncio

from aioafero import AferoDevice, AferoState, TemperatureUnit
from aioafero.device import get_afero_device
from aioafero.errors import DeviceNotFound, ExceededMaximumRetries
from aioafero.v1 import AferoBridgeV1, models, v1_const
from aioafero.v1.controllers import event
from aioafero.v1.controllers.base import (
    ID_FILTER_ALL,
    BaseResourcesController,
    NumbersFeature,
    NumbersName,
    dataclass_to_afero,
    get_afero_state_from_feature,
    get_afero_states_from_list,
)
from aioafero.v1.models.features import AferoFeature, AferoValueEmission, SelectFeature
from aioafero.v1.models.resource import DeviceInformation
from tests.v1 import utils
from tests.v1.dump_tools import settle

MOCK_LAST_UPDATE_TIME = 12345
MOCK_LAST_UPDATE_TIME_MS = MOCK_LAST_UPDATE_TIME * 1000


def patch_last_update_time(mocker):
    """Patch lastUpdateTime generation to a fixed millisecond value."""
    return mocker.patch(
        "aioafero.v1.controllers.base.get_afero_base_time_ms",
        return_value=MOCK_LAST_UPDATE_TIME_MS,
    )


@dataclass(kw_only=True)
class StubFeatureBool(AferoFeature):
    on: bool

    @property
    def api_value(self):
        return self.on


@dataclass(kw_only=True)
class StubFeatureInstance(AferoFeature):
    on: bool

    @property
    def api_value(self):
        return "on" if self.on else "off"


@dataclass(kw_only=True)
class ReturnsAListFeature(AferoFeature):
    useless_value: bool

    @property
    def api_value(self):
        return self.useless_value

    def iter_afero_values(self):
        return [
            AferoValueEmission("bean-type", "temperature", "cool"),
            AferoValueEmission("bean-type", "warmth", "bean"),
        ]


@dataclass
class StubResource:
    id: str
    available: bool
    on: StubFeatureBool
    beans: dict[str | None, StubFeatureInstance]
    device_information: DeviceInformation = field(default_factory=DeviceInformation)
    instances: dict = field(default_factory=dict, repr=False, init=False)


@dataclass
class StubResourcePut:
    on: StubFeatureBool | None
    beans: StubFeatureInstance | None


@dataclass
class StubResourcePutCallback:
    on: StubFeatureBool | None
    beans: StubFeatureInstance | None
    callback: callable


@dataclass
class StubResourceList:
    the_beans: ReturnsAListFeature | None


@dataclass
class StubResourceListPut:
    the_beans: ReturnsAListFeature | None = None


@dataclass
class StubResourceDict:
    id: str
    available: bool
    selects: dict[tuple[str, str | None], SelectFeature] | None
    device_information: DeviceInformation = field(default_factory=DeviceInformation)


@dataclass
class StubResourceDictPut:
    selects: dict[tuple[str, str | None], SelectFeature] | None


test_res = StubResource(
    id="cool",
    available=True,
    on=StubFeatureBool(function_class="power", function_instance=None, on=True),
    beans={
        None: StubFeatureInstance(
            function_class="mapped_beans", function_instance=None, on=True
        ),
        "bean1": StubFeatureInstance(
            function_class="mapped_beans", function_instance="bean1", on=True
        ),
        "bean2": StubFeatureInstance(
            function_class="mapped_beans", function_instance="bean2", on=False
        ),
    },
    device_information=DeviceInformation(
        device_class="light",
    ),
)


test_res_update = StubResource(
    id="cool",
    available=True,
    on=StubFeatureBool(function_class="power", function_instance=None, on=True),
    beans={
        None: StubFeatureInstance(
            function_class="mapped_beans", function_instance=None, on=True
        ),
        "bean1": StubFeatureInstance(
            function_class="mapped_beans", function_instance="bean1", on=True
        ),
        "bean2": StubFeatureInstance(
            function_class="mapped_beans", function_instance="bean2", on=True
        ),
    },
    device_information=DeviceInformation(
        device_class="light",
    ),
)

test_res_update_multiple = StubResource(
    id="cool",
    available=True,
    on=StubFeatureBool(function_class="power", function_instance=None, on=False),
    beans={
        None: StubFeatureInstance(
            function_class="mapped_beans", function_instance=None, on=True
        ),
        "bean1": StubFeatureInstance(
            function_class="mapped_beans", function_instance="bean1", on=True
        ),
        "bean2": StubFeatureInstance(
            function_class="mapped_beans", function_instance="bean2", on=True
        ),
    },
    device_information=DeviceInformation(
        device_class="light",
    ),
)


test_res_default_dict = StubResourceDict(
    id="cool",
    available=True,
    selects={
        ("b1", None): SelectFeature(
            function_class="b1",
            function_instance=None,
            selected="True",
            selects={"True", "False"},
            name="b1",
        ),
        ("b2", "one"): SelectFeature(
            function_class="b2",
            function_instance="one",
            selected="beans",
            selects={"beans", "cool"},
            name="b2-1",
        ),
        ("b2", "two"): SelectFeature(
            function_class="b2",
            function_instance="two",
            selected="cool",
            selects={"beans", "cool"},
            name="b2-2",
        ),
    },
    device_information=DeviceInformation(
        device_class="light",
    ),
)


test_res_update_dict = StubResourceDict(
    id="cool",
    available=True,
    selects={
        ("b1", None): SelectFeature(
            function_class="b1",
            function_instance=None,
            selected="False",
            selects={"True", "False"},
            name="b1",
        ),
        ("b2", "one"): SelectFeature(
            function_class="b2",
            function_instance="one",
            selected="cool",
            selects={"beans", "cool"},
            name="b2-1",
        ),
        ("b2", "two"): SelectFeature(
            function_class="b2",
            function_instance="two",
            selected="beans",
            selects={"beans", "cool"},
            name="b2-2",
        ),
    },
    device_information=DeviceInformation(
        device_class="light",
    ),
)

test_device_dict = AferoDevice(
    id="cool",
    device_id="cool-parent",
    model="bean",
    device_class="light",
    default_name="bean",
    default_image="bean",
    friendly_name="bean",
    states=[
        AferoState(
            functionClass="on",
            value="on",
            lastUpdateTime=0,
            functionInstance=None,
        ),
        AferoState(
            functionClass="mapped_beans",
            value="on",
            lastUpdateTime=0,
        ),
        AferoState(
            functionClass="b1",
            value="True",
            lastUpdateTime=0,
            functionInstance=None,
        ),
        AferoState(
            functionClass="b2",
            value="beans",
            lastUpdateTime=0,
            functionInstance="one",
        ),
        AferoState(
            functionClass="b2",
            value="cool",
            lastUpdateTime=0,
            functionInstance="two",
        ),
    ],
    functions=[
        {
            "id": "af2f7826-990d-44bd-a8a1-d890438c7f1a",
            "functionClass": "b1",
            "functionInstance": None,
            "type": "category",
            "values": [
                {
                    "name": "True",
                },
                {
                    "name": "False",
                },
            ],
        },
        {
            "id": "af2f7826-990d-44bd-a8a1-d890438c7f1a",
            "functionClass": "b2",
            "functionInstance": "one",
            "type": "category",
            "values": [
                {
                    "name": "cool",
                },
                {
                    "name": "beans",
                },
            ],
        },
        {
            "id": "af2f7826-990d-44bd-a8a1-d890438c7f1a",
            "functionClass": "b2",
            "functionInstance": "two",
            "type": "category",
            "values": [
                {
                    "name": "cool",
                },
                {
                    "name": "beans",
                },
            ],
        },
    ],
)


test_device = AferoDevice(
    id="cool",
    device_id="cool-parent",
    model="bean",
    device_class="light",
    default_name="bean",
    default_image="bean",
    friendly_name="bean",
    states=[
        AferoState(
            functionClass="power",
            value="on",
            lastUpdateTime=0,
            functionInstance=None,
        ),
        AferoState(
            functionClass="mapped_beans",
            value="on",
            lastUpdateTime=0,
        ),
        AferoState(
            functionClass="mapped_beans",
            value="on",
            lastUpdateTime=0,
            functionInstance="bean1",
        ),
        AferoState(
            functionClass="mapped_beans",
            value="off",
            lastUpdateTime=0,
            functionInstance="bean2",
        ),
    ],
    functions=[],
)

test_device_update = AferoDevice(
    id="cool",
    device_id="cool-parent",
    model="bean",
    device_class="light",
    default_name="bean",
    default_image="bean",
    friendly_name="bean",
    states=[
        AferoState(
            functionClass="power",
            value="on",
            lastUpdateTime=0,
            functionInstance=None,
        ),
        AferoState(
            functionClass="mapped_beans",
            value="on",
            lastUpdateTime=0,
        ),
        AferoState(
            functionClass="mapped_beans",
            value="on",
            lastUpdateTime=0,
            functionInstance="bean1",
        ),
        AferoState(
            functionClass="mapped_beans",
            value="on",
            lastUpdateTime=0,
            functionInstance="bean2",
        ),
    ],
    functions=[],
)


def callback(polled_data: list[dict]):
    return event.CallbackResponse([], False)


class Example1ResourceController(BaseResourcesController):
    ITEM_TYPE_ID: models.ResourceTypes = models.ResourceTypes.DEVICE
    ITEM_TYPES: list[models.ResourceTypes] = [models.ResourceTypes.LIGHT]
    ITEM_CLS = StubResource
    DEVICE_SPLIT_CALLBACKS = {"nada": callback}
    ITEM_NUMBERS: dict[tuple[str, str | None], NumbersName] = {
        ("yup", None): NumbersName(unit="unit", display_name="disp"),
        ("nope", None): NumbersName(unit="unit", display_name=None),
        ("nope", "nope"): NumbersName(unit="unit", display_name=None),
    }

    async def initialize_elem(self, afero_dev: AferoDevice) -> StubResource:
        """Initialize the element"""
        self._logger.info("Initializing %s", afero_dev.id)
        on: StubFeatureBool | None = None
        beans: dict[str | None, StubFeatureInstance] = {}
        for state in afero_dev.states:
            if state.functionClass == "power":
                on = StubFeatureBool(
                    function_class=state.functionClass,
                    function_instance=state.functionInstance,
                    on=state.value == "on",
                )
            elif state.functionClass == "mapped_beans":
                beans[state.functionInstance] = StubFeatureInstance(
                    function_class=state.functionClass,
                    function_instance=state.functionInstance,
                    on=state.value == "on",
                )
        return StubResource(
            id=afero_dev.id,
            available=True,
            on=on,
            beans=beans,
            device_information=DeviceInformation(
                device_class=afero_dev.device_class,
            ),
        )

    async def update_elem(self, afero_dev: AferoDevice) -> set:
        updated_keys = set()
        cur_item = self.get_device(afero_dev.id)
        for state in afero_dev.states:
            if state.functionClass == "power":
                new_val = state.value == "on"
                if cur_item.on.on != new_val:
                    updated_keys.add("on")
                    cur_item.on.on = new_val
            elif state.functionClass == "mapped_beans":
                new_val = state.value == "on"
                if cur_item.beans[state.functionInstance].on != new_val:
                    updated_keys.add("on")
                    cur_item.beans[state.functionInstance].on = state.value == "on"
            elif (
                (update_key := await self.update_sensor(state, cur_item))
                or (update_key := await self.update_number(state, cur_item))
                or (update_key := await self.update_select(state, cur_item))
            ):
                updated_keys.add(update_key)
        return updated_keys


class Example2ResourceController(BaseResourcesController):
    ITEM_TYPE_ID: models.ResourceTypes = models.ResourceTypes.DEVICE
    ITEM_TYPES: list[models.ResourceTypes] = [models.ResourceTypes.LIGHT]
    ITEM_CLS = StubResource
    ITEM_SELECTS = {
        ("b1", None): "b1",
        ("b2", "one"): "b2-1",
        ("b2", "two"): "b2-2",
    }

    async def initialize_elem(self, afero_device: AferoDevice) -> StubResourceDict:
        """Initialize the element"""
        self._logger.info("Initializing %s", afero_device.id)
        selects: dict[tuple[str, str], SelectFeature] = {}
        for state in afero_device.states:
            if select := await self.initialize_select(afero_device.functions, state):
                selects[select[0]] = select[1]
        return StubResourceDict(
            id=afero_device.id,
            available=True,
            selects=selects,
            device_information=DeviceInformation(
                device_class=afero_device.device_class,
            ),
        )

    async def update_elem(self, afero_dev: AferoDevice) -> set:
        updated_keys = set()
        cur_item = self.get_device(afero_dev.id)
        for state in afero_dev.states:
            if update_key := await self.update_select(state, cur_item):
                updated_keys.add(update_key)
        return updated_keys


@pytest_asyncio.fixture
async def ex1_rc(bridge_with_acct_req):
    bridge_with_acct_req.add_controller("ex1", Example1ResourceController)
    await bridge_with_acct_req.initialize()
    yield bridge_with_acct_req.ex1


@pytest_asyncio.fixture
async def ex1_rc_mocked(mocked_bridge):
    mocked_bridge.add_controller("ex1", Example1ResourceController)
    await mocked_bridge.initialize()
    yield mocked_bridge.ex1


@pytest_asyncio.fixture
async def ex2_rc(bridge_with_acct_req):
    bridge_with_acct_req.add_controller("ex2", Example2ResourceController)
    await bridge_with_acct_req.initialize()
    yield bridge_with_acct_req.ex2


@pytest_asyncio.fixture
async def ex2_rc_mocked(mocked_bridge):
    mocked_bridge.add_controller("ex2", Example2ResourceController)
    await mocked_bridge.initialize()
    yield mocked_bridge.ex2


def test_init(ex1_rc):
    assert isinstance(ex1_rc._bridge, AferoBridgeV1)
    assert ex1_rc._items == {}
    ex1_rc._initialized = False
    assert not ex1_rc.initialized
    ex1_rc._initialized = True
    assert ex1_rc.initialized
    assert ex1_rc.subscribers == {ID_FILTER_ALL: []}


def test_basic(ex1_rc):
    ex1_rc._items = {"cool": "beans"}
    assert ex1_rc["cool"] == "beans"
    assert "cool" in ex1_rc
    for item in ex1_rc:
        assert item == "beans"
    assert ex1_rc.items == ["beans"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    (
        "init_elem",
        "evt_type",
        "item_id",
        "evt_data",
        "expected_devs",
        "expected_return",
    ),
    [
        # Device added
        (
            [],
            event.EventType.RESOURCE_ADDED,
            test_device.id,
            event.AferoEvent(
                type=event.EventType.RESOURCE_ADDED,
                device_id=test_device.id,
                device=test_device,
                force_forward=False,
            ),
            {test_device.id},
            replace(test_res),
        ),
        # Device not found
        (
            [],
            event.EventType.RESOURCE_UPDATED,
            test_device.id,
            event.AferoEvent(
                type=event.EventType.RESOURCE_UPDATED,
                device_id=test_device.id,
                device=test_device_update,
                force_forward=False,
            ),
            set(),
            None,
        ),
        # Device updated with changes
        (
            [test_device],
            event.EventType.RESOURCE_UPDATED,
            test_device.id,
            event.AferoEvent(
                type=event.EventType.RESOURCE_UPDATED,
                device_id=test_device.id,
                device=test_device_update,
                force_forward=False,
            ),
            {test_device.id},
            replace(test_res_update),
        ),
        # Device updated with no changes + dont force
        (
            [test_device],
            event.EventType.RESOURCE_UPDATED,
            test_device.id,
            event.AferoEvent(
                type=event.EventType.RESOURCE_UPDATED,
                device_id=test_device.id,
                device=test_device,
                force_forward=False,
            ),
            {test_device.id},
            None,
        ),
        # Device updated with no changes + force
        (
            [test_device],
            event.EventType.RESOURCE_UPDATED,
            test_device.id,
            event.AferoEvent(
                type=event.EventType.RESOURCE_UPDATED,
                device_id=test_device.id,
                device=test_device,
                force_forward=True,
            ),
            {test_device.id},
            replace(test_res),
        ),
        # Device deleted
        (
            [test_device],
            event.EventType.RESOURCE_DELETED,
            test_device.id,
            event.AferoEvent(
                type=event.EventType.RESOURCE_DELETED,
                device_id=test_device.id,
                force_forward=False,
            ),
            set(),
            replace(test_res),
        ),
        # Not a real event
        (
            [],
            event.EventType.RECONNECTED,
            test_device.id,
            event.AferoEvent(
                type=event.EventType.RECONNECTED,
                device_id=test_device.id,
                force_forward=False,
            ),
            set(),
            None,
        ),
    ],
)
async def test__handle_event_type(
    init_elem, evt_type, item_id, evt_data, expected_devs, expected_return, ex1_rc
):
    for elem in init_elem:
        ex1_rc._items[elem.id] = await ex1_rc.initialize_elem(elem)
        ex1_rc._bridge.add_device(elem.id, ex1_rc)
    assert (
        await ex1_rc._handle_event_type(evt_type, item_id, evt_data) == expected_return
    )
    if expected_return and evt_type != event.EventType.RESOURCE_DELETED:
        assert item_id in ex1_rc
    assert ex1_rc._bridge.tracked_devices == expected_devs


@pytest.mark.asyncio
@pytest.mark.parametrize("is_coroutine", [True, False])
@pytest.mark.parametrize(
    ("id_filter", "event_filter", "event_type", "expected"),
    [
        ("beans", event.EventType.RESOURCE_ADDED, event.EventType.RESOURCE_ADDED, True),
        (
            "beans",
            event.EventType.RESOURCE_ADDED,
            event.EventType.RESOURCE_UPDATED,
            False,
        ),
        (
            "not-a-bean",
            event.EventType.RESOURCE_ADDED,
            event.EventType.RESOURCE_ADDED,
            False,
        ),
    ],
)
async def test_emit_to_subscribers(
    is_coroutine, id_filter, event_filter, event_type, expected, ex1_rc, mocker
):
    callback = mocker.AsyncMock() if is_coroutine else mocker.Mock()
    ex1_rc.subscribe(callback, id_filter=id_filter, event_filter=event_filter)
    await ex1_rc.emit_to_subscribers(event_type, "beans", test_res)
    if expected:
        callback.assert_called_once()
    else:
        callback.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("mock_type", ["Mock", "AsyncMock"])
async def test_failing_subscriber_does_not_stop_the_others(
    ex1_rc_mocked, mocker, caplog, mock_type
):
    failing = getattr(mocker, mock_type)(side_effect=ValueError("not a number"))
    working = mocker.Mock()
    ex1_rc_mocked.subscribe(failing, id_filter="beans")
    ex1_rc_mocked.subscribe(working, id_filter="beans")
    await ex1_rc_mocked.emit_to_subscribers(
        event.EventType.RESOURCE_UPDATED, "beans", test_res
    )
    await ex1_rc_mocked._bridge.async_block_until_done()
    failing.assert_called_once()
    working.assert_called_once_with(event.EventType.RESOURCE_UPDATED, test_res)
    (record,) = [rec for rec in caplog.records if rec.levelname == "ERROR"]
    assert record.getMessage() == "A subscriber failed on beans"
    assert record.exc_info[0] is ValueError


@pytest.mark.asyncio
async def test_subscriber_that_cannot_be_called_does_not_stop_the_others(
    ex1_rc_mocked, mocker, caplog
):
    async def takes_nothing():
        """Miss the arguments that a subscriber is called with."""

    working = mocker.Mock()
    ex1_rc_mocked.subscribe(takes_nothing)
    ex1_rc_mocked.subscribe(working)
    await ex1_rc_mocked.emit_to_subscribers(
        event.EventType.RESOURCE_UPDATED, "beans", test_res
    )
    working.assert_called_once_with(event.EventType.RESOURCE_UPDATED, test_res)
    assert "A subscriber failed on beans" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("evt_type", "evt_data", "called"),
    [
        # No data
        (event.EventType.RECONNECTED, None, False),
        # data
        (
            event.EventType.RESOURCE_DELETED,
            event.AferoEvent(
                type=event.EventType.RESOURCE_DELETED,
                device_id=test_device.id,
                force_forward=False,
            ),
            True,
        ),
        # data but not an item
        (
            event.EventType.RESOURCE_UPDATED,
            event.AferoEvent(
                type=event.EventType.RESOURCE_UPDATED,
                device_id="no-thanks",
                device=test_device,
                force_forward=True,
            ),
            False,
        ),
    ],
)
async def test__handle_event(evt_type, evt_data, called, ex1_rc, mocker):
    ex1_rc._items[test_device.id] = await ex1_rc.initialize_elem(test_device)
    ex1_rc._bridge.add_device(test_device.id, ex1_rc)
    emitted = mocker.patch.object(ex1_rc, "emit_to_subscribers")
    await ex1_rc._handle_event(evt_type, evt_data)
    if called:
        emitted.assert_called_once()
    else:
        emitted.assert_not_called()


def mocked_get_filtered_devices(initial_data) -> list[AferoDevice]:
    valid = []
    for ind, element in enumerate(initial_data):
        if element["typeId"] != models.ResourceTypes.DEVICE.value:
            continue
        if ind % 2 == 0:
            valid.append(get_afero_device(element))
    return valid


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("get_filtered_devices", "expected_ids"),
    [
        (
            False,
            {
                "23a7798e-a4f9-4383-9388-45ecba34b8e0",
                "d2e65b0c-45d3-4921-8f3f-5c24dd4a9e31",
                "e3119bb5-a84c-40d8-ad70-1c5c36ef9984",
            },
        ),
        (
            mocked_get_filtered_devices,
            {
                "4759396c-a5b0-4bdc-8ba0-76278fe5b300",
                "d2e65b0c-45d3-4921-8f3f-5c24dd4a9e31",
                "02396c96-4e10-4f58-b6fb-4aacab692d65",
            },
        ),
    ],
)
async def test__get_valid_devices(get_filtered_devices, expected_ids, ex1_rc):
    data = utils.get_raw_dump("raw_hs_data.json")
    if get_filtered_devices:
        ex1_rc.get_filtered_devices = get_filtered_devices
    devices = await ex1_rc._get_valid_devices(data)
    assert len(devices) == len(expected_ids)
    for device in devices:
        assert device.id in expected_ids


@pytest.mark.asyncio
async def test_initialize_not_needed(ex1_rc, mocker):
    check = mocker.patch.object(ex1_rc, "_get_valid_devices")
    ex1_rc._initialized = True
    await ex1_rc.initialize()
    check.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("item_types", [True])
async def test_initialize(item_types, ex1_rc, mocker):
    ex1_rc._initialized = False
    mocker.patch.object(ex1_rc, "_handle_event")
    before = len(ex1_rc._bridge.events._subscribers)
    await ex1_rc.initialize()
    # One EventStream subscription per initialize(); do not hard-code the
    # bridge-wide total (it grows when controllers or DeviceController hooks
    # are added).
    assert len(ex1_rc._bridge.events._subscribers) == before + 1
    assert "nada" in ex1_rc._bridge.events.registered_multiple_devices
    assert ex1_rc._bridge.events.registered_multiple_devices["nada"] == callback


@pytest.mark.asyncio
@pytest.mark.parametrize(
    (
        "state",
        "expected_name",
        "expected_unit",
    ),
    [
        (
            AferoState(
                functionClass="yup",
                functionInstance=None,
                value=60,
            ),
            "disp",
            "unit",
        ),
        (
            AferoState(
                functionClass="nope",
                functionInstance=None,
                value=60,
            ),
            "nope",
            "unit",
        ),
        (
            AferoState(
                functionClass="nope",
                functionInstance="nope",
                value=60,
            ),
            "nope-nope",
            "unit",
        ),
    ],
)
async def test_initialize_number(state, expected_name, expected_unit, ex1_rc):
    func_def = {"values": [{"range": {"min": 60, "max": 1800, "step": 60}}]}
    _, number = await ex1_rc.initialize_number(func_def, state)
    assert number == NumbersFeature(
        function_class=state.functionClass,
        function_instance=state.functionInstance,
        value=state.value,
        min=60,
        max=1800,
        step=60,
        name=expected_name,
        unit=expected_unit,
    )


@pytest.mark.parametrize(
    ("id_filter", "event_filter", "expected", "expected_unsub"),
    [
        # No ID filter
        (None, None, {"*": [(min, None)]}, {"*": []}),
        # ID filter
        ("beans", None, {"*": [], "beans": [(min, None)]}, {"*": [], "beans": []}),
        # ID filter as a tuple
        (
            ("beans", "double_beans"),
            (event.EventType.RESOURCE_ADDED,),
            {
                "*": [],
                "beans": [(min, (event.EventType.RESOURCE_ADDED,))],
                "double_beans": [(min, (event.EventType.RESOURCE_ADDED,))],
            },
            {"*": [], "beans": [], "double_beans": []},
        ),
    ],
)
def test_subscribe(id_filter, event_filter, expected, expected_unsub, ex1_rc):
    unsub = ex1_rc.subscribe(min, id_filter=id_filter, event_filter=event_filter)
    assert ex1_rc._subscribers == expected
    unsub()
    assert ex1_rc._subscribers == expected_unsub


def test_subscribe_with_starting(ex1_rc):
    ex1_rc.subscribe(min, id_filter="cool")
    unsub2 = ex1_rc.subscribe(min, id_filter="cool2")
    assert ex1_rc._subscribers == {
        "*": [],
        "cool": [(min, None)],
        "cool2": [(min, None)],
    }
    unsub2()
    assert ex1_rc._subscribers == {"*": [], "cool": [(min, None)], "cool2": []}


@pytest.mark.asyncio
async def test__process_state_update(ex1_rc):
    ex1_rc._items[test_res.id] = await ex1_rc.initialize_elem(test_device)
    ex1_rc._bridge.add_device(test_res.id, ex1_rc)
    await ex1_rc._process_state_update(
        ex1_rc._items[test_res.id],
        test_res.id,
        [
            {
                "functionClass": "mapped_beans",
                "value": "off",
                "lastUpdateTime": 0,
                "functionInstance": "bean2",
            }
        ],
    )
    assert ex1_rc._items[test_res.id].beans["bean2"].on is False
    update_req = await ex1_rc._bridge.events._event_queue.get()
    assert update_req["device"].id == "cool"
    assert update_req["device_id"] == "cool"
    assert update_req["force_forward"] is True
    assert update_req["type"] == event.EventType.RESOURCE_UPDATED
    state_update = update_req["device"].states[0]
    assert state_update.functionClass == "mapped_beans"
    assert state_update.functionInstance == "bean2"
    assert state_update.value == "off"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("temperature_unit"),
    [
        (TemperatureUnit.CELSIUS),
        (TemperatureUnit.FAHRENHEIT),
    ],
)
@pytest.mark.parametrize(
    ("response", "response_err", "states", "expected_call", "expected", "messages"),
    [
        # Happy path
        (
            {"status": 200},
            None,
            [
                {
                    "functionClass": "mapped_beans",
                    "value": "off",
                    "lastUpdateTime": 0,
                    "functionInstance": "bean2",
                }
            ],
            {
                "json": {
                    "metadeviceId": "cool",
                    "values": [
                        {
                            "functionClass": "mapped_beans",
                            "value": "off",
                            "lastUpdateTime": 0,
                            "functionInstance": "bean2",
                        }
                    ],
                },
                "headers": {
                    "host": v1_const.AFERO_CLIENTS["hubspace"]["API_DATA_HOST"],
                    "content-type": "application/json; charset=utf-8",
                },
                "params": {},
            },
            True,
            [],
        ),
        # Failed update
        (
            {"status": 400},
            None,
            [
                {
                    "functionClass": "mapped_beans",
                    "value": "off",
                    "lastUpdateTime": 0,
                    "functionInstance": "bean2",
                }
            ],
            {
                "json": {
                    "metadeviceId": "cool",
                    "values": [
                        {
                            "functionClass": "mapped_beans",
                            "value": "off",
                            "lastUpdateTime": 0,
                            "functionInstance": "bean2",
                        }
                    ],
                },
                "headers": {
                    "host": v1_const.AFERO_CLIENTS["hubspace"]["API_DATA_HOST"],
                    "content-type": "application/json; charset=utf-8",
                },
                "params": {},
            },
            False,
            ["Invalid update provided for cool using"],
        ),
        # Retry exception
        (
            None,
            ExceededMaximumRetries,
            [
                {
                    "functionClass": "mapped_beans",
                    "value": "off",
                    "lastUpdateTime": 0,
                    "functionInstance": "bean2",
                }
            ],
            {
                "json": {
                    "metadeviceId": "cool",
                    "values": [
                        {
                            "functionClass": "mapped_beans",
                            "value": "off",
                            "lastUpdateTime": 0,
                            "functionInstance": "bean2",
                        }
                    ],
                },
                "headers": {
                    "host": v1_const.AFERO_CLIENTS["hubspace"]["API_DATA_HOST"],
                    "content-type": "application/json; charset=utf-8",
                },
                "params": {},
            },
            False,
            ["Maximum retries exceeded for cool"],
        ),
    ],
)
async def test_update_afero_api(
    temperature_unit,
    response,
    response_err,
    states,
    expected_call,
    expected,
    messages,
    ex1_rc,
    mock_aioresponse,
    caplog,
):
    device_id = "cool"
    ex1_rc._bridge.temperature_unit = temperature_unit
    mock_response_url = ex1_rc._bridge.generate_api_url(
        v1_const.AFERO_GENERICS["API_DEVICE_STATE_ENDPOINT"].format(
            ex1_rc._bridge.account_id, str(device_id)
        )
    )
    query_url = mock_response_url[:]
    if temperature_unit == TemperatureUnit.FAHRENHEIT:
        expected_call["params"]["units"] = temperature_unit.value
        mock_response_url = f"{mock_response_url}?units={temperature_unit.value}"
    else:
        # There is something weird with the tests where this is leaking from previous tests
        expected_call["params"].pop("units", None)
    if response:
        mock_aioresponse.put(mock_response_url, **response)
    if response_err:
        ex1_rc._bridge.request.side_effect = response_err
    if expected:
        assert await ex1_rc.update_afero_api(device_id, states) is not False
    else:
        assert await ex1_rc.update_afero_api(device_id, states) == expected
    if expected_call:
        ex1_rc._bridge.request.assert_called_with("put", query_url, **expected_call)
    else:
        ex1_rc._bridge.request.assert_not_called()
    for message in messages:
        assert message in caplog.text


@pytest.mark.asyncio
async def test_update_dev_not_found(ex1_rc, caplog, mocker):
    caplog.set_level(logging.DEBUG)
    update_afero_api = mocker.patch.object(ex1_rc, "update_afero_api")
    await ex1_rc.update("not-a-device")
    update_afero_api.assert_not_awaited()
    assert "Unable to update device not-a-device as it does not exist" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("obj_in", "states", "expected_states", "expected_item", "successful"),
    [
        # Obj in without updates
        (StubResourcePut(on=None, beans=None), None, None, test_res, True),
        # Obj in with updates
        (
            StubResourcePut(
                on=None,
                beans=StubFeatureInstance(
                    function_class="mapped_beans",
                    function_instance="bean2",
                    on=True,
                ),
            ),
            None,
            [
                {
                    "functionClass": "mapped_beans",
                    "functionInstance": "bean2",
                    "value": "on",
                    "lastUpdateTime": MOCK_LAST_UPDATE_TIME_MS,
                }
            ],
            test_res_update,
            True,
        ),
        # Obj in with unsuccessful updates
        (
            StubResourcePut(
                on=None,
                beans=StubFeatureInstance(
                    function_class="mapped_beans",
                    function_instance="bean2",
                    on=True,
                ),
            ),
            None,
            [
                {
                    "functionClass": "mapped_beans",
                    "functionInstance": "bean2",
                    "value": "on",
                    "lastUpdateTime": MOCK_LAST_UPDATE_TIME_MS,
                }
            ],
            test_res,
            False,
        ),
        # Manual states
        (
            None,
            [
                {
                    "functionClass": "mapped_beans",
                    "functionInstance": "bean2",
                    "value": "on",
                }
            ],
            [
                {
                    "functionClass": "mapped_beans",
                    "functionInstance": "bean2",
                    "value": "on",
                    "lastUpdateTime": MOCK_LAST_UPDATE_TIME_MS,
                }
            ],
            test_res_update,
            True,
        ),
    ],
)
async def test_update(
    obj_in, states, expected_states, expected_item, successful, ex1_rc_mocked, mocker
):
    ex1_rc = ex1_rc_mocked
    await ex1_rc.initialize()
    patch_last_update_time(mocker)
    await ex1_rc._bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(test_device)]
    )
    await ex1_rc._bridge.async_block_until_done()
    if successful:
        resp = mocker.AsyncMock()
        resp.status = 200
        json_resp = mocker.AsyncMock()
        json_resp.return_value = {
            "metadeviceId": test_device.id,
            "values": expected_states,
        }
        resp.json = json_resp
        update_afero_api = mocker.patch.object(
            ex1_rc, "update_afero_api", return_value=resp
        )
    else:
        update_afero_api = mocker.patch.object(
            ex1_rc, "update_afero_api", return_value=False
        )
    await ex1_rc.update(test_device.id, obj_in=obj_in, states=states)
    if not expected_states:
        update_afero_api.assert_not_awaited()
    else:
        update_afero_api.assert_awaited_once_with(test_device.id, expected_states)
    await ex1_rc._bridge.async_block_until_done()
    assert ex1_rc._items[test_device.id] == expected_item


@pytest.mark.asyncio
async def test_update_ignores_unsolicited_response_fields(ex1_rc_mocked, mocker):
    """PUT responses must not apply class/instance pairs we did not send."""
    ex1_rc = ex1_rc_mocked
    await ex1_rc.initialize()
    patch_last_update_time(mocker)
    await ex1_rc._bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(test_device)]
    )
    await ex1_rc._bridge.async_block_until_done()
    assert ex1_rc[test_device.id].on.on is True
    assert ex1_rc[test_device.id].beans["bean2"].on is False

    resp = mocker.AsyncMock()
    resp.status = 200
    json_resp = mocker.AsyncMock()
    json_resp.return_value = {
        "metadeviceId": test_device.id,
        "values": [
            {
                "functionClass": "power",
                "functionInstance": None,
                "value": "off",
            },
            {
                "functionClass": "mapped_beans",
                "functionInstance": "bean1",
                "value": "off",
            },
            {
                # Same class, different instance — must not apply.
                "functionClass": "mapped_beans",
                "functionInstance": "bean2",
                "value": "on",
            },
        ],
    }
    resp.json = json_resp
    update_afero_api = mocker.patch.object(
        ex1_rc, "update_afero_api", return_value=resp
    )

    await ex1_rc.update(
        test_device.id,
        states=[
            {
                "functionClass": "mapped_beans",
                "functionInstance": "bean1",
                "value": "off",
            }
        ],
    )
    update_afero_api.assert_awaited_once_with(
        test_device.id,
        [
            {
                "functionClass": "mapped_beans",
                "functionInstance": "bean1",
                "lastUpdateTime": MOCK_LAST_UPDATE_TIME_MS,
                "value": "off",
            }
        ],
    )
    await ex1_rc._bridge.async_block_until_done()
    # Echoed power:off and mapped_beans/bean2 must be ignored.
    assert ex1_rc[test_device.id].on.on is True
    assert ex1_rc[test_device.id].beans["bean1"].on is False
    assert ex1_rc[test_device.id].beans["bean2"].on is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("device", "obj_in", "states", "expected_states", "expected_item", "successful"),
    [
        (
            test_device_dict,
            StubResourceDictPut(
                selects={
                    ("b1", None): SelectFeature(
                        function_class="b1",
                        function_instance=None,
                        selected="False",
                        selects={"True", "False"},
                        name="b1",
                    ),
                    ("b2", "one"): SelectFeature(
                        function_class="b2",
                        function_instance="one",
                        selected="cool",
                        selects={"beans", "cool"},
                        name="b2-1",
                    ),
                    ("b2", "two"): SelectFeature(
                        function_class="b2",
                        function_instance="two",
                        selected="beans",
                        selects={"beans", "cool"},
                        name="b2-2",
                    ),
                },
            ),
            None,
            [
                {
                    "functionClass": "b1",
                    "functionInstance": None,
                    "value": "False",
                    "lastUpdateTime": MOCK_LAST_UPDATE_TIME_MS,
                },
                {
                    "functionClass": "b2",
                    "functionInstance": "one",
                    "value": "cool",
                    "lastUpdateTime": MOCK_LAST_UPDATE_TIME_MS,
                },
                {
                    "functionClass": "b2",
                    "functionInstance": "two",
                    "value": "beans",
                    "lastUpdateTime": MOCK_LAST_UPDATE_TIME_MS,
                },
            ],
            test_res_update_dict,
            True,
        ),
    ],
)
async def test_update_dict(
    device,
    obj_in,
    states,
    expected_states,
    expected_item,
    successful,
    ex2_rc_mocked,
    mocker,
):
    ex2_rc = ex2_rc_mocked
    await ex2_rc.initialize()
    patch_last_update_time(mocker)
    ex2_rc._items[device.id] = await ex2_rc.initialize_elem(device)
    ex2_rc._bridge.add_device(device.id, ex2_rc)
    ex2_rc._bridge.add_afero_dev(device)
    if successful:
        json_resp = mocker.AsyncMock(
            return_value={"metadeviceId": test_device.id, "values": expected_states}
        )
    else:
        json_resp = mocker.AsyncMock(return_value=False)
    resp = mocker.AsyncMock()
    resp.json = json_resp
    update_afero_api = mocker.patch.object(
        ex2_rc, "update_afero_api", return_value=resp
    )
    await ex2_rc.update(device.id, obj_in=obj_in, states=states)
    if not expected_states:
        update_afero_api.assert_not_awaited()
    else:
        update_afero_api.assert_awaited_once_with(device.id, expected_states)
    await ex2_rc._bridge.async_block_until_done()
    assert ex2_rc._items[device.id] == expected_item


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("starting_items", "device_id", "expected"),
    [
        ({"cool": "beans"}, "not-a-device", None),
        ({"cool": "beans"}, "cool", "beans"),
    ],
)
async def test_get_device(ex1_rc, starting_items, device_id, expected):
    ex1_rc._items = starting_items
    if not expected:
        with pytest.raises(DeviceNotFound):
            ex1_rc.get_device(device_id)
    else:
        assert ex1_rc.get_device(device_id) == expected


async def callback_test(elem, update_vals: dataclass):
    for f in fields(update_vals):
        if f.name == "callback":
            continue
        cur_val = getattr(update_vals, f.name, None)
        elem_val = getattr(elem, f.name)
        if cur_val is None:
            continue
        # There is probably a better way to approach this
        if not str(f.type).startswith("dict"):
            # Special processing for dicts
            if isinstance(elem_val, dict):
                cur_val = {getattr(cur_val, "function_instance", None): cur_val}
                getattr(elem, f.name).update(cur_val)
            else:
                setattr(elem, f.name, cur_val)
        else:
            elem_val.update(cur_val)


def test_dataclass_to_afero_rejects_unsupported_feature_type():
    @dataclass
    class UnsupportedPut:
        value: str

    with pytest.raises(TypeError, match="Unsupported Put feature type"):
        dataclass_to_afero(
            object(),
            UnsupportedPut(value="not-a-feature"),
            send_duplicate_states=True,
        )


@pytest.mark.parametrize(
    ("elem", "update_obj", "send_duplicate_states", "expected"),
    [
        # Empty
        (
            replace(test_res_default_dict),
            StubResourceDictPut(selects={}),
            False,
            [],
        ),
        # Dont match each other - test continue
        (
            replace(test_res_default_dict),
            StubResourcePut(on=None, beans=None),
            False,
            [],
        ),
        # No updates
        (
            replace(test_res_default_dict),
            StubResourceDictPut(
                selects={
                    ("b2", "two"): SelectFeature(
                        function_class="b2",
                        function_instance="two",
                        selected="cool",
                        selects={"beans", "cool"},
                        name="b2-2",
                    ),
                }
            ),
            False,
            [],
        ),
        # Test dict mapping
        (
            replace(test_res_default_dict),
            StubResourceDictPut(
                selects={
                    ("b1", None): SelectFeature(
                        function_class="b1",
                        function_instance=None,
                        selected="False",
                        selects={"True", "False"},
                        name="b1",
                    ),
                    ("b2", "one"): SelectFeature(
                        function_class="b2",
                        function_instance="one",
                        selected="cool",
                        selects={"beans", "cool"},
                        name="b2-1",
                    ),
                    ("b2", "two"): SelectFeature(
                        function_class="b2",
                        function_instance="two",
                        selected="beans",
                        selects={"beans", "cool"},
                        name="b2-2",
                    ),
                },
            ),
            False,
            [
                {
                    "functionClass": "b1",
                    "functionInstance": None,
                    "value": "False",
                    "lastUpdateTime": MOCK_LAST_UPDATE_TIME_MS,
                },
                {
                    "functionClass": "b2",
                    "functionInstance": "one",
                    "value": "cool",
                    "lastUpdateTime": MOCK_LAST_UPDATE_TIME_MS,
                },
                {
                    "functionClass": "b2",
                    "functionInstance": "two",
                    "value": "beans",
                    "lastUpdateTime": MOCK_LAST_UPDATE_TIME_MS,
                },
            ],
        ),
        # Test non-dict mapping
        (
            replace(test_res),
            StubResourcePut(
                on=StubFeatureBool(
                    function_class="power", function_instance=None, on=False
                ),
                beans=StubFeatureInstance(
                    function_class="mapped_beans",
                    function_instance="bean2",
                    on=True,
                ),
            ),
            False,
            [
                {
                    "functionClass": "power",
                    "functionInstance": None,
                    "lastUpdateTime": MOCK_LAST_UPDATE_TIME_MS,
                    "value": False,
                },
                {
                    "value": "on",
                    "functionClass": "mapped_beans",
                    "functionInstance": "bean2",
                    "lastUpdateTime": MOCK_LAST_UPDATE_TIME_MS,
                },
            ],
        ),
        # Testing a list
        (
            StubResourceList(
                the_beans=ReturnsAListFeature(
                    function_class="bean-type",
                    function_instance=None,
                    useless_value=True,
                )
            ),
            StubResourceListPut(
                the_beans=ReturnsAListFeature(
                    function_class="bean-type",
                    function_instance=None,
                    useless_value=False,
                )
            ),
            False,
            [
                {
                    "value": "cool",
                    "functionClass": "bean-type",
                    "functionInstance": "temperature",
                    "lastUpdateTime": MOCK_LAST_UPDATE_TIME_MS,
                },
                {
                    "value": "bean",
                    "functionClass": "bean-type",
                    "functionInstance": "warmth",
                    "lastUpdateTime": MOCK_LAST_UPDATE_TIME_MS,
                },
            ],
        ),
        # Testing when a value does not change
        (
            StubResourceList(
                the_beans=ReturnsAListFeature(
                    function_class="bean-type",
                    function_instance=None,
                    useless_value=True,
                )
            ),
            StubResourceListPut(
                the_beans=ReturnsAListFeature(
                    function_class="bean-type",
                    function_instance=None,
                    useless_value=True,
                )
            ),
            False,
            [],
        ),
        # Scalar Put against dict-backed cache: unchanged instance is suppressed
        (
            replace(test_res),
            StubResourcePut(
                on=None,
                beans=StubFeatureInstance(
                    on=False,
                    function_class="mapped_beans",
                    function_instance="bean2",
                ),
            ),
            False,
            [],
        ),
        # Scalar Put against dict-backed cache: changed instance is sent
        (
            replace(test_res),
            StubResourcePut(
                on=None,
                beans=StubFeatureInstance(
                    on=True,
                    function_class="mapped_beans",
                    function_instance="bean2",
                ),
            ),
            False,
            [
                {
                    "value": "on",
                    "functionClass": "mapped_beans",
                    "functionInstance": "bean2",
                    "lastUpdateTime": MOCK_LAST_UPDATE_TIME_MS,
                },
            ],
        ),
        # Test duplicates
        (
            replace(test_res_default_dict),
            StubResourceDictPut(
                selects={
                    ("b2", "two"): SelectFeature(
                        function_class="b2",
                        function_instance="two",
                        selected="cool",
                        selects={"beans", "cool"},
                        name="b2-2",
                    ),
                }
            ),
            True,
            [
                {
                    "functionClass": "b2",
                    "functionInstance": "two",
                    "lastUpdateTime": MOCK_LAST_UPDATE_TIME_MS,
                    "value": "cool",
                },
            ],
        ),
    ],
)
def test_dataclass_to_afero(elem, update_obj, send_duplicate_states, expected, mocker):
    patch_last_update_time(mocker)
    assert dataclass_to_afero(elem, update_obj, send_duplicate_states) == expected


@pytest.mark.parametrize(
    ("function_class", "function_instance", "current_value", "expected"),
    [
        # Non-dict val
        (
            "cool",
            "beans",
            "super-beans",
            {
                "functionClass": "cool",
                "functionInstance": "beans",
                "lastUpdateTime": MOCK_LAST_UPDATE_TIME_MS,
                "value": "super-beans",
            },
        ),
    ],
)
def test_get_afero_state_from_feature(
    function_class, function_instance, current_value, expected, mocker
):
    patch_last_update_time(mocker)
    assert (
        get_afero_state_from_feature(
            function_class,
            function_instance,
            current_value,
        )
        == expected
    )


@pytest.mark.parametrize(
    ("states", "expected"),
    [
        (
            [
                {
                    "functionClass": "beans",
                    "functionInstance": "cool",
                    "requestMetadata": {"source": "manual"},
                    "value": 12,
                },
                {
                    "functionClass": "beans",
                    "functionInstance": "cool2",
                    "value": 12,
                },
            ],
            [
                {
                    "functionClass": "beans",
                    "functionInstance": "cool",
                    "lastUpdateTime": MOCK_LAST_UPDATE_TIME_MS,
                    "requestMetadata": {"source": "manual"},
                    "value": 12,
                },
                {
                    "functionClass": "beans",
                    "functionInstance": "cool2",
                    "lastUpdateTime": MOCK_LAST_UPDATE_TIME_MS,
                    "value": 12,
                },
            ],
        )
    ],
)
def test_get_afero_states_from_list(states, expected, mocker):
    patch_last_update_time(mocker)
    assert get_afero_states_from_list(states) == expected


def test_unsubscribe(ex1_rc):
    assert ex1_rc._subscribers == {"*": []}

    def whatever(*args, **kwargs):
        pass

    unsub = ex1_rc.subscribe(whatever, id_filter="beans")
    unsub2 = ex1_rc.subscribe(whatever, id_filter="beans2")
    assert ex1_rc._subscribers == {
        "*": [],
        "beans": [(whatever, None)],
        "beans2": [(whatever, None)],
    }
    ex1_rc._subscribers = {"*": [], "beans": [(whatever, None)]}
    # Ensure no error if unsub called if its somehow removed
    unsub2()
    ex1_rc._subscribers = {"*": [], "beans": [(whatever, None)]}
    unsub()
    assert ex1_rc._subscribers == {"*": [], "beans": []}


def light_with(function_class: str, value) -> list[dict]:
    """Return a light as the cloud sends it, with one state changed."""
    raw = utils.create_hs_raw_from_dump("light-a21.json")
    for state in raw[0]["state"]["values"]:
        if state["functionClass"] == function_class:
            state["value"] = value
    return raw


@pytest.mark.asyncio
async def test_device_that_cannot_be_loaded_is_tried_again(mocked_bridge, caplog):
    """It is added as soon as it can be read, and logged once until then."""
    events = []
    mocked_bridge.lights.subscribe(lambda evt_type, item: events.append(evt_type))

    async def poll(raw):
        await mocked_bridge.events.generate_events_from_data(raw)
        await settle(mocked_bridge)
        return [rec.getMessage() for rec in caplog.records if rec.levelname == "ERROR"]

    for _ in range(2):
        (error,) = await poll(light_with("brightness", None))
    assert error.startswith("Unable to load friendly-device-")
    assert mocked_bridge.lights.items == []
    assert events == []

    await poll(light_with("brightness", 50))
    (item,) = mocked_bridge.lights.items
    assert item.dimming.brightness == 50
    assert events == [event.EventType.RESOURCE_ADDED]
    assert mocked_bridge.get_device_controller(item.id) is mocked_bridge.lights
    # It was fine in between, so this is news
    assert len(await poll(light_with("brightness", None))) == 2
    # And so it is for a device that was removed and is back
    await poll([])
    assert mocked_bridge.lights.items == []
    assert len(await poll(light_with("brightness", None))) == 3


@pytest.mark.asyncio
async def test_device_is_loaded_by_a_state_poll_or_push(mocked_bridge):
    """It does not have to wait for the next discovery."""
    raw = light_with("brightness", None)
    await mocked_bridge.events.generate_events_from_data(raw)
    await settle(mocked_bridge)
    assert mocked_bridge.lights.items == []
    device = mocked_bridge.get_afero_device(raw[0]["id"])
    for state in device.states:
        if state.functionClass == "brightness":
            state.value = 50
    await mocked_bridge.events.generate_events_from_update(device)
    await settle(mocked_bridge)
    (item,) = mocked_bridge.lights.items
    assert item.dimming.brightness == 50


@pytest.mark.asyncio
async def test_update_that_fails_halfway_is_announced(mocked_bridge, caplog):
    """Subscribers hear of what did change, or they would never see it."""
    await mocked_bridge.events.generate_events_from_data(light_with("power", "on"))
    await settle(mocked_bridge)
    (light,) = mocked_bridge.lights.items
    seen = []
    mocked_bridge.lights.subscribe(lambda evt_type, item: seen.append(item.on.on))

    raw = light_with("power", "off")
    states = raw[0]["state"]["values"]
    states.sort(key=lambda state: state["functionClass"] != "power")
    states.append(
        {"functionClass": "brightness", "functionInstance": None, "value": None}
    )
    # The second poll has nothing new, and the third has
    for power, expected in (("off", [False]), ("off", [False]), ("on", [False, True])):
        states[0]["value"] = power
        await mocked_bridge.events.generate_events_from_data(copy.deepcopy(raw))
        await settle(mocked_bridge)
        assert light.on.on is (power == "on")
        assert seen == expected
    (error,) = [rec for rec in caplog.records if rec.levelname == "ERROR"]
    assert error.getMessage().startswith("Unable to update friendly-device-")


@pytest.mark.asyncio
async def test_failing_device_that_was_unavailable_is_announced(mocked_bridge, mocker):
    """What changed since the last failure counts too, not only what the poll changed."""
    raw = light_with("available", True)
    await mocked_bridge.events.generate_events_from_data(copy.deepcopy(raw))
    await settle(mocked_bridge)
    seen = []
    mocked_bridge.lights.subscribe(lambda evt_type, item: seen.append(item.available))
    states = raw[0]["state"]["values"]
    states.sort(key=lambda state: state["functionClass"] != "available")
    states.append(
        {"functionClass": "brightness", "functionInstance": None, "value": None}
    )

    async def failing_poll():
        await mocked_bridge.events.generate_events_from_data(copy.deepcopy(raw))
        await settle(mocked_bridge)

    await failing_poll()
    mocker.patch.object(
        mocked_bridge, "_fetch_device_states", side_effect=web_exceptions.HTTPForbidden
    )
    await mocked_bridge.fetch_all_device_states()
    await failing_poll()
    await failing_poll()
    assert seen == [True, False, True]


def split_off(raw: list[dict], function_class: str) -> dict:
    """Take a state from what the cloud sends, and return it."""
    states = raw[0]["state"]["values"]
    (state,) = [item for item in states if item["functionClass"] == function_class]
    states.remove(state)
    return state


@pytest.fixture
async def dimmable_later(mocked_bridge):
    """Return a light found without its brightness, and a poll that has it."""
    raw = light_with("power", "on")
    brightness = split_off(raw, "brightness")
    power = split_off(raw, "power")
    raw[0]["state"]["values"].append(power)
    await mocked_bridge.events.generate_events_from_data(copy.deepcopy(raw))
    await settle(mocked_bridge)
    (light,) = mocked_bridge.lights.items
    assert light.dimming is None
    # Reported before the power, which has to be updated as well
    raw[0]["state"]["values"].insert(0, brightness)

    async def poll(brightness_value, power_value):
        brightness["value"] = brightness_value
        power["value"] = power_value
        await mocked_bridge.events.generate_events_from_data(copy.deepcopy(raw))
        await settle(mocked_bridge)
        assert mocked_bridge.lights[light.id] is light

    return light, poll


@pytest.mark.asyncio
async def test_function_reported_after_discovery(mocked_bridge, dimmable_later, caplog):
    """The brightness is added to the light, and does not stop what comes after it."""
    light, poll = dimmable_later
    seen = []
    mocked_bridge.lights.subscribe(lambda *event_data: seen.append(event_data))
    for brightness, power in ((40, "off"), (60, "on"), (60, "on")):
        await poll(brightness, power)
        assert light.dimming.brightness == brightness
        assert light.on.on is (power == "on")
    # The last poll has nothing new
    assert seen == [(event.EventType.RESOURCE_UPDATED, light)] * 2
    assert not [rec for rec in caplog.records if rec.levelname == "ERROR"]


@pytest.mark.asyncio
async def test_only_a_late_function_is_announced(mocked_bridge, dimmable_later):
    """Nothing else has to change for subscribers to hear about it."""
    light, poll = dimmable_later
    seen = []
    mocked_bridge.lights.subscribe(lambda _, item: seen.append(item.dimming.brightness))
    await poll(40, "on")
    assert seen == [40]


@pytest.mark.asyncio
async def test_late_function_that_cannot_be_read(dimmable_later, caplog):
    """It is added once it is fine, and logged once until then."""
    light, poll = dimmable_later
    caplog.set_level("DEBUG")
    for _ in range(2):
        await poll("zz-unknown", "on")
        assert light.dimming is None
    assert f"Unable to add to {light.id}: ValueError" in caplog.text
    assert len([rec for rec in caplog.records if rec.levelname == "ERROR"]) == 1
    await poll(40, "off")
    assert light.dimming.brightness == 40
    assert light.on.on is False
