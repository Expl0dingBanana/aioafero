import asyncio
from contextlib import asynccontextmanager
from dataclasses import asdict
import json
import logging
import re
from unittest.mock import AsyncMock, Mock
from urllib.parse import urlencode

from aiohttp import web_exceptions
from aiohttp.client_exceptions import ClientConnectionError, ClientResponseError
import pytest

from aioafero import AferoDevice, AferoState, EventType, InvalidAuth, SplitDeviceId
from aioafero.errors import AferoError, DeviceNotFound, ExceededMaximumRetries
from aioafero.v1 import (
    AferoBridgeV1,
    TemperatureUnit,
    TokenData,
    add_secret,
    auth,
    v1_const,
)
from aioafero.v1.controllers.blinds import BlindsController, BlindsGatewayController
from aioafero.v1.controllers.device import DeviceController
from aioafero.v1.controllers.event import EventStream
from aioafero.v1.controllers.fan import FanController
from aioafero.v1.controllers.light import LightController
from aioafero.v1.controllers.lock import LockController
from aioafero.v1.controllers.switch import SwitchController
from aioafero.v1.controllers.valve import ValveController

from . import utils


async def build_url(base_url: str, qs: dict[str, str]) -> str:
    return f"{base_url}?{urlencode(qs)}"


zandra_light = utils.create_devices_from_data("fan-ZandraFan.json")[1]


@pytest.mark.asyncio
async def test_context_manager(mocker, aio_sess):
    bridge = AferoBridgeV1("username", "mock-refresh-token", session=aio_sess)
    bridge._close_session = False
    init = mocker.AsyncMock()
    close = mocker.AsyncMock()
    mocker.patch.object(bridge, "initialize", init)
    mocker.patch.object(bridge, "close", close)

    async with bridge as entered:
        assert entered is bridge

    init.assert_awaited_once()
    close.assert_awaited_once()


@pytest.mark.asyncio
async def test_open(mocker):
    init = mocker.patch.object(
        AferoBridgeV1, "initialize", new_callable=mocker.AsyncMock
    )
    block = mocker.patch.object(
        AferoBridgeV1, "async_block_until_done", new_callable=mocker.AsyncMock
    )

    bridge = await AferoBridgeV1.open(
        "username",
        "mock-refresh-token",
        polling_interval=15,
    )

    assert isinstance(bridge, AferoBridgeV1)
    assert bridge._events.polling_interval == 15
    init.assert_awaited_once()
    block.assert_awaited_once()
    await bridge.close()


@pytest.mark.asyncio
async def test_close_closes_owned_session(mocker):
    mocker.patch.object(AferoBridgeV1, "initialize", mocker.AsyncMock())
    mocker.patch.object(AferoBridgeV1, "async_block_until_done", mocker.AsyncMock())
    bridge = await AferoBridgeV1.open("username", "mock-refresh-token")
    # wraps= so the real session is still closed (avoids 3.14 ResourceWarning).
    close_session = mocker.patch.object(
        bridge._web_session, "close", wraps=bridge._web_session.close
    )
    await bridge.close()
    close_session.assert_awaited_once()


@pytest.mark.asyncio
async def test_open_closes_session_on_initialize_failure(mocker):
    mocker.patch.object(
        AferoBridgeV1,
        "initialize",
        side_effect=RuntimeError("boom"),
    )
    close_bridge = mocker.spy(AferoBridgeV1, "close")
    with pytest.raises(RuntimeError, match="boom"):
        await AferoBridgeV1.open("username", "mock-refresh-token")
    close_bridge.assert_awaited_once()


def test_bridge_requires_session():
    with pytest.raises(ValueError, match="session is required"):
        AferoBridgeV1("username", "mock-refresh-token", None)


@pytest.mark.parametrize(
    ("hide_username", "bridge_logger", "auth_logger"),
    [
        (
            False,
            "aioafero.v1-hubspace[user@example.com]",
            "aioafero.v1[user@example.com]",
        ),
        (True, "aioafero.v1-hubspace", "aioafero.v1"),
    ],
)
def test_bridge_hide_username(hide_username, bridge_logger, auth_logger):
    bridge = AferoBridgeV1(
        "user@example.com",
        "mock-refresh-token",
        Mock(),
        hide_username=hide_username,
    )
    assert bridge.logger.name == bridge_logger
    assert bridge._auth.logger.name == auth_logger


def test_devices(mocked_bridge):
    assert isinstance(mocked_bridge.devices, DeviceController)


def test_events(mocked_bridge):
    assert isinstance(mocked_bridge.events, EventStream)


def test_fans(mocked_bridge):
    assert isinstance(mocked_bridge.fans, FanController)


def test_lights(mocked_bridge):
    assert isinstance(mocked_bridge.lights, LightController)


def test_locks(mocked_bridge):
    assert isinstance(mocked_bridge.locks, LockController)


def test_switches(mocked_bridge):
    assert isinstance(mocked_bridge.switches, SwitchController)


def test_blinds(mocked_bridge):
    assert isinstance(mocked_bridge.blinds, BlindsController)


def test_blinds_gateways(mocked_bridge):
    assert isinstance(mocked_bridge.blinds_gateways, BlindsGatewayController)


def test_valves(mocked_bridge):
    assert isinstance(mocked_bridge.valves, ValveController)


