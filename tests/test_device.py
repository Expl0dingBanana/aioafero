import json
from pathlib import Path

import pytest

from aioafero import device
from aioafero.device import AferoState, merge_afero_states

with (Path(__file__).parent / "v1" / "data" / "device_lock.json").open() as fh:
    device_lock_response = json.load(fh)
    lock_dev = device.get_afero_device(device_lock_response[0])


@pytest.mark.parametrize(
    ("afero_device", "expected"),
    [
        # Everything is set correctly
        (
            {
                "id": "id",
                "device_id": "device_id",
                "model": "model",
                "device_class": "device_class",
                "default_name": "default_name",
                "default_image": "default_image",
                "friendly_name": "friendly_name",
                "functions": ["functions!"],
                "states": [],
            },
            device.AferoDevice(
                id="id",
                device_id="device_id",
                model="model",
                device_class="device_class",
                default_name="default_name",
                default_image="default_image",
                friendly_name="friendly_name",
                functions=["functions!"],
                states=[],
            ),
        ),
        # DriskolFan
        (
            {
                "id": "id",
                "device_id": "device_id",
                "model": "",
                "device_class": "fan",
                "default_name": "default_name",
                "default_image": "ceiling-fan-snyder-park-icon",
                "friendly_name": "friendly_name",
                "functions": ["functions!"],
                "states": [],
            },
            device.AferoDevice(
                id="id",
                device_id="device_id",
                model="Driskol",
                device_class="fan",
                default_name="default_name",
                default_image="ceiling-fan-snyder-park-icon",
                friendly_name="friendly_name",
                functions=["functions!"],
                states=[],
            ),
        ),
        # VinwoodFan
        (
            {
                "id": "id",
                "device_id": "device_id",
                "model": "",
                "device_class": "fan",
                "default_name": "default_name",
                "default_image": "ceiling-fan-vinings-icon",
                "friendly_name": "friendly_name",
                "functions": ["functions!"],
                "states": [],
            },
            device.AferoDevice(
                id="id",
                device_id="device_id",
                model="Vinwood",
                device_class="fan",
                default_name="default_name",
                default_image="ceiling-fan-vinings-icon",
                friendly_name="friendly_name",
                functions=["functions!"],
                states=[],
            ),
        ),
        # ZandraFan
        (
            {
                "id": "id",
                "device_id": "device_id",
                "model": "TBD",
                "device_class": "fan",
                "default_name": "default_name",
                "default_image": "ceiling-fan-chandra-icon",
                "friendly_name": "friendly_name",
                "functions": ["functions!"],
                "states": [],
            },
            device.AferoDevice(
                id="id",
                device_id="device_id",
                model="Zandra",
                device_class="fan",
                default_name="default_name",
                default_image="ceiling-fan-chandra-icon",
                friendly_name="friendly_name",
                functions=["functions!"],
                states=[],
            ),
        ),
        # NevaliFan
        (
            {
                "id": "id",
                "device_id": "device_id",
                "model": "TBD",
                "device_class": "fan",
                "default_name": "default_name",
                "default_image": "ceiling-fan-ac-cct-dardanus-icon",
                "friendly_name": "friendly_name",
                "functions": ["functions!"],
                "states": [],
            },
            device.AferoDevice(
                id="id",
                device_id="device_id",
                model="Nevali",
                device_class="fan",
                default_name="default_name",
                default_image="ceiling-fan-ac-cct-dardanus-icon",
                friendly_name="friendly_name",
                functions=["functions!"],
                states=[],
            ),
        ),
        # TagerFan
        (
            {
                "id": "id",
                "device_id": "device_id",
                "model": "",
                "device_class": "fan",
                "default_name": "default_name",
                "default_image": "ceiling-fan-slender-icon",
                "friendly_name": "friendly_name",
                "functions": ["functions!"],
                "states": [],
            },
            device.AferoDevice(
                id="id",
                device_id="device_id",
                model="Tager",
                device_class="fan",
                default_name="default_name",
                default_image="ceiling-fan-slender-icon",
                friendly_name="friendly_name",
                functions=["functions!"],
                states=[],
            ),
        ),
        # Dimmer switch
        (
            {
                "id": "id",
                "device_id": "device_id",
                "model": "dimmer",
                "device_class": "switch",
                "default_name": "default_name",
                "default_image": "ceiling-fan-slender-icon",
                "friendly_name": "friendly_name",
                "functions": ["functions!"],
                "states": [
                    device.AferoState(
                        functionClass="brightness",
                        functionInstance=None,
                        lastUpdateTime=1668551478232,
                        value=40,
                    )
                ],
            },
            device.AferoDevice(
                id="id",
                device_id="device_id",
                model="dimmer",
                device_class="light",
                default_name="default_name",
                default_image="ceiling-fan-slender-icon",
                friendly_name="friendly_name",
                functions=["functions!"],
                states=[
                    device.AferoState(
                        functionClass="brightness",
                        functionInstance=None,
                        lastUpdateTime=1668551478232,
                        value=40,
                    )
                ],
            ),
        ),
        # Glass door
        (
            {
                "id": "id",
                "device_id": "device_id",
                "model": "glass-door",
                "device_class": "glass-door",
                "default_name": "default_name",
                "default_image": "glass-door-icon",
                "friendly_name": "friendly_name",
                "functions": ["functions!"],
                "states": [
                    device.AferoState(
                        functionClass="power",
                        functionInstance=None,
                        lastUpdateTime=1668551478232,
                        value="off",
                    )
                ],
            },
            device.AferoDevice(
                id="id",
                device_id="device_id",
                model="glass-door",
                device_class="switch",
                default_name="default_name",
                default_image="glass-door-icon",
                friendly_name="friendly_name",
                functions=["functions!"],
                states=[
                    device.AferoState(
                        functionClass="power",
                        functionInstance=None,
                        lastUpdateTime=1668551478232,
                        value="off",
                    )
                ],
                manufacturerName="Feather River Doors",
            ),
        ),
        # Exhaust fan
        (
            {
                "id": "id",
                "device_id": "device_id",
                "model": "glass-door",
                "device_class": "exhaust-fan",
                "default_name": "default_name",
                "default_image": "fan-exhaust-icon",
                "friendly_name": "friendly_name",
                "functions": ["functions!"],
                "states": [
                    device.AferoState(
                        functionClass="power",
                        functionInstance=None,
                        lastUpdateTime=1668551478232,
                        value="off",
                    )
                ],
            },
            device.AferoDevice(
                id="id",
                device_id="device_id",
                model="BF1112",
                device_class="exhaust-fan",
                default_name="default_name",
                default_image="fan-exhaust-icon",
                friendly_name="friendly_name",
                functions=["functions!"],
                states=[
                    device.AferoState(
                        functionClass="power",
                        functionInstance=None,
                        lastUpdateTime=1668551478232,
                        value="off",
                    )
                ],
                manufacturerName=None,
            ),
        ),
        # 12A19060WRGBWH2
        (
            {
                "id": "id",
                "device_id": "device_id",
                "model": "glass-door",
                "device_class": "light",
                "default_name": "default_name",
                "default_image": "a19-e26-color-cct-60w-smd-frosted-icon",
                "friendly_name": "friendly_name",
                "functions": ["functions!"],
                "states": [
                    device.AferoState(
                        functionClass="power",
                        functionInstance=None,
                        lastUpdateTime=1668551478232,
                        value="off",
                    )
                ],
            },
            device.AferoDevice(
                id="id",
                device_id="device_id",
                model="12A19060WRGBWH2",
                device_class="light",
                default_name="default_name",
                default_image="a19-e26-color-cct-60w-smd-frosted-icon",
                friendly_name="friendly_name",
                functions=["functions!"],
                states=[
                    device.AferoState(
                        functionClass="power",
                        functionInstance=None,
                        lastUpdateTime=1668551478232,
                        value="off",
                    )
                ],
                manufacturerName=None,
            ),
        ),
        (
            {
                "id": "id",
                "device_id": "device_id",
                "model": "glass-door",
                "device_class": "light",
                "default_name": "default_name",
                "default_image": "slide-dimmer-icon",
                "friendly_name": "friendly_name",
                "functions": ["functions!"],
                "states": [
                    device.AferoState(
                        functionClass="power",
                        functionInstance=None,
                        lastUpdateTime=1668551478232,
                        value="off",
                    )
                ],
            },
            device.AferoDevice(
                id="id",
                device_id="device_id",
                model="HPDA110NWBP",
                device_class="light",
                default_name="default_name",
                default_image="slide-dimmer-icon",
                friendly_name="friendly_name",
                functions=["functions!"],
                states=[
                    device.AferoState(
                        functionClass="power",
                        functionInstance=None,
                        lastUpdateTime=1668551478232,
                        value="off",
                    )
                ],
                manufacturerName=None,
            ),
        ),
        (
            {
                "id": "id",
                "device_id": "device_id",
                "model": "TBD",
                "device_class": "switch",
                "default_name": "default_name",
                "default_image": "smart-switch-icon",
                "friendly_name": "friendly_name",
                "functions": ["functions!"],
                "states": [
                    device.AferoState(
                        functionClass="power",
                        functionInstance=None,
                        lastUpdateTime=1668551478232,
                        value="off",
                    )
                ],
            },
            device.AferoDevice(
                id="id",
                device_id="device_id",
                model="HPSA11CWB",
                device_class="switch",
                default_name="default_name",
                default_image="smart-switch-icon",
                friendly_name="friendly_name",
                functions=["functions!"],
                states=[
                    device.AferoState(
                        functionClass="power",
                        functionInstance=None,
                        lastUpdateTime=1668551478232,
                        value="off",
                    )
                ],
                manufacturerName=None,
            ),
        ),
        # LCN3002LM-01 WH
        (
            {
                "id": "id",
                "device_id": "device_id",
                "model": "model",
                "device_class": "light",
                "default_name": "default_name",
                "default_image": "bright-edgelit-flushmount-light-icon",
                "friendly_name": "friendly_name",
                "functions": ["functions!"],
                "states": [],
            },
            device.AferoDevice(
                id="id",
                device_id="device_id",
                manufacturerName="Commercial-Electric",
                model="LCN3002LM-01 WH",
                device_class="light",
                default_name="default_name",
                default_image="bright-edgelit-flushmount-light-icon",
                friendly_name="friendly_name",
                functions=["functions!"],
                states=[],
            ),
        ),
    ],
)
def test_AferoDevice(afero_device, expected):
    assert device.AferoDevice(**afero_device) == expected


