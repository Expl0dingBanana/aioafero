import pytest

from aioafero.device import AferoDevice
from aioafero.v1.conclave import semantics


def _device(functions: list[dict]) -> AferoDevice:
    return AferoDevice(
        id="dev",
        device_id="dev",
        model="m",
        device_class="light",
        default_name="n",
        default_image="i",
        friendly_name="f",
        functions=functions,
        states=[],
    )


def test_build_attribute_index_skips_non_dict_functions():
    device = _device(
        [
            None,  # type: ignore[list-item]
            "bad",  # type: ignore[list-item]
            {
                "functionClass": "power",
                "values": [
                    {
                        "name": "on",
                        "deviceValues": [
                            {"type": "attribute", "key": "1", "value": "01"}
                        ],
                    }
                ],
            },
        ]
    )
    index = semantics.build_attribute_index(device)
    assert list(index) == ["1"]
    assert index["1"][0].function_class == "power"


def test_build_attribute_index_groups_by_key():
    device = _device(
        [
            {
                "functionClass": "power",
                "functionInstance": None,
                "values": [
                    {
                        "name": "on",
                        "deviceValues": [
                            {"type": "attribute", "key": "1", "value": "01"}
                        ],
                    },
                    {
                        "name": "off",
                        "deviceValues": [
                            {"type": "attribute", "key": "1", "value": "00"}
                        ],
                    },
                ],
            },
            {
                "functionClass": "brightness",
                "functionInstance": None,
                "type": "numeric",
                "values": [
                    {
                        "name": "brightness",
                        "deviceValues": [{"type": "attribute", "key": "2"}],
                    }
                ],
            },
        ]
    )
    index = semantics.build_attribute_index(device)
    assert set(index) == {"1", "2"}
    assert {b.value_name for b in index["1"]} == {"on", "off"}
    assert index["2"][0].function_class == "brightness"
    assert index["2"][0].device_value is None
    assert index["1"][0].function_type is None
    assert index["2"][0].function_type == "numeric"


def test_build_attribute_index_skips_missing_pieces():
    device = _device(
        [
            {"functionClass": None, "values": []},
            {
                "functionClass": "power",
                "values": [
                    {
                        "name": "on",
                        "deviceValues": [
                            {"type": "category", "key": "1"},
                            {"type": "attribute"},
                            {"type": "attribute", "key": "1"},
                        ],
                    }
                ],
            },
            {
                "functionClass": "noisy",
                "values": [None],
            },
        ]
    )
    index = semantics.build_attribute_index(device)
    assert list(index) == ["1"]
    assert len(index["1"]) == 1


def test_build_attribute_index_handles_missing_functions():
    device = _device([])
    device.functions = None  # type: ignore[assignment]
    assert semantics.build_attribute_index(device) == {}


def test_resolve_binding_single_binding_used_directly():
    index = {
        "4": [
            semantics.SemanticBinding(
                function_class="brightness",
                function_instance=None,
                value_name="brightness",
                device_value=None,
            )
        ]
    }
    binding = semantics.resolve_binding(index, "4", "40")
    assert binding is not None
    assert binding.function_class == "brightness"


def test_resolve_binding_picks_enum_match_via_value():
    bindings = [
        semantics.SemanticBinding("power", None, "off", "00"),
        semantics.SemanticBinding("power", None, "on", "01"),
    ]
    binding = semantics.resolve_binding({"1": bindings}, 1, "01")
    assert binding is bindings[1]


def test_resolve_binding_falls_back_to_data_for_blobs():
    bindings = [
        semantics.SemanticBinding(
            "color-sequence",
            "custom",
            "sleep",
            "0504008C0A280008078C0A05000000",
        ),
        semantics.SemanticBinding(
            "color-sequence",
            "custom",
            "rainbow",
            "DEADBEEF",
        ),
    ]
    # Conclave pushes the encoded blob as `value` (sometimes upper/lower mix);
    # match via the data field instead.
    binding = semantics.resolve_binding(
        {"300": bindings},
        "300",
        attribute_value=None,
        attribute_data="0504008c0a280008078c0a05000000",
    )
    assert binding is bindings[0]


def test_resolve_binding_returns_first_when_ambiguous():
    bindings = [
        semantics.SemanticBinding("power", None, "off", "00"),
        semantics.SemanticBinding("power", None, "on", "01"),
    ]
    binding = semantics.resolve_binding({"1": bindings}, "1", attribute_value=None)
    assert binding is bindings[0]


def test_resolve_binding_falls_back_when_no_device_value_matches():
    bindings = [
        semantics.SemanticBinding("power", None, "off", "00"),
        semantics.SemanticBinding("power", None, "on", "01"),
    ]
    binding = semantics.resolve_binding({"1": bindings}, "1", "99")
    assert binding is bindings[0]


def test_resolve_binding_unknown_key_returns_none():
    assert semantics.resolve_binding({}, "1", "1") is None
    assert semantics.resolve_binding({"1": []}, "1", "1") is None
    assert semantics.resolve_binding({}, None, None) is None