def test_controllers(mocked_bridge):
    mocked_bridge.blinds._initialized = False
    mocked_bridge.blinds_gateways._initialized = False
    mocked_bridge.dehumidifiers._initialized = False
    mocked_bridge.devices._initialized = False
    mocked_bridge.exhaust_fans._initialized = False
    mocked_bridge.fans._initialized = False
    mocked_bridge.humidifiers._initialized = False
    mocked_bridge.lights._initialized = False
    mocked_bridge.locks._initialized = True
    mocked_bridge.portable_acs._initialized = False
    mocked_bridge.security_systems._initialized = False
    mocked_bridge.security_systems_keypads._initialized = False
    mocked_bridge.security_systems_sensors._initialized = False
    mocked_bridge.switches._initialized = False
    mocked_bridge.thermostats._initialized = False
    mocked_bridge.valves._initialized = True
    assert mocked_bridge.controllers == [mocked_bridge.locks, mocked_bridge.valves]
    mocked_bridge.switches._initialized = True
    assert mocked_bridge.controllers == [
        mocked_bridge.locks,
        mocked_bridge.switches,
        mocked_bridge.valves,
    ]


def test_tracked_devices(mocked_bridge):
    assert mocked_bridge.tracked_devices == set()
    mocked_bridge.add_device(zandra_light.id, mocked_bridge.lights)
    assert mocked_bridge.tracked_devices == {zandra_light.id}


def test_add_device(mocked_bridge):
    assert mocked_bridge.tracked_devices == set()
    mocked_bridge.add_device(zandra_light.id, mocked_bridge.lights)
    assert mocked_bridge.tracked_devices == {zandra_light.id}
    assert mocked_bridge._known_devs == {zandra_light.id: mocked_bridge.lights}


def test_remove_device(mocked_bridge):
    assert mocked_bridge.tracked_devices == set()
    mocked_bridge.add_device(zandra_light.id, mocked_bridge.lights)
    assert mocked_bridge.tracked_devices == {zandra_light.id}
    assert mocked_bridge._known_devs == {zandra_light.id: mocked_bridge.lights}
    mocked_bridge.remove_device(zandra_light.id)
    assert mocked_bridge.tracked_devices == set()
    assert mocked_bridge._known_devs == {}


def test_set_polling_interval(mocked_bridge):
    assert mocked_bridge.events._polling_interval == 30
    mocked_bridge.set_polling_interval(10)
    assert mocked_bridge.events._polling_interval == 10


@pytest.mark.asyncio
async def test_initialize(bridge_with_acct, mocker):
    resp = mocker.Mock()
    resp.raise_for_status = mocker.Mock()
    resp.json = mocker.AsyncMock(return_value=[])
    mocker.patch.object(bridge_with_acct, "request", return_value=resp)
    mocker.patch.object(
        bridge_with_acct, "get_account_id", return_value="mocked-account-id"
    )
    mocker.patch.object(bridge_with_acct.events, "wait_for_first_poll")
    mocker.patch.object(bridge_with_acct.devices, "_initialized", True)
    await bridge_with_acct.initialize()
    await bridge_with_acct.async_block_until_done()


@pytest.mark.asyncio
async def test_initialize_finds_the_devices(bridge_with_acct, mock_aioresponse, caplog):
    """A login is enough to find the devices, as only the web is mocked here."""
    api = "https://api2.afero.net/v1"
    mock_aioresponse.get(
        f"{api}/users/me",
        payload={"accountAccess": [{"account": {"accountId": "test_account_id"}}]},
    )
    account = f"{api}/accounts/test_account_id"
    mock_aioresponse.get(
        re.compile(rf"{account}/metadevices\?.*"),
        payload=utils.create_hs_raw_from_dump("light-a21.json"),
    )
    mock_aioresponse.get(re.compile(rf"{account}/devices/.*/versions"), payload={})
    async with asyncio.timeout(5):
        await bridge_with_acct.initialize()
        await bridge_with_acct.async_block_until_done()
    (light,) = bridge_with_acct.lights
    assert light.device_information.name == "friendly-device-53"
    assert [rec for rec in caplog.records if rec.levelno >= logging.WARNING] == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("expected_val", "error", "temperature_unit"),
    [
        # good data
        ([], False, TemperatureUnit.FAHRENHEIT),
        ([], False, TemperatureUnit.CELSIUS),
        # bad data
        ("i dont know", True, TemperatureUnit.CELSIUS),
    ],
)
async def test_fetch_discovery_data(
    expected_val, error, temperature_unit, mocked_bridge_req, mocker
):
    expected = mocker.Mock()
    mocked_bridge_req.temperature_unit = temperature_unit
    mocker.patch.object(
        expected, "json", side_effect=mocker.AsyncMock(return_value=expected_val)
    )
    mocker.patch.object(mocked_bridge_req, "request", return_value=expected)
    if not error:
        assert await mocked_bridge_req.fetch_discovery_data() == expected_val
        call = mocked_bridge_req.request.call_args
        params = call[1]["params"]
        if temperature_unit == TemperatureUnit.FAHRENHEIT:
            assert "units" in params
            assert params["units"] == TemperatureUnit.FAHRENHEIT.value
        else:
            assert "units" not in params
    else:
        with pytest.raises(TypeError):
            await mocked_bridge_req.fetch_discovery_data()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("expected_val", "temperature_unit"),
    [
        ({"id": "meta-1"}, TemperatureUnit.FAHRENHEIT),
        ({"id": "meta-1"}, TemperatureUnit.CELSIUS),
        (["not-a-dict"], TemperatureUnit.CELSIUS),
    ],
)
async def test_fetch_metadevice(
    expected_val, temperature_unit, mocked_bridge_req, mocker
):
    expected = mocker.Mock()
    mocked_bridge_req.temperature_unit = temperature_unit
    mocker.patch.object(
        expected, "json", side_effect=mocker.AsyncMock(return_value=expected_val)
    )
    mocker.patch.object(mocked_bridge_req, "request", return_value=expected)
    result = await mocked_bridge_req.fetch_metadevice("meta-1")
    call = mocked_bridge_req.request.call_args
    assert call[0][0] == "get"
    assert call[0][1].endswith("/metadevices/meta-1")
    params = call[1]["params"]
    assert params["expansions"] == "state,capabilities,semantics"
    if temperature_unit == TemperatureUnit.FAHRENHEIT:
        assert params["units"] == TemperatureUnit.FAHRENHEIT.value
    else:
        assert "units" not in params
    if isinstance(expected_val, dict):
        assert result == expected_val
    else:
        assert result is None


