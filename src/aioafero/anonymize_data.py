"""Provides an interface for anonymizing data."""

__all__ = ["anonymize_device", "anonymize_devices"]

from dataclasses import asdict
from typing import Any
from uuid import uuid4

from .device import AferoDevice, AferoState, SplitDeviceId

ANONYMIZE_STATES: set[str] = {
    "ble-mac-address",
    "disarm",
    "keypad-device-id",
    "micro-hub-soul-mates",
    "siren-device-id",
    "wifi-mac-address",
    "wifi-ssid",
}
# Fields inside any state, such as the Bluetooth keys of ``abc-receiver-keys``
ANONYMIZE_FIELDS: set[str] = {"deviceId", "key", "pin"}
# States that are a secret as a whole if they do not have such fields
SECRET_STATES: set[str] = {
    "abc-receiver-keys",
    "abc-transmitter-key",
    "lock-pin",
    "pin",
    "pin-unlock",
}

FNAME_IND: int = 0


def anonymize_devices(
    devices: list[AferoDevice], anon_name: bool = False
) -> list[dict]:
    """Remove identifying information from the device.

    :param devices: List of devices to anonymize
    :param anon_name: If true, give each device a unique name
    """
    parents = generate_parent_mapping(devices)
    device_links = {}
    split_parents: dict[str, str] = {}
    return [
        anonymize_device(dev, parents, device_links, anon_name, split_parents)
        for dev in devices
    ]


def generate_parent_mapping(devices: list[AferoDevice]) -> dict:
    """Generate anonymize links between parents and children.

    :param devices: List of devices to anonymize
    """
    mapping = {}
    for device in devices:
        if device.children:
            device.id = str(uuid4())
        new_children = []
        for child_id in device.children:
            new_uuid = str(uuid4())
            mapping[child_id] = {"parent": device.id, "new": new_uuid}
            new_children.append(new_uuid)
        device.children = new_children
    return mapping


def anonymize_device(
    dev: AferoDevice,
    parent_mapping: dict,
    device_links: dict,
    anon_name: bool,
    split_parents: dict[str, str] | None = None,
) -> dict:
    """Convert an AferoDevice into an anonymized dictionary."""
    if split_parents is None:
        split_parents = {}
    fake_dev = asdict(dev)
    if anon_name:
        global FNAME_IND  # noqa: PLW0603
        fake_dev["friendly_name"] = f"friendly-device-{FNAME_IND}"
        FNAME_IND += 1
    if dev.split is not None:
        orig_parent = dev.split.parent_id
        if orig_parent not in split_parents:
            split_parents[orig_parent] = str(uuid4())
        anon_split = SplitDeviceId(
            split_parents[orig_parent],
            dev.split.identifier,
            dev.split.instance,
        )
        fake_dev["split"] = asdict(anon_split)
        fake_dev["id"] = str(anon_split)
    elif dev.id in parent_mapping:
        fake_dev["id"] = parent_mapping[dev.id]["new"]
    else:
        fake_dev["id"] = str(uuid4())
    dev_link = dev.device_id
    if dev_link not in device_links:
        device_links[dev_link] = str(uuid4())
    fake_dev["device_id"] = device_links[dev_link]
    fake_dev["states"] = []
    for state in dev.states:
        fake_dev["states"].append(anonymize_state(state))
    return fake_dev


def anonymize_fields(value: Any, *, secret: bool = False) -> Any:
    """Blank the secret fields of a state, and keep its structure."""
    if isinstance(value, dict):
        return {
            key: anonymize_fields(val, secret=secret or key in ANONYMIZE_FIELDS)
            for key, val in value.items()
        }
    if isinstance(value, list):
        return [anonymize_fields(val, secret=secret) for val in value]
    if not secret or value is None or isinstance(value, bool):
        return value
    return "" if isinstance(value, str) else 0


def anonymize_state(state: AferoState, only_geo: bool = False) -> dict:
    fake_state = asdict(state)
    fake_state["lastUpdateTime"] = 0
    if fake_state["functionClass"] == "geo-coordinates":
        fake_state["value"] = {"geo-coordinates": {"latitude": "0", "longitude": "0"}}
    elif not only_geo:
        if fake_state["functionClass"] in ANONYMIZE_STATES:
            fake_state["value"] = str(uuid4())
        else:
            value = fake_state["value"]
            fake_state["value"] = anonymize_fields(
                value,
                secret=fake_state["functionClass"] in SECRET_STATES
                and not isinstance(value, dict),
            )
    return fake_state