def test_resolve_binding_coerces_non_string_values():
    bindings = [
        semantics.SemanticBinding("power", None, "off", "0"),
        semantics.SemanticBinding("power", None, "on", "1"),
    ]
    binding = semantics.resolve_binding({"1": bindings}, 1, 1)
    assert binding is bindings[1]


def test_resolve_binding_matches_zero_padded_device_value():
    """Conclave decodes power as ``0``/``1`` when semantics store ``00``/``01``."""
    bindings = [
        semantics.SemanticBinding("power", None, "off", "00", "category"),
        semantics.SemanticBinding("power", None, "on", "01", "category"),
    ]
    assert semantics.resolve_binding({"1": bindings}, "1", "1") is bindings[1]
    assert semantics.resolve_binding({"1": bindings}, "1", "0", "00") is bindings[0]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ({"color-rgb": {"r": 12, "g": 34, "b": 56}}, {"r": 12, "g": 34, "b": 56}),
    ],
)
def test_coerce_rest_state_value_preserves_rest_rgb_shape(value, expected):
    binding = semantics.SemanticBinding("color-rgb", None, "color-rgb", None)

    assert semantics.coerce_rest_state_value(binding, value) == {"color-rgb": expected}


@pytest.mark.parametrize(
    "value",
    [
        None,
        "not-json",
        "GG0000",
        "FF000",
        {"color-rgb": []},
        {"color-rgb": {"r": 1, "g": 2}},
        {"color-rgb": {"r": True, "g": 2, "b": 3}},
        {"color-rgb": {"r": 256, "g": 2, "b": 3}},
        {"r": 12, "g": 34, "b": 56},
    ],
)
def test_coerce_rest_state_value_rejects_malformed_rgb(value):
    binding = semantics.SemanticBinding("color-rgb", None, "color-rgb", None)

    assert semantics.coerce_rest_state_value(binding, value) is None


@pytest.mark.parametrize(
    ("wire_value", "expected"),
    [
        ("FF0000", {"r": 255, "g": 0, "b": 0}),
        ("000000", {"r": 0, "g": 0, "b": 0}),
        ("112233", {"r": 17, "g": 34, "b": 51}),
        ("abcdef", {"r": 171, "g": 205, "b": 239}),
        ("FFFFFF", {"r": 255, "g": 255, "b": 255}),
    ],
)
def test_coerce_rest_state_value_decodes_observed_conclave_hex_rgb(
    wire_value, expected
):
    binding = semantics.SemanticBinding("color-rgb", None, "color-rgb", None)

    assert semantics.coerce_rest_state_value(binding, wire_value, wire_value) == {
        "color-rgb": expected
    }


def test_resolve_binding_ignores_non_numeric_mismatch():
    bindings = [
        semantics.SemanticBinding("color-mode", None, "white", "white-hex"),
        semantics.SemanticBinding("color-mode", None, "color", "color-hex"),
    ]
    binding = semantics.resolve_binding({"5": bindings}, "5", "zz")
    assert binding is bindings[0]