def fake_version_data(*args, **kwargs):
    yield {"version": "1.0.0"}
    yield {"version": "2.0.0"}


@pytest.mark.asyncio
async def test_fetch_discovery_data_with_version(mocked_bridge_req, mocker):
    get_device_versions = mocker.patch.object(
        mocked_bridge_req, "get_device_version", side_effect=fake_version_data()
    )
    mocked_response = [
        {"typeId": "metadevice.room"},
        {
            "typeId": "metadevice.device",
            "deviceId": "test_device_id",
        },
        {
            "typeId": "metadevice.device",
            "deviceId": "test_device_id2",
        },
        {
            "typeId": "metadevice.device",
            "deviceId": "test_device_id",
        },
    ]
    expected = mocker.Mock()
    mocker.patch.object(
        expected, "json", side_effect=mocker.AsyncMock(return_value=mocked_response)
    )
    mocker.patch.object(mocked_bridge_req, "request", return_value=expected)
    resp = await mocked_bridge_req.fetch_discovery_data(version_poll=True)
    assert get_device_versions.call_count == 2
    assert get_device_versions.call_args_list[0][0][0] == "test_device_id"
    assert get_device_versions.call_args_list[1][0][0] == "test_device_id2"
    assert resp == [
        {"typeId": "metadevice.room"},
        {
            "typeId": "metadevice.device",
            "deviceId": "test_device_id",
            "version_data": {"version": "1.0.0"},
        },
        {
            "typeId": "metadevice.device",
            "deviceId": "test_device_id2",
            "version_data": {"version": "2.0.0"},
        },
        {
            "typeId": "metadevice.device",
            "deviceId": "test_device_id",
            "version_data": {"version": "1.0.0"},
        },
    ]


@pytest.mark.asyncio
async def test_fetch_discovery_data_skips_missing_device_id(mocked_bridge_req, mocker):
    get_device_version = mocker.patch.object(
        mocked_bridge_req,
        "get_device_version",
        return_value={"version": "1.0.0"},
    )
    mocked_response = [
        {"typeId": "metadevice.device"},
        {"typeId": "metadevice.device", "deviceId": "valid_id"},
    ]
    expected = mocker.Mock()
    mocker.patch.object(
        expected, "json", side_effect=mocker.AsyncMock(return_value=mocked_response)
    )
    mocker.patch.object(mocked_bridge_req, "request", return_value=expected)
    resp = await mocked_bridge_req.fetch_discovery_data(version_poll=True)
    get_device_version.assert_called_once_with("valid_id")
    assert resp[1]["version_data"] == {"version": "1.0.0"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "version_error",
    [
        TimeoutError(),
        ClientResponseError(Mock(), (), status=404),
        utils.client_response_error(500),
        ClientConnectionError(),
        web_exceptions.HTTPForbidden(),
        ExceededMaximumRetries("too many"),
    ],
)
async def test_fetch_discovery_data_version_failure_is_not_fatal(
    version_error, mocked_bridge_req, mocker, caplog
):
    get_device_version = mocker.patch.object(
        mocked_bridge_req,
        "get_device_version",
        side_effect=[version_error, {"version": "2.0.0"}],
    )
    mocked_response = [
        {"typeId": "metadevice.device", "deviceId": "bad_id"},
        {"typeId": "metadevice.device", "deviceId": "good_id"},
        {"typeId": "metadevice.device", "deviceId": "bad_id"},
    ]
    expected = mocker.Mock()
    mocker.patch.object(
        expected, "json", side_effect=mocker.AsyncMock(return_value=mocked_response)
    )
    mocker.patch.object(mocked_bridge_req, "request", return_value=expected)
    resp = await mocked_bridge_req.fetch_discovery_data(version_poll=True)
    assert get_device_version.call_count == 2
    assert resp[0]["version_data"] is None
    assert resp[1]["version_data"] == {"version": "2.0.0"}
    assert resp[2]["version_data"] is None
    assert "Unable to fetch version data for device bad_id" in caplog.text
    assert utils.SECRET_TOKEN not in caplog.text


@pytest.mark.asyncio
async def test_get_device_versions(mocked_bridge, mocker):
    resp = mocker.Mock()
    resp.raise_for_status = mocker.Mock()
    resp.json = mocker.AsyncMock(return_value={})
    req = mocker.patch.object(mocked_bridge, "request", return_value=resp)
    await mocked_bridge.get_device_version("test_device_id")
    req.assert_called_once_with(
        "GET",
        "https://api2.afero.net/v1/accounts/mocked-account-id/devices/test_device_id/versions",
    )


@pytest.mark.asyncio
async def test_send_service_request_dev_not_found(mocked_bridge):
    with pytest.raises(DeviceNotFound):
        await mocked_bridge.send_service_request("no", [{}])


