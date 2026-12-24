from dataclasses import replace

import pytest

from aioafero import anonymize_data
from aioafero.device import AferoCapability, AferoDevice, AferoState, SplitDeviceId

POWER_STATE = {
    "functionClass": "power",
    "functionInstance": None,
    "value": "on",
    "lastUpdateTime": 0,
}
GEO_STATE = {
    "functionClass": "geo-coordinates",
    "functionInstance": None,
    "value": {"geo-coordinates": {"latitude": "5", "longitude": "5"}},
}
MAC_STATE = {
    "functionClass": "wifi-mac-address",
    "functionInstance": None,
    "value": "aa:bb:cc:dd:ee:ff",
}
child_dev_1 = AferoDevice(
    id="c-id-1",
    device_id="parent-1",
    model="test-c-dev-1",
    device_class="test-c-dev-1",
    default_name="test-c-dev-1",
    default_image="test-c-dev-1",
    friendly_name="test-c-dev-1",
    functions=[],
    states=[
        AferoState(**POWER_STATE),
        AferoState(**GEO_STATE),
        AferoState(**MAC_STATE),
    ],
    children=[],
    manufacturerName="test-manuf",
)
child_dev_2 = AferoDevice(
    id="c-id-2",
    device_id="parent-1",
    model="test-c-dev-2",
    device_class="test-c-dev-2",
    default_name="test-c-dev-2",
    default_image="test-c-dev-2",
    friendly_name="test-c-dev-2",
    functions=[],
    states=[
        AferoState(**POWER_STATE),
        AferoState(**GEO_STATE),
        AferoState(**MAC_STATE),
    ],
    children=[],
    manufacturerName="test-manuf",
)

parent_dev_1 = AferoDevice(
    id="p-id-1",
    device_id="parent-1",
    model="test-dev-1",
    device_class="test-dev-1",
    default_name="test-dev-1",
    default_image="test-dev-1",
    friendly_name="test-dev-1",
    capabilities=[
        AferoCapability(
            functionClass="sensor-state",
            type="object",
            schedulable=False,
            functionInstance="sensor-1",
            _opts={"name": "Aaaaa", "locale": "en_US"},
        )
    ],
    functions=[],
    states=[
        AferoState(**POWER_STATE),
        AferoState(**GEO_STATE),
        AferoState(**MAC_STATE),
    ],
    children=[child_dev_1.id, child_dev_2.id],
    manufacturerName="test-manuf",
)


@pytest.fixture
def mock_uuid(mocker):
    calls = 0

    def get_uuid():
        nonlocal calls
        calls += 1
        if calls % 2:
            return "its-a-1"
        return "its-a-2"

    mocker.patch.object(anonymize_data, "uuid4", side_effect=get_uuid)


@pytest.mark.parametrize(
    ("state", "only_geo", "expected"),
    [
        # Non-geo + only_geo
        (
            AferoState(
                functionClass="wifi-mac-address",
                functionInstance=None,
                value="aa:bb:cc:dd:ee:ff",
            ),
            True,
            {
                "functionClass": "wifi-mac-address",
                "functionInstance": None,
                "lastUpdateTime": 0,
                "value": "aa:bb:cc:dd:ee:ff",
            },
        ),
        # Non-geo + not only_geo
        (
            AferoState(
                functionClass="wifi-mac-address",
                functionInstance=None,
                value="aa:bb:cc:dd:ee:ff",
            ),
            False,
            {
                "functionClass": "wifi-mac-address",
                "functionInstance": None,
                "lastUpdateTime": 0,
                "value": "anon data",
            },
        ),
        # Geo data
        (
            AferoState(
                functionClass="geo-coordinates",
                functionInstance=None,
                value={"geo-coordinates": {"latitude": "5", "longitude": "5"}},
            ),
            False,
            {
                "functionClass": "geo-coordinates",
                "functionInstance": None,
                "lastUpdateTime": 0,
                "value": {"geo-coordinates": {"latitude": "0", "longitude": "0"}},
            },
        ),
        # Non-anon data
        (
            AferoState(
                functionClass="power",
                functionInstance=None,
                lastUpdateTime=12345,
                value="on",
            ),
            False,
            {
                "functionClass": "power",
                "functionInstance": None,
                "lastUpdateTime": 0,
                "value": "on",
            },
        ),
    ],
)
def test_anonymize_state(state, only_geo, expected, mocker):
    mocker.patch.object(anonymize_data, "uuid4", return_value="anon data")
    assert anonymize_data.anonymize_state(state, only_geo=only_geo) == expected