@pytest.mark.parametrize(
    ("binding", "value", "data", "expected"),
    [
        (
            semantics.SemanticBinding("power", None, "on", "01", "category"),
            "1",
            "01",
            "on",
        ),
        (
            semantics.SemanticBinding("power", None, "off", "00", "category"),
            "0",
            "00",
            "off",
        ),
        (
            semantics.SemanticBinding("power", None, "on", "01", "category"),
            "1",
            None,
            "on",
        ),
        (
            semantics.SemanticBinding("color-mode", None, "white", "01", "category"),
            "01",
            None,
            "white",
        ),
        (
            semantics.SemanticBinding("color-mode", None, "white", "01", "category"),
            None,
            "01",
            "white",
        ),
        (
            semantics.SemanticBinding(
                "color-temperature", None, "3500K", "3500", "category"
            ),
            "3500",
            None,
            "3500K",
        ),
        (
            semantics.SemanticBinding(
                "color-temperature", None, "color-temperature", None, "numeric"
            ),
            "4000",
            "A00F",
            4000,
        ),
        (
            semantics.SemanticBinding(
                "brightness", None, "brightness", None, "numeric"
            ),
            "40",
            "28",
            40,
        ),
        (
            semantics.SemanticBinding(
                "humidity", "current", "current", None, "numeric"
            ),
            "53",
            None,
            53,
        ),
        (
            semantics.SemanticBinding(
                "humidity", "current", "current", None, "numeric"
            ),
            " 53 ",
            None,
            53,
        ),
        (
            semantics.SemanticBinding("wifi-rssi", None, None, None, "numeric"),
            "-70",
            None,
            -70,
        ),
        (
            semantics.SemanticBinding(
                "temperature", "current-temp", None, None, "numeric"
            ),
            "18.3",
            None,
            18.3,
        ),
        (
            semantics.SemanticBinding(
                "temperature", "current-temp", None, None, "numeric"
            ),
            "36.0",
            None,
            36,
        ),
        (
            semantics.SemanticBinding("humidity", "current", None, None, "numeric"),
            "n/a",
            None,
            "n/a",
        ),
        (
            semantics.SemanticBinding("humidity", "current", None, None, "numeric"),
            "",
            None,
            "",
        ),
        (
            semantics.SemanticBinding("humidity", "current", None, None, "numeric"),
            "nan",
            None,
            "nan",
        ),
        (
            semantics.SemanticBinding("humidity", "current", None, None, "numeric"),
            53,
            None,
            53,
        ),
        (
            semantics.SemanticBinding(
                "error-flag", "storage-error", None, None, "boolean"
            ),
            "0",
            None,
            False,
        ),
        (
            semantics.SemanticBinding(
                "error-flag", "storage-error", None, None, "boolean"
            ),
            "1",
            None,
            True,
        ),
        (
            semantics.SemanticBinding(
                "error-flag", "storage-error", None, None, "boolean"
            ),
            "false",
            None,
            False,
        ),
        (
            semantics.SemanticBinding(
                "error-flag", "storage-error", None, None, "boolean"
            ),
            " TRUE ",
            None,
            True,
        ),
        (
            semantics.SemanticBinding(
                "error-flag", "storage-error", None, None, "boolean"
            ),
            True,
            None,
            True,
        ),
        (
            semantics.SemanticBinding(
                "error-flag", "storage-error", None, None, "boolean"
            ),
            "maybe",
            None,
            "maybe",
        ),
        (
            semantics.SemanticBinding(
                "error-flag", "storage-error", None, None, "boolean"
            ),
            1,
            None,
            1,
        ),
        (
            semantics.SemanticBinding("power", None, "on", "01", "category"),
            "99",
            "ff",
            "99",
        ),
        (
            semantics.SemanticBinding("fan-speed", "fan-speed", None, None, "category"),
            "medium",
            None,
            "medium",
        ),
        (
            semantics.SemanticBinding("color-rgb", None, "color-rgb", None, "object"),
            "aabbcc",
            None,
            {"color-rgb": {"r": 170, "g": 187, "b": 204}},
        ),
    ],
)
def test_coerce_rest_state_value(binding, value, data, expected):
    assert semantics.coerce_rest_state_value(binding, value, data) == expected


def test_build_attribute_index_coerces_non_string_device_value():
    """deviceValues[].value occasionally comes back as int — coerce to str."""
    device = _device(
        [
            {
                "functionClass": "power",
                "values": [
                    {
                        "name": "on",
                        "deviceValues": [{"type": "attribute", "key": "1", "value": 1}],
                    },
                ],
            }
        ]
    )
    index = semantics.build_attribute_index(device)
    assert index["1"][0].device_value == "1"


_SEQ_BINDING = semantics.SemanticBinding(
    "color-sequence-v2", "custom-1", "color-sequence-v2", None, "object"
)
_SEQ_HEX = "008000010132003264020002FF000064000000000A0532000000"


def test_coerce_color_sequence_v2_decodes_hex():
    assert semantics.coerce_rest_state_value(_SEQ_BINDING, _SEQ_HEX, _SEQ_HEX) == {
        "color-sequence-v2": {
            "id": 0,
            "headerFlags": 128,
            "sequenceFlags": 2,
            "version": 1,
            "motionEffect": 1,
            "motionSpeed": 50,
            "brightnessEffect": 0,
            "brightnessSpeed": 50,
            "brightnessDepth": 100,
            "frameBuffer": {
                "flags": 0,
                "framebuffer": [
                    {
                        "r": 255,
                        "g": 0,
                        "b": 0,
                        "colorBrightness": 100,
                        "cct": 0,
                        "whiteBrightness": 0,
                    },
                    {
                        "r": 0,
                        "g": 10,
                        "b": 5,
                        "colorBrightness": 50,
                        "cct": 0,
                        "whiteBrightness": 0,
                    },
                ],
            },
        }
    }


def test_coerce_color_sequence_v2_falls_back_to_data():
    decoded = semantics.coerce_rest_state_value(_SEQ_BINDING, "nothex", _SEQ_HEX)
    assert decoded["color-sequence-v2"]["motionEffect"] == 1


@pytest.mark.parametrize(
    ("value", "data"),
    [
        ("nothex", None),
        ("0080", "0080"),
        (None, None),
        (12, None),
        ({"color-sequence-v2": "x"}, None),
        ({"other": {}}, None),
    ],
)
def test_coerce_color_sequence_v2_rejects(value, data):
    assert semantics.coerce_rest_state_value(_SEQ_BINDING, value, data) is None


def test_coerce_color_sequence_v2_passes_rest_shape_through():
    value = {"color-sequence-v2": {"motionEffect": 0}}
    assert semantics.coerce_rest_state_value(_SEQ_BINDING, value) is value