@pytest.mark.asyncio
async def test_send_service_request(mocked_bridge, mocker):
    controller = mocked_bridge.lights
    await mocked_bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(zandra_light)]
    )
    await mocked_bridge.async_block_until_done()
    mocked_bridge.add_device(zandra_light.id, controller)
    assert controller[zandra_light.id].on.on is True
    states = [
        {"functionClass": "power", "functionInstance": "light-power", "value": "off"}
    ]
    resp = mocker.AsyncMock()
    resp.json = mocker.AsyncMock(
        return_value={"metadeviceId": zandra_light.id, "values": states}
    )
    mocker.patch.object(controller, "update_afero_api", return_value=resp)
    await mocked_bridge.send_service_request(
        zandra_light.id,
        states,
    )
    await mocked_bridge.async_block_until_done()
    assert controller[zandra_light.id].on.on is False


@pytest.mark.asyncio
async def test_create_request_err(mocked_bridge, mocker):
    mocker.patch.object(mocked_bridge._auth, "token", side_effect=InvalidAuth)
    emit = mocker.patch.object(mocked_bridge.events, "emit")
    with pytest.raises(InvalidAuth):
        async with mocked_bridge.create_request("get", "https://not-called.io", True):
            pass

    emit.assert_called_once_with(EventType.INVALID_AUTH)


@pytest.mark.parametrize(
    "hide_secrets",
    [True, False],
)
def test_AferoBridgeV1_hide_secrets(hide_secrets, caplog):
    caplog.set_level(logging.DEBUG)
    bridge = AferoBridgeV1(
        "username", "mock-refresh-token", Mock(), hide_secrets=hide_secrets
    )
    secret = "this-is-super-secret-beans"
    add_secret(secret)
    with bridge.secret_logger():
        bridge.logger.debug(secret)
    if hide_secrets:
        assert "th***ns" in caplog.text
    else:
        assert secret in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("account_id", "response", "expected", "err"),
    [
        # Uninitialized, happy patch
        (
            None,
            {
                "status": 200,
                "payload": {
                    "accountAccess": [{"account": {"accountId": "test_account_id"}}]
                },
            },
            "test_account_id",
            None,
        ),
        # Uninitialized, bad status
        (
            None,
            {
                "status": 400,
                "payload": {
                    "accountAccess": [{"account": {"accountId": "test_account_id"}}]
                },
            },
            None,
            ClientResponseError,
        ),
        # Uninitialized, bad response
        (
            None,
            {"status": 200, "payload": {}},
            None,
            AferoError,
        ),
        # Uninitialized, non-object JSON response
        (
            None,
            {"status": 200, "payload": []},
            None,
            AferoError,
        ),
        # Uninitialized, accountAccess present but accountId missing
        (
            None,
            {
                "status": 200,
                "payload": {"accountAccess": [{"account": {}}]},
            },
            None,
            AferoError,
        ),
        # Uninitialized, accountAccess present but account missing
        (
            None,
            {
                "status": 200,
                "payload": {"accountAccess": [{}]},
            },
            None,
            AferoError,
        ),
        # Initialized, dont do anything
        (
            "mocked-account-id",
            None,
            "mocked-account-id",
            None,
        ),
    ],
)
async def test_get_account_id(
    account_id, response, expected, err, mock_aioresponse, bridge_with_acct, mocker
):
    bridge = bridge_with_acct
    mocker.patch.object(bridge, "_account_id", account_id)
    if account_id is None:
        url = bridge.generate_api_url(v1_const.AFERO_GENERICS["ACCOUNT_ID_ENDPOINT"])
        mock_aioresponse.get(
            url, payload=response["payload"], status=response["status"]
        )
        if not err:
            assert await bridge.get_account_id() == expected
        else:
            with pytest.raises(err):
                await bridge.get_account_id()
    else:
        logger = mocker.patch.object(bridge_with_acct, "logger")
        await bridge.get_account_id()
        logger.assert_not_called()


class DummyResponse:
    def __init__(self, **kwargs):
        for k, v in kwargs.items():
            setattr(self, k, v)

    async def read(self):
        return "cool-beans"


def test_set_token_data(mocked_bridge):
    data = TokenData(
        "token",
        "access_token",
        "refresh_token",
        12345,
    )
    mocked_bridge.set_token_data(data)
    assert mocked_bridge.refresh_token == "refresh_token"
    assert mocked_bridge.token_data == data


@pytest.mark.asyncio
async def test_cleanup_process(mocked_bridge_req):
    mocked_bridge_req.add_job(asyncio.create_task(asyncio.sleep(1)))
    assert len(mocked_bridge_req._adhoc_tasks) == 1
    await mocked_bridge_req.initialize_cleanup()
    await mocked_bridge_req.async_block_until_done()
    assert len(mocked_bridge_req._adhoc_tasks) == 0
    await mocked_bridge_req.close()


@pytest.mark.asyncio
async def test_double_initialize(bridge):
    assert len(bridge._scheduled_tasks) == 1
    await bridge.initialize()
    assert len(bridge._scheduled_tasks) == 1