@pytest.mark.parametrize(
    ("afero_device", "expected_attrs"),
    [
        # Validate when values are missing
        (
            {},
            {
                "id": None,
                "device_id": None,
                "model": None,
                "device_class": None,
                "default_name": None,
                "default_image": None,
                "friendly_name": None,
                "functions": [],
            },
        ),
        # Ensure values are properly parsed
        (
            device_lock_response[0],
            {
                "id": "5a5d5e04-a6ad-47c0-b9f4-b9fe5c049ef4",
                "device_id": "46379474-569a-4b20-857a-9f00efc2ce1e",
                "model": "Keypad Deadbolt Lock",
                "device_class": "door-lock",
                "default_name": "Keypad Deadbolt Lock",
                "default_image": "keypad-deadbolt-lock-icon",
                "friendly_name": "Friendly Name 2",
                "functions": device_lock_response[0]["description"]["functions"],
            },
        ),
    ],
)
def test_get_afero_device(afero_device, expected_attrs):
    dev = device.get_afero_device(afero_device)
    for key, val in expected_attrs.items():
        assert getattr(dev, key) == val, (
            f"Key {key} did not match, {getattr(dev, key)} != {val}"
        )


@pytest.mark.parametrize(
    ("data", "expected_attrs"),
    [
        # verify defaults
        (
            {
                "functionClass": "class",
                "value": "beans",
            },
            {
                "functionClass": "class",
                "value": "beans",
                "functionInstance": None,
                "lastUpdateTime": None,
            },
        ),
        # verify defaults
        (
            {
                "functionClass": "class",
                "value": "beans",
                "functionInstance": "beans",
                "lastUpdateTime": 4,
            },
            {
                "functionClass": "class",
                "value": "beans",
                "functionInstance": "beans",
                "lastUpdateTime": 4,
            },
        ),
    ],
)
def test_AferoState(data, expected_attrs):
    elem = device.AferoState(**data)
    for key, val in expected_attrs.items():
        assert getattr(elem, key) == val


