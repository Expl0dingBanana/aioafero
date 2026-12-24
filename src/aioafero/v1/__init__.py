"""Controls Hubspace devices on v1 API."""

__all__ = [
    "AferoAuth",
    "AferoBridgeV1",
    "AferoController",
    "AferoModelResource",
    "BaseResourcesController",
    "BlindsController",
    "BlindsGatewayController",
    "ConclaveClient",
    "ConclaveStatus",
    "DehumidifierController",
    "DeviceController",
    "FanController",
    "HumidifierController",
    "LightController",
    "LockController",
    "OTPRequired",
    "PortableACController",
    "SecuritySystemController",
    "SecuritySystemKeypadController",
    "SecuritySystemSensorController",
    "SwitchController",
    "ThermostatController",
    "TokenData",
    "ValveController",
    "models",
]

import asyncio
from collections.abc import Callable, Generator
import contextlib
from contextlib import asynccontextmanager
import logging
from typing import Any, Self

import aiohttp
from aiohttp import web_exceptions
from securelogging import LogRedactorMessage, add_secret

from aioafero.device import AferoDevice, AferoResource, AferoState
from aioafero.errors import (
    AferoError,
    DeviceNotFound,
    ExceededMaximumRetries,
    InvalidAuth,
    OTPRequired,
)
from aioafero.types import TemperatureUnit

from . import models, v1_const
from .auth import AferoAuth, TokenData, passthrough
from .conclave import ConclaveClient, ConclaveStatus
from .controllers.base import AferoBinarySensor, AferoSensor, BaseResourcesController
from .controllers.blinds import BlindsController, BlindsGatewayController
from .controllers.dehumidifier import DehumidifierController
from .controllers.device import DeviceController
from .controllers.event import EventCallBackType, EventStream, EventType
from .controllers.exhaust_fan import ExhaustFanController
from .controllers.fan import FanController
from .controllers.humidifier import HumidifierController
from .controllers.light import LightController
from .controllers.lock import LockController
from .controllers.portable_ac import PortableACController
from .controllers.security_system import SecuritySystemController
from .controllers.security_system_keypad import SecuritySystemKeypadController
from .controllers.security_system_sensor import SecuritySystemSensorController
from .controllers.switch import SwitchController
from .controllers.thermostat import ThermostatController
from .controllers.valve import ValveController

AferoModelResource = (
    models.Blinds
    | models.BlindsGateway
    | models.Device
    | models.Dehumidifier
    | models.Fan
    | models.Humidifier
    | models.Light
    | models.Lock
    | models.Switch
    | models.Valve
    | models.Thermostat
    | AferoBinarySensor
    | AferoSensor
    | models.ExhaustFan
    | models.PortableAC
    | models.SecuritySystem
    | models.SecuritySystemSensor
)

AferoController = (
    BlindsController
    | BlindsGatewayController
    | DeviceController
    | DehumidifierController
    | FanController
    | HumidifierController
    | LightController
    | LockController
    | AferoSensor
    | SwitchController
    | ThermostatController
    | ValveController
    | ExhaustFanController
    | PortableACController
    | SecuritySystemController
    | SecuritySystemKeypadController
    | SecuritySystemSensorController
)