@pytest.mark.parametrize(
    ("device", "device_links", "parent_mapping", "anon_name", "expected"),
    [
        # Anon name
        (
            replace(child_dev_1),
            {},
            {},
            True,
            {
                "split": None,
                "friendly_name": "friendly-device-0",
                "id": "its-a-1",
                "device_id": "its-a-2",
                "states": [
                    POWER_STATE,
                    {
                        "functionClass": "geo-coordinates",
                        "functionInstance": None,
                        "lastUpdateTime": 0,
                        "value": {
                            "geo-coordinates": {"latitude": "0", "longitude": "0"}
                        },
                    },
                    {
                        "functionClass": "wifi-mac-address",
                        "functionInstance": None,
                        "lastUpdateTime": 0,
                        "value": "its-a-1",
                    },
                ],
            },
        ),
        # normal name
        (
            replace(child_dev_1),
            {child_dev_1.device_id: "anon-device-id"},
            {child_dev_1.id: {"parent": parent_dev_1.id, "new": "anon-id"}},
            False,
            {
                "split": None,
                "friendly_name": child_dev_1.friendly_name,
                "id": "anon-id",
                "device_id": "anon-device-id",
                "states": [
                    POWER_STATE,
                    {
                        "functionClass": "geo-coordinates",
                        "functionInstance": None,
                        "lastUpdateTime": 0,
                        "value": {
                            "geo-coordinates": {"latitude": "0", "longitude": "0"}
                        },
                    },
                    {
                        "functionClass": "wifi-mac-address",
                        "functionInstance": None,
                        "lastUpdateTime": 0,
                        "value": "its-a-1",
                    },
                ],
            },
        ),
    ],
)
def test_anonymize_device(
    device, device_links, parent_mapping, anon_name, expected, mock_uuid
):
    anon_dev = anonymize_data.anonymize_device(
        device, parent_mapping, device_links, anon_name
    )
    assert device.device_id in device_links
    for key, val in expected.items():
        assert key in anon_dev
        assert anon_dev[key] == val


@pytest.mark.parametrize(
    ("devices", "expected", "new_children"),
    [
        # No parents
        ([child_dev_1], {}, []),
        # Parents
        (
            [parent_dev_1, child_dev_1, child_dev_2],
            {
                "c-id-1": {"parent": "its-a-1", "new": "its-a-2"},
                "c-id-2": {"parent": "its-a-1", "new": "its-a-1"},
            },
            ["its-a-2", "its-a-1"],
        ),
    ],
)
def test_generate_parent_mapping(devices, expected, new_children, mock_uuid):
    assert anonymize_data.generate_parent_mapping(devices) == expected
    if new_children:
        assert devices[0].children == new_children


@pytest.mark.parametrize("anon_name", [True, False])
def test_anonymize_devices(anon_name, mock_uuid):
    expected = [
        {
            "split": None,
            "id": "its-a-1",
            "device_id": "its-a-2",
            "model": "test-dev-1",
            "device_class": "test-dev-1",
            "default_name": "test-dev-1",
            "default_image": "test-dev-1",
            "friendly_name": "test-dev-1",
            "capabilities": [
                {
                    "_opts": {
                        "locale": "en_US",
                        "name": "Aaaaa",
                    },
                    "functionClass": "sensor-state",
                    "functionInstance": "sensor-1",
                    "schedulable": False,
                    "type": "object",
                },
            ],
            "functions": [],
            "states": [
                {
                    "functionClass": "power",
                    "value": "on",
                    "lastUpdateTime": 0,
                    "functionInstance": None,
                },
                {
                    "functionClass": "geo-coordinates",
                    "value": {"geo-coordinates": {"latitude": "0", "longitude": "0"}},
                    "lastUpdateTime": 0,
                    "functionInstance": None,
                },
                {
                    "functionClass": "wifi-mac-address",
                    "value": "its-a-1",
                    "lastUpdateTime": 0,
                    "functionInstance": None,
                },
            ],
            "children": ["its-a-2", "its-a-1"],
            "manufacturerName": "test-manuf",
            "version_data": None,
        },
        {
            "split": None,
            "id": "its-a-2",
            "device_id": "its-a-2",
            "model": "test-c-dev-1",
            "device_class": "test-c-dev-1",
            "default_name": "test-c-dev-1",
            "default_image": "test-c-dev-1",
            "friendly_name": "test-c-dev-1",
            "capabilities": [],
            "functions": [],
            "states": [
                {
                    "functionClass": "power",
                    "value": "on",
                    "lastUpdateTime": 0,
                    "functionInstance": None,
                },
                {
                    "functionClass": "geo-coordinates",
                    "value": {"geo-coordinates": {"latitude": "0", "longitude": "0"}},
                    "lastUpdateTime": 0,
                    "functionInstance": None,
                },
                {
                    "functionClass": "wifi-mac-address",
                    "value": "its-a-1",
                    "lastUpdateTime": 0,
                    "functionInstance": None,
                },
            ],
            "children": [],
            "manufacturerName": "test-manuf",
            "version_data": None,
        },
        {
            "split": None,
            "id": "its-a-2",
            "device_id": "its-a-2",
            "model": "test-c-dev-2",
            "device_class": "test-c-dev-2",
            "default_name": "test-c-dev-2",
            "default_image": "test-c-dev-2",
            "friendly_name": "test-c-dev-2",
            "capabilities": [],
            "functions": [],
            "states": [
                {
                    "functionClass": "power",
                    "value": "on",
                    "lastUpdateTime": 0,
                    "functionInstance": None,
                },
                {
                    "functionClass": "geo-coordinates",
                    "value": {"geo-coordinates": {"latitude": "0", "longitude": "0"}},
                    "lastUpdateTime": 0,
                    "functionInstance": None,
                },
                {
                    "functionClass": "wifi-mac-address",
                    "value": "its-a-1",
                    "lastUpdateTime": 0,
                    "functionInstance": None,
                },
            ],
            "children": [],
            "manufacturerName": "test-manuf",
            "version_data": None,
        },
    ]
    if anon_name:
        expected[0]["friendly_name"] = "friendly-device-1"
        expected[1]["friendly_name"] = "friendly-device-2"
        expected[2]["friendly_name"] = "friendly-device-3"
    assert (
        anonymize_data.anonymize_devices(
            [parent_dev_1, child_dev_1, child_dev_2], anon_name=anon_name
        )
        == expected
    )