class AsyncContextManagerMock:
    def __init__(self):
        self.total = 0

    async def __aenter__(self):
        status_code = 429 if self.total < 2 else 200
        self.total += 1
        return DummyResponse(status=status_code)

    async def __aexit__(self, exc_type, exc, tb):
        pass


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("max_retries", "times_to_sleep", "response_gen", "exp_error"),
    [
        # Out of retries
        (0, 0, None, ExceededMaximumRetries),
        # Double retry
        (None, 2, True, None),
    ],
)
async def test_request(max_retries, times_to_sleep, response_gen, exp_error, mocker):
    bridge = AferoBridgeV1("username", "mock-refresh-token", Mock())
    mock_sleep = mocker.patch("asyncio.sleep", new=mocker.AsyncMock())
    try:
        if response_gen:
            async_mock_response = AsyncContextManagerMock()
            mocker.patch.object(
                bridge, "create_request", return_value=async_mock_response
            )
        if max_retries is not None:
            mocker.patch.object(v1_const, "MAX_RETRIES", max_retries)
        if exp_error:
            with pytest.raises(exp_error):
                await bridge.request("fff", "fff")
        else:
            await bridge.request("fff", "fff")
        if times_to_sleep:
            assert mock_sleep.call_count == times_to_sleep
    finally:
        await bridge.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({}, "Bearer mock-token"),
        ({"include_token": False}, None),
    ],
)
async def test_request_sends_token(
    mocked_bridge_req, mock_aioresponse, kwargs, expected
):
    """Every request is signed in, unless the caller says otherwise."""
    url = "https://example.com/v1/anything"
    mock_aioresponse.get(url, status=200)
    await mocked_bridge_req.request("GET", url, **kwargs)
    ((call,),) = mock_aioresponse.requests.values()
    assert call.kwargs["headers"].get("Authorization") == expected


@pytest.mark.asyncio
async def test_request_raises_on_403(mocker):
    bridge = AferoBridgeV1("username", "mock-refresh-token", Mock())
    mock_resp = mocker.MagicMock()
    mock_resp.status = 403
    mock_resp.read = mocker.AsyncMock()

    @asynccontextmanager
    async def fake_create_request(*args, **kwargs):
        yield mock_resp

    mocker.patch.object(bridge, "create_request", fake_create_request)
    with pytest.raises(web_exceptions.HTTPForbidden):
        await bridge.request("GET", "https://example.com")


def test_get_afero_device(mocked_bridge):
    with pytest.raises(DeviceNotFound):
        mocked_bridge.get_afero_device("nope")


@pytest.mark.parametrize(
    ("temperature_unit", "expect_units_param"),
    [
        (TemperatureUnit.CELSIUS, False),
        (TemperatureUnit.FAHRENHEIT, True),
    ],
)
def test_fetch_device_states(
    mocked_bridge, mocker, temperature_unit, expect_units_param
):
    mocked_bridge.temperature_unit = temperature_unit
    states = [
        AferoState(functionClass="power", functionInstance="light-power", value="on"),
        AferoState(
            functionClass="brightness", functionInstance="light-brightness", value="100"
        ),
    ]
    dummy_dev = AferoDevice(
        id="beans",
        device_id="parent-bean",
        device_class="bean-class",
        default_name="beans",
        default_image="beans",
        friendly_name="Beans",
        model="bean-model",
        manufacturerName="bean-co",
        states=states,
        functions=[],
    )
    resp_states = [asdict(x) for x in states]
    resp_states.append({"functionClass": "unknown", "functionInstance": "unknown"})
    json_resp = mocker.AsyncMock()
    json_resp.return_value = {"metadeviceId": dummy_dev.id, "values": resp_states}
    resp = mocker.Mock()
    resp.json = json_resp
    resp.status = 200
    resp.raise_for_status = mocker.Mock()
    request = mocker.patch.object(mocked_bridge, "request", return_value=resp)
    states = asyncio.run(mocked_bridge.fetch_device_states(dummy_dev.id))
    assert states == dummy_dev.states
    params = request.call_args.kwargs.get("params", {})
    if expect_units_param:
        assert params.get("units") == TemperatureUnit.FAHRENHEIT.value
    else:
        assert "units" not in params


def test_fetch_device_states_missing_metadevice_id(mocked_bridge, mocker):
    json_resp = mocker.AsyncMock(return_value={"values": []})
    resp = mocker.AsyncMock()
    resp.json = json_resp
    resp.status = 200
    resp.raise_for_status = mocker.Mock()
    mocker.patch.object(mocked_bridge, "request", return_value=resp)
    with pytest.raises(AferoError, match="No metadeviceId"):
        asyncio.run(mocked_bridge.fetch_device_states("device-id"))


def test_account_id_before_initialize(bridge_with_acct):
    with pytest.raises(AferoError, match="Account ID not available"):
        _ = bridge_with_acct.account_id


def test_get_device_controller(mocked_bridge):
    mocked_bridge.add_device(zandra_light.id, mocked_bridge.lights)
    assert mocked_bridge.get_device_controller(zandra_light.id) == mocked_bridge.lights
    with pytest.raises(DeviceNotFound):
        mocked_bridge.get_device_controller("nope")


@pytest.mark.asyncio
async def test_AferoAuth_login_otp(mock_aioresponse, aio_sess, mocker):
    hs_auth = auth.AferoAuth.for_login(aio_sess, "username", "password")
    challenge = await hs_auth.generate_challenge_data()
    auth_sess_data = auth.AuthSessionData(
        "url_sess_code", "url_exec_code", "url_tab_id"
    )
    url_params = auth.extract_login_codes(auth_sess_data, hs_auth._afero_client)
    hs_auth._otp_data = {
        "params": url_params,
        "headers": {},
        "challenge": challenge,
    }
    url = hs_auth.generate_auth_url(v1_const.AFERO_GENERICS["AUTH_CODE_ENDPOINT"])
    url = await build_url(url, url_params)
    otp_post_response = {
        "status": 302,
        "headers": {
            "location": (
                "hubspace-app://loginredirect"
                "?session_state=sess-state"
                "&iss=https%3A%2F%2Faccounts.hubspaceconnect.com"
                "%2Fauth%2Frealms%2Fthd&code=code"
            )
        },
    }
    mock_aioresponse.post(url, **otp_post_response)
    url = hs_auth.generate_auth_url(v1_const.AFERO_GENERICS["AUTH_TOKEN_ENDPOINT"])
    resp_data = {
        "refresh_token": "refresh_token",
        "access_token": "access_token",
        "id_token": "id_token",
    }
    mock_aioresponse.post(url, status=200, body=json.dumps(resp_data))
    assert await hs_auth.perform_otp_login("123456") == auth.TokenData(
        token="id_token",
        access_token="access_token",
        refresh_token="refresh_token",
        expiration=mocker.ANY,
    )