def test_AferoDevice_hash():
    dev = device.get_afero_device(device_lock_response[0])
    hash_check = {dev: True}
    assert dev in hash_check


@pytest.mark.parametrize(
    ("functions", "func_class", "func_instance", "expected"),
    [
        ([], "cool", "beans", None),
        (lock_dev.functions, "lock-pin", None, None),
        (lock_dev.functions, "lock-pin", "lock-pin-9", lock_dev.functions[19]),
    ],
)
def test_get_function_from_device(functions, func_class, func_instance, expected):
    assert (
        device.get_function_from_device(functions, func_class, func_instance)
        == expected
    )


@pytest.mark.parametrize(
    (("capability"), ("expected")),
    [
        (
            {
                "functionClass": "sensor-state",
                "functionInstance": "sensor-1",
                "type": "object",
                "schedulable": False,
                "name": "Aaaaa",
                "locale": "en_US",
            },
            device.AferoCapability(
                functionClass="sensor-state",
                type="object",
                schedulable=False,
                functionInstance="sensor-1",
                _opts={"name": "Aaaaa", "locale": "en_US"},
            ),
        ),
        (
            {"functionClass": "siren-action", "type": "object", "schedulable": False},
            device.AferoCapability(
                functionClass="siren-action",
                type="object",
                schedulable=False,
            ),
        ),
    ],
)
def test_transform_capability(capability, expected):
    actual = device.transform_capability(capability)
    assert actual == expected
    assert actual.options == expected._opts