def test_anonymize_split_rewrites_parent_id(mock_uuid):
    """Split dumps must not keep the real parent UUID in ``split``."""
    parent = "c12e2c2c-c009-41bb-963f-d4f3a77d6928"
    clone = AferoDevice(
        id=parent,
        device_id="physical",
        model="m",
        device_class="switch",
        default_name="n",
        default_image="i",
        friendly_name="f",
        split=SplitDeviceId(parent, "light", "light-sensor-enabled"),
    )
    clone.id = str(clone.split)
    anon = anonymize_data.anonymize_device(clone, {}, {}, False)
    assert anon["split"]["parent_id"] == "its-a-1"
    assert anon["split"]["identifier"] == "light"
    assert anon["split"]["instance"] == "light-sensor-enabled"
    assert anon["id"] == "its-a-1-light-light-sensor-enabled"
    assert parent not in anon["id"]
    assert parent not in str(anon["split"])


def test_anonymize_split_clones_share_parent_mapping(mock_uuid):
    parent = "real-parent-uuid"
    clones = [
        AferoDevice(
            id=str(SplitDeviceId(parent, "light", instance)),
            device_id="physical",
            model="m",
            device_class="light",
            default_name="n",
            default_image="i",
            friendly_name="f",
            split=SplitDeviceId(parent, "light", instance),
        )
        for instance in ("main", "trim")
    ]
    anon = anonymize_data.anonymize_devices(clones)
    assert anon[0]["split"]["parent_id"] == anon[1]["split"]["parent_id"] == "its-a-1"
    assert {a["split"]["instance"] for a in anon} == {"main", "trim"}
    assert {a["id"] for a in anon} == {
        "its-a-1-light-main",
        "its-a-1-light-trim",
    }


@pytest.mark.parametrize(
    ("function_class", "value", "expected"),
    [
        (
            "abc-receiver-keys",
            {"keys": {"list": [{"deviceId": [1, 35], "key": [19, 113], "type": 2}]}},
            {"keys": {"list": [{"deviceId": [0, 0], "key": [0, 0], "type": 2}]}},
        ),
        (
            "lock-pin",
            {"lock-pin": {"pin": "1234", "active": True, "type": 0}},
            {"lock-pin": {"pin": "", "active": True, "type": 0}},
        ),
        ("lock-pin", {"lock-pin": {"pin": None}}, {"lock-pin": {"pin": None}}),
        # Without the fields that tell what is secret
        ("lock-pin", "1234", ""),
        ("pin", 1234, 0),
        ("pin", None, None),
        ("pin-unlock", "1234", ""),
        ("abc-receiver-keys", [[1, 35], [19, 113]], [[0, 0], [0, 0]]),
        ("abc-transmitter-key", [19, 113], [0, 0]),
        # An unknown state, where a flag cannot tell who someone is
        (
            "new",
            {"pin": {"code": 1234, "active": True}},
            {"pin": {"code": 0, "active": True}},
        ),
        ("power", "on", "on"),
    ],
)
def test_anonymize_secret_fields(function_class, value, expected):
    """Keys and PINs are left out, and what they are part of is not."""
    state = AferoState(functionClass=function_class, value=value)
    assert anonymize_data.anonymize_state(state)["value"] == expected


@pytest.mark.parametrize("function_class", sorted(anonymize_data.ANONYMIZE_STATES))
def test_anonymize_identifying_states(function_class):
    state = AferoState(functionClass=function_class, value="private")
    assert "private" not in str(anonymize_data.anonymize_state(state))