def test_unsubscribe():
    bridge = AferoBridgeV1("username", "mock-refresh-token", Mock())

    def whatever(*args, **kwargs):
        pass

    # Ensure at least two controllers are initialized to validate unsubscribe functionality
    bridge.devices._initialized = True
    bridge.fans._initialized = True
    unsub = bridge.subscribe(whatever)
    assert bridge.devices._subscribers == {"*": [(whatever, None)]}
    assert bridge.fans._subscribers == {"*": [(whatever, None)]}
    assert callable(unsub)
    unsub()
    assert bridge.devices._subscribers == {"*": []}
    assert bridge.fans._subscribers == {"*": []}


@pytest.mark.parametrize(
    ("start_unit", "new_unit", "called"),
    [
        # No change
        (TemperatureUnit.CELSIUS, TemperatureUnit.CELSIUS, False),
        # Change detected
        (TemperatureUnit.CELSIUS, TemperatureUnit.FAHRENHEIT, True),
    ],
)
async def test_adjust_temperature_unit(
    start_unit, new_unit, called, mocked_bridge, mocker
):
    mocker.patch.object(mocked_bridge, "temperature_unit", start_unit)
    mocker.patch.object(mocked_bridge, "add_job", side_effect=mocked_bridge.add_job)
    await mocked_bridge.adjust_temperature_unit(new_unit)
    assert mocked_bridge.temperature_unit == new_unit
    assert mocked_bridge.add_job.called == called


@pytest.mark.asyncio
async def test_fetch_all_device_states(mocked_bridge, mocker, caplog):
    dev1 = mocker.Mock(spec=AferoDevice)
    dev1.id = "dev1"
    dev1.split = None
    dev2 = mocker.Mock(spec=AferoDevice)
    dev2.id = "dev2"
    dev2.split = None
    mocked_bridge._known_devs = {
        "dev1": mocker.Mock(),
        "dev2": mocker.Mock(),
        "dev3": mocker.Mock(),
        "dev4": mocker.Mock(),
    }
    mocked_bridge._known_afero_devices = {"dev1": dev1, "dev2": dev2}

    states1 = [AferoState(functionClass="power", value="on")]
    states2 = [AferoState(functionClass="brightness", value=50)]
    states4 = [AferoState(functionClass="color", value="blue")]

    async def side_effect(device_id):
        if device_id == "dev1":
            return "dev1", states1
        if device_id == "dev2":
            return "dev2", states2
        if device_id == "dev3":
            raise RuntimeError("Boom")
        if device_id == "dev4":
            return "dev4", states4
        return None

    mocker.patch.object(mocked_bridge, "_fetch_device_states", side_effect=side_effect)
    updated_devices = await mocked_bridge.fetch_all_device_states()
    assert len(updated_devices) == 2
    assert dev1.states == states1
    assert dev2.states == states2
    assert "Unable to fetch states: Boom" in caplog.text
    assert "Device dev4 not found in cache" in caplog.text


@pytest.mark.asyncio
async def test_fetch_all_device_states_session_closed_is_quiet(
    mocked_bridge, mocker, caplog
):
    """HA closing the shared session mid-poll must not WARN."""
    _seed_known_parent(mocked_bridge, mocker)
    mocker.patch.object(
        mocked_bridge,
        "_fetch_device_states",
        AsyncMock(side_effect=RuntimeError("Session is closed")),
    )
    with caplog.at_level(logging.DEBUG):
        assert await mocked_bridge.fetch_all_device_states() == []
    assert "Unable to fetch states: Session is closed" not in caplog.text
    assert "Unable to fetch states during shutdown" in caplog.text


@pytest.mark.asyncio
async def test_fetch_all_device_states_quiet_when_session_closed(
    mocked_bridge, mocker, caplog
):
    """Any fetch failure after the shared session closed is debug-only."""
    _seed_known_parent(mocked_bridge, mocker)
    mocked_bridge._web_session = mocker.Mock(closed=True)
    mocker.patch.object(
        mocked_bridge,
        "_fetch_device_states",
        AsyncMock(side_effect=RuntimeError("connection lost")),
    )
    with caplog.at_level(logging.DEBUG):
        assert await mocked_bridge.fetch_all_device_states() == []
    assert "Unable to fetch states: connection lost" not in caplog.text
    assert "Unable to fetch states during shutdown" in caplog.text


@pytest.mark.asyncio
async def test_fetch_all_device_states_quiet_when_bridge_closed(
    mocked_bridge, mocker, caplog
):
    """Failures after bridge.close() are debug-only, not warnings."""
    _seed_known_parent(mocked_bridge, mocker)
    mocked_bridge._closed = True
    mocker.patch.object(
        mocked_bridge,
        "_fetch_device_states",
        AsyncMock(side_effect=RuntimeError("still racing")),
    )
    with caplog.at_level(logging.DEBUG):
        assert await mocked_bridge.fetch_all_device_states() == []
    assert "Unable to fetch states: still racing" not in caplog.text
    assert "Unable to fetch states during shutdown" in caplog.text