def test_get_afero_device_with_capabilities():
    path_to_file: Path = (
        Path(__file__).parent / "v1" / "data" / "device-with-capabilities.json"
    )
    with path_to_file.open() as fh:
        data = json.load(fh)
    dev = device.get_afero_device(data[0])
    assert len(dev.capabilities) == 102


capabilities = [
    device.AferoCapability(
        functionClass="temperature",
        type="numeric",
        schedulable=True,
        functionInstance="cooling-target",
        _opts={"range": {"min": 60, "max": 86, "step": 1}},
    )
]


@pytest.mark.parametrize(
    ("capabilities", "func_class", "func_instance", "expected"),
    [
        (capabilities, "temperature", "cooling-target", capabilities[0]),
        (capabilities, "temperature", "heating-target", None),
        (capabilities, "none-instance", "heating-target", None),
    ],
)
def test_get_capability_from_device(capabilities, func_class, func_instance, expected):
    assert (
        device.get_capability_from_device(capabilities, func_class, func_instance)
        == expected
    )


def test_capability_raw_dump():
    cap = capabilities[0]
    assert cap.raw_dump() == {
        "functionClass": "temperature",
        "type": "numeric",
        "schedulable": True,
        "functionInstance": "cooling-target",
        "range": {"min": 60, "max": 86, "step": 1},
    }


def test_merge_afero_states():
    existing = [
        AferoState(functionClass="power", value="on", functionInstance="main"),
        AferoState(functionClass="power", value="off", functionInstance="trim"),
    ]
    incoming = [
        AferoState(functionClass="power", value="off", functionInstance="main"),
    ]
    merged = merge_afero_states(existing, incoming)
    by_instance = {(s.functionInstance, s.value) for s in merged}
    assert by_instance == {("main", "off"), ("trim", "off")}


def test_split_device_id_str():
    parent = "c12e2c2c-c009-41bb-963f-d4f3a77d6928"
    split = device.SplitDeviceId(parent, "light", "light-sensor-enabled")
    assert str(split) == f"{parent}-light-light-sensor-enabled"
    assert split.parent_id == parent
    assert split.identifier == "light"
    assert split.instance == "light-sensor-enabled"


def test_apply_split_sets_id_from_parent():
    dev = device.AferoDevice(
        id="parent-id",
        device_id="device",
        model="m",
        device_class="light",
        default_name="n",
        default_image="i",
        friendly_name="f",
    )
    assert dev.split_identifier is None
    dev.apply_split("light", "light-sensor-enabled")
    assert dev.split.parent_id == "parent-id"
    assert dev.split.identifier == "light"
    assert dev.split.instance == "light-sensor-enabled"
    assert dev.id == "parent-id-light-light-sensor-enabled"
    assert dev.split_identifier == "light"
    with pytest.raises(ValueError, match="already split"):
        dev.apply_split("light", "main")