class AferoBridgeV1:
    """Controls Afero IoT devices on v1 API.

    This class serves as the main entry point for interacting with the Afero API.
    It handles authentication, device discovery, state management, and event handling.

    :param username: The username for the Afero-backed account (e.g., Hubspace).
    :param refresh_token: The OAuth refresh token for the account.
    :param token: An optional non-expired bearer token to skip the initial refresh.
    :param token_expiration: Unix timestamp when ``token`` expires (omit to refresh
        immediately on first API use).
    :param session: ``aiohttp.ClientSession`` for API and auth traffic (required).
    :param polling_interval: The interval in seconds between polling the Afero API
        for device state updates. Defaults to 30 seconds.
    :param discovery_interval: The interval in seconds between polling the Afero API
        for new devices. Defaults to 3600 seconds (1 hour).
    :param afero_client: The Afero client identifier (``"hubspace"``).
        Defaults to "hubspace".
    :param hide_secrets: If True, sensitive information will be redacted from logs.
        Defaults to True.
    :param hide_username: If True, treat the username (email) as a secret: it is left
        out of logger names and, with ``hide_secrets``, redacted from logs.
        Defaults to False.
    :param poll_version: If True, device version information will be polled periodically.
        Defaults to True.
    :param client_name: A name for the client to be used in the User-Agent header.
        Defaults to "aioafero".
    :param temperature_unit: The desired temperature unit for API responses.
        Defaults to `TemperatureUnit.CELSIUS`.
    :param enable_conclave: If True, also open the Conclave push socket once the
        first REST discovery poll completes. Push events update the same
        cached models REST polling uses. Emits ``CONCLAVE_*`` lifecycle events
        on :attr:`events`. Defaults to False so existing consumers keep their
        REST-only behaviour.

    """

    def __init__(
        self,
        username: str,
        refresh_token: str,
        session: aiohttp.ClientSession,
        *,
        token: str | None = None,
        token_expiration: float | None = None,
        polling_interval: int = 30,
        discovery_interval: int = 3600,
        afero_client: str | None = "hubspace",
        hide_secrets: bool = True,
        hide_username: bool = False,
        poll_version: bool = True,
        client_name: str | None = "aioafero",
        temperature_unit: TemperatureUnit = TemperatureUnit.CELSIUS,
        enable_conclave: bool = False,
    ):
        """Initialize the AferoBridgeV1 instance.

        ``session`` is required. ``_close_session`` defaults to ``False``; only
        :meth:`open` sets it to ``True`` when it creates the session internally.
        """
        if session is None:
            raise ValueError("session is required")
        if hide_secrets:
            self.secret_logger = LogRedactorMessage
        else:
            self.secret_logger = passthrough
        self._close_session = False
        self._web_session = session
        self._account_id: str | None = None
        self._afero_client: str = afero_client
        self.client_name = client_name
        self._auth = AferoAuth(
            session,
            username,
            refresh_token,
            token=token,
            token_expiration=token_expiration,
            afero_client=afero_client,
            hide_secrets=hide_secrets,
            hide_username=hide_username,
            client_name=client_name,
        )
        self.temperature_unit = temperature_unit
        if hide_username:
            self.logger = logging.getLogger(f"{__package__}-{afero_client}")
        else:
            self.logger = logging.getLogger(f"{__package__}-{afero_client}[{username}]")
        self._known_devs: dict[str, BaseResourcesController] = {}
        self._known_afero_devices: dict[str, AferoDevice] = {}
        # Per-parent metadevice consecutive Forbidden counts / paused poll set.
        self._state_fetch_forbidden: dict[str, int] = {}
        self._state_fetch_paused: set[str] = set()
        # Known running tasks
        self._scheduled_tasks: list[asyncio.Task] = []
        self._adhoc_tasks: list[asyncio.Task] = []
        # Data Updater
        self._events: EventStream = EventStream(
            self, polling_interval, poll_version, discovery_interval=discovery_interval
        )
        # Data Controllers
        self._controllers: dict[str, BaseResourcesController] = {}
        self.add_controller("blinds", BlindsController)
        self.add_controller("blinds_gateways", BlindsGatewayController)
        self.add_controller("dehumidifiers", DehumidifierController)
        self.add_controller("devices", DeviceController)
        self.add_controller("exhaust_fans", ExhaustFanController)
        self.add_controller("fans", FanController)
        self.add_controller("humidifiers", HumidifierController)
        self.add_controller("lights", LightController)
        self.add_controller("locks", LockController)
        self.add_controller("portable_acs", PortableACController)
        self.add_controller("security_systems", SecuritySystemController)
        self.add_controller("security_systems_keypads", SecuritySystemKeypadController)
        self.add_controller("security_systems_sensors", SecuritySystemSensorController)
        self.add_controller("switches", SwitchController)
        self.add_controller("thermostats", ThermostatController)
        self.add_controller("valves", ValveController)
        self._enable_conclave = enable_conclave
        self._closed = False
        self._conclave: ConclaveClient | None = None

    @property
    def conclave(self) -> ConclaveClient | None:
        """Return the Conclave push client when enabled, otherwise ``None``.

        When running, :attr:`~aioafero.v1.conclave.client.ConclaveClient.status`
        and ``connected`` reflect the live TLS session.
        """
        return self._conclave

    @property
    def refresh_token(self) -> str | None:
        """Get the current sessions refresh token."""
        return self._auth.refresh_token

    @property
    def token_data(self) -> TokenData | None:
        """Return the live OAuth token bundle from auth, if any."""
        return self._auth.token_data

    @property
    def events(self) -> EventStream:
        """Get the class that handles getting new data and notifying controllers."""
        return self._events

    @property
    def controllers(self) -> list:
        """Get a list of initialized controllers."""
        return [
            controller
            for controller in self._controllers.values()
            if controller.initialized
        ]

    @property
    def tracked_devices(self) -> set:
        """Get all tracked devices."""
        return set(self._known_devs.keys())

    @property
    def known_afero_device_ids(self) -> set[str]:
        """Return ids present in the raw :class:`~aioafero.device.AferoDevice` cache."""
        return set(self._known_afero_devices)

    def add_device(
        self, device_id: str, controller: BaseResourcesController[AferoResource]
    ) -> None:
        """Add a device to the list of known devices and map it to its controller.

        :param device_id: The unique identifier of the device.
        :param controller: The controller instance responsible for the device.
        """
        self._known_devs[device_id] = controller

    def get_device_controller(self, device_id: str) -> BaseResourcesController:
        """Get the controller for a given device."""
        try:
            return self._known_devs[device_id]
        except KeyError as err:
            raise DeviceNotFound(f"Unable to find device {device_id}") from err

    def remove_device(self, device_id: str) -> None:
        """Remove a device from the list of known devices.

        :param device_id: The unique identifier of the device to remove.
        """
        metadevice_id = self.resolve_metadevice_id(device_id)
        with contextlib.suppress(KeyError):
            self._known_devs.pop(device_id)
        with contextlib.suppress(KeyError):
            self._known_afero_devices.pop(device_id)
        if not any(
            self.resolve_metadevice_id(known_id) == metadevice_id
            for known_id in self._known_devs
        ):
            self._clear_state_fetch_tracking(metadevice_id)

    def clear_state_fetch_failures(self) -> None:
        """Clear per-device state-fetch Forbidden tracking (e.g. after discovery)."""
        self._state_fetch_forbidden.clear()
        self._state_fetch_paused.clear()

    def _clear_state_fetch_tracking(self, metadevice_id: str) -> None:
        """Clear Forbidden / pause tracking for one parent metadevice."""
        self._state_fetch_forbidden.pop(metadevice_id, None)
        self._state_fetch_paused.discard(metadevice_id)

    def _state_fetch_is_paused(self, metadevice_id: str) -> bool:
        """Return True if state polls for this parent are paused until discovery."""
        return metadevice_id in self._state_fetch_paused

    async def _mark_metadevice_unavailable(self, metadevice_id: str) -> None:
        """Mark every tracked resource for a parent metadevice unavailable.

        State GETs use the parent metadevice id, but integrations (and HA) bind to
        controller items — including split clones with synthetic ids
        (``{parent}-light-main``, etc.). Each of those models has its own
        ``available`` flag that normally mirrors the parent's shared
        ``functionClass: available`` state after a successful poll.

        When the parent poll is Forbidden there is no state payload to fan out
        through ``split_devices`` / ``update_elem``, so walk every tracked id
        that resolves to this parent and clear ``available`` on each model.
        Otherwise split entities can stay "available" while the parent is not
        reachable.
        """
        for device_id in list(self._known_devs):
            if self.resolve_metadevice_id(device_id) != metadevice_id:
                continue
            controller = self._known_devs[device_id]
            try:
                item = controller.get_device(device_id)
            except DeviceNotFound:
                continue
            if getattr(item, "available", None) is False:
                continue
            if not hasattr(item, "available"):
                continue
            item.available = False
            await controller.emit_to_subscribers(
                EventType.RESOURCE_UPDATED, device_id, item
            )

    def _is_shutdown_state_fetch_error(self, exc: BaseException) -> bool:
        """Return True when a state-fetch failure is expected during teardown.

        Home Assistant closes the shared ``ClientSession`` while unload/stop is
        racing in-flight polls; aiohttp then raises ``RuntimeError('Session is
        closed')``. Once ``close()`` has set ``_closed``, further failures are
        also noise.
        """
        if self._closed:
            return True
        if self._web_session is not None and self._web_session.closed:
            return True
        return isinstance(exc, RuntimeError) and "Session is closed" in str(exc)

    async def _handle_state_fetch_exception(
        self, metadevice_id: str | None, exc: BaseException
    ) -> None:
        """Log a failed state fetch; track Forbidden and pause after repeated hits."""
        if self._is_shutdown_state_fetch_error(exc):
            self.logger.debug("Unable to fetch states during shutdown: %s", exc)
            return
        if not isinstance(exc, web_exceptions.HTTPForbidden) or not metadevice_id:
            self.logger.warning("Unable to fetch states: %s", exc)
            return
        count = self._state_fetch_forbidden.get(metadevice_id, 0) + 1
        self._state_fetch_forbidden[metadevice_id] = count
        self.logger.warning(
            "Forbidden fetching states for %s (%s consecutive)",
            metadevice_id,
            count,
        )
        await self._mark_metadevice_unavailable(metadevice_id)
        if count < v1_const.STATE_FETCH_FORBIDDEN_LIMIT:
            return
        self._state_fetch_paused.add(metadevice_id)
        self.logger.warning(
            "Pausing state polls for %s after repeated Forbidden "
            "(resumes on successful discovery)",
            metadevice_id,
        )

    def add_afero_dev(self, device: AferoDevice, device_id: str | None = None) -> None:
        """Add a raw AferoDevice object to the internal cache.

        :param device: The `AferoDevice` object to cache.
        :param device_id: The ID to use for caching. If None, `device.id` is used.
        """
        if not device_id:
            device_id = device.id
        self._known_afero_devices[device_id] = device

    def get_afero_device(self, device_id: str) -> AferoDevice | None:
        """Get the raw AferoDevice object for a given ID.

        :param device_id: The unique identifier of the device.

        :return: The `AferoDevice` object if found, otherwise raises `DeviceNotFound`.
        :raises DeviceNotFound: If the device with the given ID is not found.
        """
        try:
            return self._known_afero_devices[device_id]
        except KeyError as err:
            raise DeviceNotFound(f"Unable to find device for {device_id}") from err

    def find_afero_devices_by_conclave_id(self, device_id: str) -> list[AferoDevice]:
        """Return cached devices matching a Conclave ``deviceId``.

        Conclave pushes use the physical ``deviceId`` (16 hex chars). The bridge
        normally caches metadevices under their metadevice UUID, so lookup scans
        ``device.device_id`` as well as the cache key. Split clones that share a
        physical radio may return multiple entries.
        """
        matches: list[AferoDevice] = []
        seen: set[str] = set()
        for cached in self._known_afero_devices.values():
            if cached.id in seen:
                continue
            if device_id in (cached.device_id, cached.id):
                matches.append(cached)
                seen.add(cached.id)
        return matches

    def resolve_metadevice_id(self, device_id: str) -> str:
        """Return the Afero API metadevice ID used for state queries and updates."""
        try:
            device = self.get_afero_device(device_id)
        except DeviceNotFound:
            return device_id
        if device.split is None:
            return device_id
        return device.split.parent_id

    @property
    def account_id(self) -> str:
        """Get the account ID for the Afero IoT account."""
        if self._account_id is None:
            raise AferoError(
                "Account ID not available; await get_account_id() or initialize() first"
            )
        return self._account_id

    @property
    def afero_client(self) -> str:
        """Get identifier for Afero system."""
        return self._afero_client

    def add_controller(self, name: str, controller_type: type) -> None:
        """Add and instantiate a controller.

        The instantiated controller will be available as an attribute on the bridge
        instance with the provided name.

        :param name: The attribute name for the controller on the bridge instance.
        :param controller_type: The class of the controller to instantiate.
        """
        self._controllers[name] = controller_type(self)
        setattr(self, name, self._controllers[name])

    def set_token_data(self, data: TokenData) -> None:
        """Set TokenData used for querying the API.

        Delegates to :meth:`~aioafero.v1.AferoAuth.set_token_data` (including secret
        registry updates when ``hide_secrets`` is enabled on the bridge).

        :param data: The `TokenData` object to set.
        """
        self._auth.set_token_data(data)

    def set_polling_interval(self, polling_interval: int) -> None:
        """Set the time between polling Afero API.

        :param polling_interval: The polling interval in seconds.
        """
        self._events.polling_interval = polling_interval

    def generate_api_url(self, endpoint: str) -> str:
        """Generate a URL for the Afero API.

        :param endpoint: The API endpoint path.

        :return: The fully qualified API URL.
        """
        endpoint = endpoint.removeprefix("/")
        return f"https://{v1_const.AFERO_CLIENTS[self._afero_client]['API_HOST']}/{endpoint}"

    async def close(self) -> None:
        """Close connection and clean up resources."""
        self._closed = True
        # Cancel ad-hoc work first (includes ``_start_conclave_after_poll``) so
        # a racing start cannot recreate Conclave after we stop it.
        await self._cancel_adhoc_tasks()
        if self._conclave is not None:
            try:
                await self._conclave.stop()
            finally:
                self._conclave = None
            # ``stop()`` may emit lifecycle events that schedule async
            # subscribers onto ``_adhoc_tasks`` — cancel those before teardown.
            await self._cancel_adhoc_tasks()
        for task in self._scheduled_tasks:
            task.cancel()
            await task
        self._scheduled_tasks = []
        await self.events.stop()
        if self._close_session and self._web_session:
            await self._web_session.close()
        self.logger.info("Connection to bridge closed.")

    async def _cancel_adhoc_tasks(self) -> None:
        """Cancel and await all bridge ad-hoc tasks."""
        adhoc = list(self._adhoc_tasks)
        self._adhoc_tasks = []
        for task in adhoc:
            task.cancel()
        if adhoc:
            await asyncio.gather(*adhoc, return_exceptions=True)

    async def __aenter__(self) -> Self:
        """Enter async context: ``await bridge.initialize()``."""
        await self.initialize()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        """Exit async context: ``await bridge.close()``."""
        await self.close()

    @classmethod
    async def open(
        cls,
        username: str,
        refresh_token: str,
        session: aiohttp.ClientSession | None = None,
        *,
        token: str | None = None,
        token_expiration: float | None = None,
        polling_interval: int = 30,
        discovery_interval: int = 3600,
        afero_client: str | None = "hubspace",
        hide_secrets: bool = True,
        hide_username: bool = False,
        poll_version: bool = True,
        client_name: str | None = "aioafero",
        temperature_unit: TemperatureUnit = TemperatureUnit.CELSIUS,
        enable_conclave: bool = False,
    ) -> Self:
        """Create a bridge, initialize it, and wait for the first poll to finish.

        Caller is responsible for ``await bridge.close()`` when not using ``async with``.

        If you use ``async with`` on a bridge returned from ``open``, ``__aenter__`` calls
        ``initialize()`` again but that is a no-op when polling tasks already exist;
        only ``__aexit__`` (``close()``) matters for cleanup.

        Args:
            username: Afero-backed account username.
            refresh_token: OAuth refresh token from login or storage.
            session: Optional shared ``aiohttp.ClientSession``.
            token: Optional non-expired bearer token.
            token_expiration: Unix timestamp when ``token`` expires.
            polling_interval: Seconds between state polls.
            discovery_interval: Seconds between discovery polls.
            afero_client: Afero client identifier (default ``hubspace``).
            hide_secrets: Redact sensitive values from logs.
            hide_username: Treat the username (email) as a secret.
            poll_version: Periodically fetch firmware version metadata.
            client_name: User-Agent token.
            temperature_unit: Unit for temperature API responses.
            enable_conclave: Open the Conclave push socket alongside REST
                polling once the first discovery poll completes.

        Returns:
            Initialized bridge with controllers populated from the first discovery poll.

        """
        close_session = session is None
        if session is None:
            session = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(limit_per_host=3)
            )
        bridge = cls(
            username,
            refresh_token,
            session,
            token=token,
            token_expiration=token_expiration,
            polling_interval=polling_interval,
            discovery_interval=discovery_interval,
            afero_client=afero_client,
            hide_secrets=hide_secrets,
            hide_username=hide_username,
            poll_version=poll_version,
            client_name=client_name,
            temperature_unit=temperature_unit,
            enable_conclave=enable_conclave,
        )
        bridge._close_session = close_session
        try:
            await bridge.initialize()
            await bridge.async_block_until_done()
        except BaseException:
            await bridge.close()
            raise
        return bridge

    def subscribe(
        self,
        callback: EventCallBackType,
    ) -> Callable:
        """Register a callback for resource changes on all initialized controllers.

        REST polling on ``polling_interval`` and optional Conclave push (when
        ``enable_conclave=True``) both update the same cache; controllers merge
        changes and invoke ``callback(event_type, item)`` in-process. ``item`` is
        the controller's resource model (``Fan``, ``Light``, etc.).

        Args:
            callback: Called as ``callback(event_type, item)``. May be sync or async.

        Returns:
            Callable that removes this subscription from every controller.

        """
        unsubscribes = [
            controller.subscribe(callback) for controller in self.controllers
        ]

        def unsubscribe():
            for unsub in unsubscribes:
                unsub()

        return unsubscribe

    async def get_account_id(self) -> str:
        """Lookup the account ID associated with the login.

        :return: The account ID.
        :raises AferoError: If no account ID is found in the API response.
        """
        if self._account_id:
            return self._account_id
        self.logger.debug("Querying API for account id")
        headers = {"host": v1_const.AFERO_CLIENTS[self._afero_client]["API_HOST"]}
        url = self.generate_api_url(v1_const.AFERO_GENERICS["ACCOUNT_ID_ENDPOINT"])
        with self.secret_logger():
            self.logger.debug(
                "GETURL: %s, Headers: %s",
                url,
                headers,
            )
        res = await self.request(
            "GET",
            url,
            headers=headers,
        )
        res.raise_for_status()
        json_data = await res.json()
        if not isinstance(json_data, dict):
            raise AferoError("No account ID found")
        account_access = json_data.get("accountAccess") or []
        if not account_access:
            raise AferoError("No account ID found")
        account = (account_access[0] or {}).get("account") or {}
        account_id = account.get("accountId")
        if not account_id:
            raise AferoError("No account ID found")
        add_secret(account_id)
        self._account_id = account_id
        return account_id

    async def initialize(self) -> None:
        """Initialize the bridge for communication with Afero API.

        To ensure the bridge is fully initialized, call async_block_until_done().
        """
        if len(self._scheduled_tasks) == 0:
            await self.get_account_id()
            for controller in self._controllers.values():
                if controller.initialized:
                    continue
                self.add_job(asyncio.create_task(controller.initialize()))
            self.add_job(asyncio.create_task(self.initialize_cleanup()))
            self.add_job(asyncio.create_task(self.events.initialize()))
            self.add_job(asyncio.create_task(self.events.wait_for_first_poll()))
            if self._enable_conclave:
                self.add_job(asyncio.create_task(self._start_conclave_after_poll()))

    async def _start_conclave_after_poll(self) -> None:
        """Wait for the first REST discovery poll, then start the Conclave client.

        Conclave pushes are keyed by physical ``deviceId`` and resolved through
        ``description.functions`` semantics; both arrive in the discovery poll,
        so we never start the socket before that index is populated. We also
        drain the event queue so controller ``_items`` are ready before push
        updates can arrive.
        """
        await self.events.wait_for_first_poll()
        # Drain discovery events only — do not ``async_block_until_done`` on the
        # bridge, which would ``gather`` this ad-hoc task and deadlock.
        await self.events.async_block_until_done()
        if self._closed:
            return
        if self._conclave is None:
            self._conclave = ConclaveClient(self)
        await self._conclave.start()
        if self._closed:
            await self._conclave.stop()
            self._conclave = None
            return
        if not await self._conclave.wait_until_logged_in():
            self.logger.warning(
                "Conclave login did not complete within 60s; push updates may be delayed"
            )

    async def fetch_discovery_data(self, version_poll=False) -> list[dict[Any, str]]:
        """Query the API for all device data.

        :param version_poll: If True, also poll for device version information.

        :return: A list of dictionaries, each representing a device.
        """
        task = asyncio.create_task(self._fetch_data(version_poll))
        self.add_job(task)
        await task
        return task.result()

    async def _fetch_data(self, version_poll=False) -> list[dict[Any, str]]:
        """Query the API."""
        self.logger.debug("Querying API for all data")
        headers = {
            "host": v1_const.AFERO_CLIENTS[self._afero_client]["API_DATA_HOST"],
        }
        params = {"expansions": "state,capabilities,semantics"}
        if self.temperature_unit == TemperatureUnit.FAHRENHEIT:
            params["units"] = self.temperature_unit.value
        url = self.generate_api_url(
            v1_const.AFERO_GENERICS["API_DEVICE_ENDPOINT"].format(self.account_id)
        )
        res = await self.request(
            "get",
            url,
            headers=headers,
            params=params,
        )
        res.raise_for_status()
        data = await res.json()
        if not isinstance(data, list):
            raise TypeError(data)
        if version_poll:
            await self._attach_version_data(data)

        return data

    async def _attach_version_data(self, data: list[dict[Any, str]]) -> None:
        """Attach ``version_data`` to each metadevice in ``data`` (in place).

        Version info is cosmetic; one device's versions endpoint failing must
        not abort the whole discovery poll.
        """
        devs: dict[str, dict | None] = {}
        for dev in data:
            if dev.get("typeId") != "metadevice.device":
                continue
            dev_id = dev.get("deviceId")
            if not dev_id:
                continue
            if dev_id not in devs:
                try:
                    devs[dev_id] = await self.get_device_version(dev_id)
                except (
                    TimeoutError,
                    aiohttp.ClientError,
                    web_exceptions.HTTPForbidden,
                    ExceededMaximumRetries,
                ) as err:
                    self.logger.warning(
                        "Unable to fetch version data for device %s: %s",
                        dev_id,
                        err,
                    )
                    devs[dev_id] = None
            dev["version_data"] = devs[dev_id]

    async def fetch_metadevice(self, metadevice_id: str) -> dict[Any, str] | None:
        """Fetch one metadevice with state/capabilities/semantics expansions.

        Used by Conclave ``public`` / ``invalidate`` add handling when the push
        only carries a ``metadeviceId``.

        :param metadevice_id: Metadevice UUID to fetch.

        :return: The metadevice JSON object, or ``None`` when the API returns an
            empty/non-object body.
        :raises ClientResponseError: On non-success HTTP responses (including 404).
        """
        task = asyncio.create_task(self._fetch_metadevice(metadevice_id))
        self.add_job(task)
        await task
        return task.result()

    async def _fetch_metadevice(self, metadevice_id: str) -> dict[Any, str] | None:
        """Query the API for a single metadevice."""
        self.logger.debug("Querying API for metadevice %s", metadevice_id)
        headers = {
            "host": v1_const.AFERO_CLIENTS[self._afero_client]["API_DATA_HOST"],
        }
        params = {"expansions": "state,capabilities,semantics"}
        if self.temperature_unit == TemperatureUnit.FAHRENHEIT:
            params["units"] = self.temperature_unit.value
        url = self.generate_api_url(
            v1_const.AFERO_GENERICS["API_DEVICE_ENDPOINT"].format(self.account_id)
            + f"/{metadevice_id}"
        )
        res = await self.request(
            "get",
            url,
            headers=headers,
            params=params,
        )
        res.raise_for_status()
        data = await res.json()
        if not isinstance(data, dict):
            return None
        return data

    async def fetch_device_states(self, device_id) -> list[dict[Any, str]]:
        """Query the API for new device states.

        :param device_id: The ID of the device to fetch states for.

        :return: A list of `AferoState` objects representing the device's states.
        """
        task = asyncio.create_task(self._fetch_device_states(device_id))
        self.add_job(task)
        await task
        return task.result()[1]

    async def fetch_all_device_states(self) -> list[AferoDevice]:
        """Query the API for all known device states.

        :return: A list of `AferoDevice` objects with updated states.
        """
        task = asyncio.create_task(self._fetch_all_device_states())
        self.add_job(task)
        await task
        return task.result()

    async def _fetch_all_device_states(self) -> list[AferoDevice]:
        """Query the API for all known device states."""
        # Split entities share a parent metadevice; poll each parent once.
        metadevice_ids = {
            self.resolve_metadevice_id(device_id) for device_id in self._known_devs
        }
        active_ids = sorted(
            mid for mid in metadevice_ids if not self._state_fetch_is_paused(mid)
        )
        tasks = [
            self._fetch_device_states(metadevice_id) for metadevice_id in active_ids
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        updated_devices: list[AferoDevice] = []
        for metadevice_id, result in zip(active_ids, results, strict=True):
            if isinstance(result, BaseException):
                if isinstance(result, asyncio.CancelledError):
                    raise result
                await self._handle_state_fetch_exception(metadevice_id, result)
                continue
            device_id, states = result
            self._clear_state_fetch_tracking(device_id)
            try:
                device = self.get_afero_device(device_id)
            except DeviceNotFound:
                self.logger.warning("Device %s not found in cache", device_id)
                continue
            device.states = states
            updated_devices.append(device)
        return updated_devices

    async def _fetch_device_states(self, device_id) -> tuple[str, list[dict[Any, str]]]:
        """Query the API for new device states."""
        self.logger.debug("Querying the API for updated states for %s", device_id)
        headers = {
            "host": v1_const.AFERO_CLIENTS[self._afero_client]["API_DATA_HOST"],
        }
        params = {}
        if self.temperature_unit == TemperatureUnit.FAHRENHEIT:
            params["units"] = self.temperature_unit.value
        url = self.generate_api_url(
            v1_const.AFERO_GENERICS["API_DEVICE_STATE_ENDPOINT"].format(
                self.account_id, device_id
            )
        )
        res = await self.request(
            "get",
            url,
            headers=headers,
            params=params,
        )
        res.raise_for_status()
        data = await res.json()
        states = []
        for state in data.get("values", []):
            try:
                states.append(AferoState(**state))
            except TypeError:
                continue
        metadevice_id = data.get("metadeviceId")
        if not metadevice_id:
            raise AferoError("No metadeviceId in device state response")
        return metadevice_id, states

    async def get_device_version(self, device_id: str) -> dict:
        """Query the API for device version information.

        :param device_id: The ID of the device to get version info for.

        :return: A dictionary containing version information.
        """
        endpoint = v1_const.AFERO_GENERICS["API_DEVICE_VERSIONS_ENDPOINT"].format(
            self.account_id, device_id
        )
        url = self.generate_api_url(endpoint)
        res = await self.request("GET", url)
        res.raise_for_status()
        return await res.json()

    @asynccontextmanager
    async def create_request(
        self, method: str, url: str, include_token: bool, **kwargs
    ) -> Generator[aiohttp.ClientResponse, None, None]:
        """Create and manage an `aiohttp` request.

        This is an async context manager that attaches authentication headers when
        requested and yields the response from the bridge's session.

        :param method: The HTTP method (e.g., "GET", "POST").
        :param url: The URL for the request.
        :param include_token: If True, an Authorization header with a bearer token
            will be included.
        """
        extras = {}
        if include_token:
            try:
                extras["Authorization"] = f"Bearer {await self._auth.token()}"
            except InvalidAuth:
                self.events.emit(EventType.INVALID_AUTH)
                raise
        headers = self.get_headers(**extras)
        headers.update(kwargs.get("headers", {}))
        kwargs["headers"] = headers
        kwargs["ssl"] = True
        async with self._web_session.request(method, url, **kwargs) as res:
            yield res

    async def request(
        self, method: str, url: str, include_token: bool = True, **kwargs
    ) -> aiohttp.ClientResponse:
        """Make a request to the API with automatic retries.

        :param method: The HTTP method.
        :param url: The request URL.
        :param include_token: Whether to include the auth token. Defaults to True.

        :return: The `aiohttp.ClientResponse` object.
        :raises ExceededMaximumRetries: If the request fails after all retries.
        """
        retries = 0
        self.logger.info("Making request [%s] to %s", method, url)
        with self.secret_logger():
            self.logger.debug("Request kwargs: %s", kwargs)
        while retries < v1_const.MAX_RETRIES:
            retries += 1
            if retries > 1:
                retry_wait = 0.25 * retries
                await asyncio.sleep(retry_wait)
            async with self.create_request(
                method, url, include_token, **kwargs
            ) as resp:
                # 504 means the API is overloaded, back off a bit
                # 503 means the service is temporarily unavailable, back off a bit.
                # 429 means the bridge is rate limiting/overloaded, we should back off a bit.
                if resp.status in [429, 503, 504]:
                    continue
                # 403: credential failure on account endpoints, or no access to a
                # specific resource (e.g. removed device state GET).
                if resp.status == 403:
                    raise web_exceptions.HTTPForbidden
                await resp.read()
                return resp
        raise ExceededMaximumRetries("Exceeded maximum number of retries")

    async def send_service_request(self, device_id: str, states: list[dict[str, Any]]):
        """Manually send state requests to Afero IoT.

        :param device_id: ID for the device
        :param states: List of states to send

        :raises DeviceNotFound: If the device with the given ID is not found.
        """
        controller = self._known_devs.get(device_id)
        if not controller:
            raise DeviceNotFound(f"Unable to find device {device_id}")
        await controller.update(device_id, states=states)

    def get_headers(self, **kwargs):
        """Get default headers for an API call.

        :param kwargs: Additional headers to include.
        :return: A dictionary of headers.
        """
        headers: dict[str, str] = {
            "user-agent": v1_const.AFERO_GENERICS["DEFAULT_USERAGENT"].safe_substitute(
                client_name=self.client_name
            ),
            "accept-encoding": "gzip",
        }
        headers.update(kwargs)
        return headers

    # Task management enables us to block until finished
    def add_job(self, task: asyncio.Task) -> None:
        """Add a job to be processed."""
        self._adhoc_tasks.append(task)

    async def async_block_until_done(self):
        """Block until all ad-hoc and event queue tasks are completed."""
        await asyncio.gather(*self._adhoc_tasks)
        await self.events.async_block_until_done()

    async def initialize_cleanup(self) -> None:
        """Start the background task that cleans up completed ad-hoc tasks."""
        self._scheduled_tasks.append(asyncio.create_task(self.__cleanup_processor()))

    async def __cleanup_processor(self) -> None:
        """Periodically remove finished tasks from the ad-hoc task list."""
        with contextlib.suppress(asyncio.CancelledError):
            while True:
                for task in self._adhoc_tasks[:]:
                    if task.done():
                        self._adhoc_tasks.remove(task)
                await asyncio.sleep(1)

    async def adjust_temperature_unit(
        self,
        temperature_unit: TemperatureUnit,
    ) -> None:
        """Adjust the temperature unit for API responses.

        :param temperature_unit: The desired temperature unit for API responses.
        """
        if self.temperature_unit != temperature_unit:
            self.temperature_unit = temperature_unit
            self.add_job(asyncio.create_task(self.events.perform_discovery_poll()))