@pytest.mark.asyncio
async def test_fetch_all_device_states_dedupes_split_ids(mocked_bridge, mocker):
    parent_id = "parent-device-id"
    parent_dev = mocker.Mock(spec=AferoDevice)
    parent_dev.id = parent_id
    parent_dev.split = None
    trim_dev = mocker.Mock(spec=AferoDevice)
    trim_dev.id = f"{parent_id}-light-trim"
    trim_dev.split = SplitDeviceId(parent_id, "light", "trim")
    main_dev = mocker.Mock(spec=AferoDevice)
    main_dev.id = f"{parent_id}-light-main"
    main_dev.split = SplitDeviceId(parent_id, "light", "main")
    mocked_bridge._known_devs = {
        f"{parent_id}-light-main": mocker.Mock(),
        f"{parent_id}-light-trim": mocker.Mock(),
    }
    mocked_bridge._known_afero_devices = {
        parent_id: parent_dev,
        f"{parent_id}-light-main": main_dev,
        f"{parent_id}-light-trim": trim_dev,
    }
    states = [AferoState(functionClass="power", value="on", functionInstance="trim")]
    fetch = mocker.patch.object(
        mocked_bridge,
        "_fetch_device_states",
        AsyncMock(return_value=(parent_id, states)),
    )
    updated_devices = await mocked_bridge.fetch_all_device_states()
    fetch.assert_called_once_with(parent_id)
    assert len(updated_devices) == 1
    assert parent_dev.states == states


@pytest.mark.asyncio
async def test_fetch_all_device_states_light_sensor_toggle_uses_parent(
    mocked_bridge, mocker
):
    """Toggle instances named light-* must poll the parent, not {id}-light."""
    devices = utils.create_devices_from_data("light-globe-flood-pir.json")
    await mocked_bridge.generate_devices_from_data(devices)
    parent_id = devices[0].id
    fetch = mocker.patch.object(
        mocked_bridge,
        "_fetch_device_states",
        AsyncMock(return_value=(parent_id, devices[0].states)),
    )
    await mocked_bridge.fetch_all_device_states()
    called_ids = [call.args[0] for call in fetch.call_args_list]
    assert called_ids == [parent_id]


def _seed_known_parent(mocked_bridge, mocker, device_id="dev1"):
    """Wire a single parent into known-device maps for Forbidden state-fetch tests."""
    item = mocker.Mock()
    item.available = True
    controller = mocker.Mock()
    controller.get_device.return_value = item
    controller.emit_to_subscribers = AsyncMock()
    parent = mocker.Mock(spec=AferoDevice)
    parent.id = device_id
    parent.split = None
    mocked_bridge._known_devs = {device_id: controller}
    mocked_bridge._known_afero_devices = {device_id: parent}
    return item, controller, parent


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("forbidden_calls", "resume"),
    [
        # Hit the pause limit, then resume via clear_state_fetch_failures().
        (v1_const.STATE_FETCH_FORBIDDEN_LIMIT, "clear"),
        # One Forbidden then a successful fetch clears tracking.
        (1, "success"),
    ],
)
async def test_fetch_all_device_states_forbidden_tracking(
    mocked_bridge, mocker, forbidden_calls, resume
):
    """Forbidden state polls mark unavailable; pause or success clears tracking."""
    item, controller, parent = _seed_known_parent(mocked_bridge, mocker)
    states = [AferoState(functionClass="power", value="on")]
    side_effects = [web_exceptions.HTTPForbidden()] * forbidden_calls
    if resume == "success":
        side_effects.append(("dev1", states))
    fetch = mocker.patch.object(
        mocked_bridge,
        "_fetch_device_states",
        AsyncMock(side_effect=side_effects),
    )

    for _ in range(forbidden_calls):
        assert await mocked_bridge.fetch_all_device_states() == []

    assert item.available is False
    assert controller.emit_to_subscribers.await_count == 1
    assert mocked_bridge._state_fetch_forbidden["dev1"] == forbidden_calls

    if resume == "clear":
        assert "dev1" in mocked_bridge._state_fetch_paused
        fetch.reset_mock()
        assert await mocked_bridge.fetch_all_device_states() == []
        fetch.assert_not_called()
        mocked_bridge.clear_state_fetch_failures()
        fetch.side_effect = None
        fetch.return_value = ("dev1", states)
        updated = await mocked_bridge.fetch_all_device_states()
        fetch.assert_called_once_with("dev1")
        assert updated == [parent]
        assert parent.states == states
    else:
        await mocked_bridge.fetch_all_device_states()
        assert fetch.await_count == forbidden_calls + 1

    assert "dev1" not in mocked_bridge._state_fetch_forbidden
    assert "dev1" not in mocked_bridge._state_fetch_paused


@pytest.mark.asyncio
async def test_fetch_all_device_states_reraises_cancelled(mocked_bridge, mocker):
    """Cancelled state-fetch tasks are re-raised, not treated as successes."""
    _seed_known_parent(mocked_bridge, mocker)
    mocker.patch.object(
        mocked_bridge,
        "_fetch_device_states",
        AsyncMock(side_effect=asyncio.CancelledError()),
    )
    with pytest.raises(asyncio.CancelledError):
        await mocked_bridge.fetch_all_device_states()


@pytest.mark.parametrize(
    ("device_id", "seed_in_cache"),
    [
        ("parent", True),
        ("gone", False),
    ],
)
def test_remove_device_clears_state_fetch_tracking(
    mocked_bridge, mocker, device_id, seed_in_cache
):
    """remove_device clears Forbidden tracking for cached and uncached ids."""
    if seed_in_cache:
        controller = mocker.Mock()
        parent = mocker.Mock(spec=AferoDevice)
        parent.id = device_id
        parent.split = None
        mocked_bridge._known_devs = {device_id: controller}
        mocked_bridge._known_afero_devices = {device_id: parent}
    mocked_bridge._state_fetch_forbidden[device_id] = 3
    mocked_bridge._state_fetch_paused.add(device_id)
    mocked_bridge.remove_device(device_id)
    assert device_id not in mocked_bridge._state_fetch_forbidden
    assert device_id not in mocked_bridge._state_fetch_paused


@pytest.mark.asyncio
async def test_forbidden_state_fetch_marks_split_lights_unavailable(
    mocked_bridge, mocker
):
    """A Forbidden parent state poll marks every split light unavailable."""
    trim_parent = utils.create_devices_from_data("light-with-trim.json")[0]
    for state in trim_parent.states:
        if state.functionClass == "available":
            state.value = True
    main_id = f"{trim_parent.id}-light-main"
    trim_id = f"{trim_parent.id}-light-trim"

    await mocked_bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(trim_parent)]
    )
    await mocked_bridge.async_block_until_done()

    main = mocked_bridge.lights[main_id]
    trim = mocked_bridge.lights[trim_id]
    parent_dev = mocked_bridge.devices[trim_parent.id]
    assert parent_dev.available is True
    assert main.available is True
    assert trim.available is True

    mocker.patch.object(
        mocked_bridge,
        "_fetch_device_states",
        AsyncMock(side_effect=web_exceptions.HTTPForbidden()),
    )
    await mocked_bridge.fetch_all_device_states()

    assert parent_dev.available is False
    assert main.available is False
    assert trim.available is False


@pytest.mark.asyncio
async def test_mark_metadevice_unavailable_skips_unrelated_and_missing(
    mocked_bridge, mocker
):
    """Unavailable marking skips other parents and missing controller items."""
    other = mocker.Mock(spec=AferoDevice)
    other.id = "other"
    other.split = None
    target = mocker.Mock(spec=AferoDevice)
    target.id = "target"
    target.split = None
    other_controller = mocker.Mock()
    target_controller = mocker.Mock()
    target_controller.get_device.side_effect = DeviceNotFound("missing")
    target_controller.emit_to_subscribers = AsyncMock()
    no_avail = mocker.Mock(spec=[])  # no available attribute
    bare_controller = mocker.Mock()
    bare_controller.get_device.return_value = no_avail
    bare_controller.emit_to_subscribers = AsyncMock()
    bare = mocker.Mock(spec=AferoDevice)
    bare.id = "bare"
    bare.split = None

    mocked_bridge._known_devs = {
        "other": other_controller,
        "target": target_controller,
        "bare": bare_controller,
    }
    mocked_bridge._known_afero_devices = {
        "other": other,
        "target": target,
        "bare": bare,
    }

    await mocked_bridge._mark_metadevice_unavailable("target")
    other_controller.get_device.assert_not_called()
    target_controller.emit_to_subscribers.assert_not_called()

    await mocked_bridge._mark_metadevice_unavailable("bare")
    bare_controller.emit_to_subscribers.assert_not_called()


def test_add_afero_dev_explicit_cache_key(mocked_bridge):
    """add_afero_dev may store under an id other than device.id."""
    device = AferoDevice(
        id="canonical-id",
        device_id="physical",
        model="m",
        device_class="light",
        default_name="n",
        default_image="i",
        friendly_name="f",
    )
    mocked_bridge.add_afero_dev(device, "alias-cache-key")
    assert mocked_bridge.get_afero_device("alias-cache-key") is device
    with pytest.raises(DeviceNotFound):
        mocked_bridge.get_afero_device("canonical-id")


@pytest.mark.parametrize(
    ("device_id", "expected"),
    [
        ("plain-id", "plain-id"),
        ("parent-device-id-light-main", "parent-device-id"),
        (
            "c12e2c2c-c009-41bb-963f-d4f3a77d6928-light-light-sensor-enabled",
            "c12e2c2c-c009-41bb-963f-d4f3a77d6928",
        ),
    ],
)
def test_resolve_metadevice_id(mocked_bridge, device_id, expected):
    parent_dev = AferoDevice(
        id="parent-device-id",
        device_id="device",
        model="m",
        device_class="light",
        default_name="n",
        default_image="i",
        friendly_name="f",
    )
    split_dev = AferoDevice(
        id="parent-device-id-light-main",
        device_id="device",
        model="m",
        device_class="light",
        default_name="n",
        default_image="i",
        friendly_name="f",
        split=SplitDeviceId("parent-device-id", "light", "main"),
    )
    sensor_dev = AferoDevice(
        id="c12e2c2c-c009-41bb-963f-d4f3a77d6928-light-light-sensor-enabled",
        device_id="device",
        model="m",
        device_class="switch",
        default_name="n",
        default_image="i",
        friendly_name="f",
        split=SplitDeviceId(
            "c12e2c2c-c009-41bb-963f-d4f3a77d6928", "light", "light-sensor-enabled"
        ),
    )
    mocked_bridge._known_afero_devices = {
        "plain-id": parent_dev,
        "parent-device-id": parent_dev,
        "parent-device-id-light-main": split_dev,
        sensor_dev.id: sensor_dev,
    }
    assert mocked_bridge.resolve_metadevice_id(device_id) == expected
