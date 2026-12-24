"""Test LightController"""

import copy
from dataclasses import replace
import logging

import pytest

from aioafero.device import (
    AferoCapability,
    AferoDevice,
    AferoState,
    SplitDeviceId,
    merge_afero_states,
)
from aioafero.v1.controllers import event, light
from aioafero.v1.controllers.light import (
    features,
    process_color_temps,
    process_effects,
    state_matches_instance,
)
from aioafero.v1.models.features import EffectFeature
from aioafero.v1.models.light import Light, LightChannel
from aioafero.v1.models.resource import DeviceInformation, ResourceTypes
from tests.v1 import utils

a21_light = utils.create_devices_from_data("light-a21.json")[0]
zandra_light = utils.create_devices_from_data("fan-ZandraFan.json")[1]
dimmer_light = utils.create_devices_from_data("dimmer-HPDA1110NWBP.json")[0]
speed_light = utils.create_devices_from_data("light-with-speed.json")[2]
flushmount_light = utils.create_devices_from_data("light-flushmount.json")[0]

speaker_power_light = utils.create_devices_from_data("light-with-speaker.json")[0]
speaker_power_light_speaker_id = f"{speaker_power_light.id}-light-speaker-power"

trim_light = utils.create_devices_from_data("light-with-trim.json")[0]
trim_light_primary_id = f"{trim_light.id}-light-main"
trim_light_trim_id = f"{trim_light.id}-light-trim"

rgbcw_strip_light = utils.create_devices_from_data("rgbcw-led-strip.json")[0]
penrose_light = utils.create_devices_from_data("light-penrose.json")[0]


def _dual_channel_light(**kwargs) -> Light:
    """Minimal dual-channel light model for helper-level unit tests."""
    defaults = {
        "_id": flushmount_light.id,
        "available": True,
        "channels": {
            "color": LightChannel(brightness=1, on=True),
            "white": LightChannel(brightness=100, on=False),
        },
        "dimming": features.DimmingFeature(
            brightness=50,
            supported=[1, 100],
            function_class="brightness",
            function_instance="primary",
        ),
    }
    defaults.update(kwargs)
    return Light(**defaults)


def test_resolve_effect_value_is_order_independent():
    effects = {"preset": {"fade-3"}, "custom": {"rainbow"}}
    custom = AferoState(
        functionClass="color-sequence",
        functionInstance="custom",
        value="rainbow",
        lastUpdateTime=0,
    )
    preset = AferoState(
        functionClass="color-sequence",
        functionInstance="preset",
        value="custom",
        lastUpdateTime=0,
    )

    assert (
        light.resolve_effect_value(
            effects,
            {"custom": custom, "preset": preset},
        )
        == "rainbow"
    )
    assert light.resolve_effect_value(effects, {"preset": preset}) is None


def _trim_update_with_states(
    trim_dev: Light,
    *,
    main_power: str | None = None,
    main_brightness: int | None = None,
    main_color_rgb: dict | None = None,
    main_color_mode: str | None = None,
    main_color_temperature: int | None = None,
) -> AferoDevice:
    """Build an inbound AferoDevice update containing only main-zone states."""
    states: list[AferoState] = []
    if main_power is not None:
        states.append(
            AferoState(
                functionClass="power",
                value=main_power,
                lastUpdateTime=0,
                functionInstance="main",
            )
        )
    if main_brightness is not None:
        states.append(
            AferoState(
                functionClass="brightness",
                value=main_brightness,
                lastUpdateTime=0,
                functionInstance="main",
            )
        )
    if main_color_rgb is not None:
        states.append(
            AferoState(
                functionClass="color-rgb",
                value=main_color_rgb,
                lastUpdateTime=0,
                functionInstance="main",
            )
        )
    if main_color_mode is not None:
        states.append(
            AferoState(
                functionClass="color-mode",
                value=main_color_mode,
                lastUpdateTime=0,
                functionInstance="main",
            )
        )
    if main_color_temperature is not None:
        states.append(
            AferoState(
                functionClass="color-temperature",
                value=main_color_temperature,
                lastUpdateTime=0,
                functionInstance="main",
            )
        )
    return AferoDevice(
        id=trim_dev.id,
        device_id=trim_light.device_id,
        model=trim_light.model,
        device_class=ResourceTypes.LIGHT.value,
        default_name=trim_light.default_name,
        default_image=trim_light.default_image,
        friendly_name=trim_dev.device_information.name,
        split=SplitDeviceId(trim_light.id, "light", "trim"),
        states=states,
    )


@pytest.fixture
def mocked_controller(mocked_bridge, mocker):
    mocker.patch("time.time", return_value=12345)
    return mocked_bridge.lights


@pytest.mark.parametrize(
    ("device", "expected"),
    [
        # Dual-channel: no Switch clones for color/white (state on Light.channels)
        (
            flushmount_light,
            [],
        ),
        (
            rgbcw_strip_light,
            [],
        ),
        # trim split
        (
            trim_light,
            [
                ("main", ResourceTypes.LIGHT),
                ("trim", ResourceTypes.LIGHT),
            ],
        ),
        # No splits
        (a21_light, []),
        (zandra_light, []),
        (dimmer_light, []),
    ],
)
def test_get_split_instances(device, expected):
    assert light.get_split_instances(device) == expected


@pytest.mark.parametrize(
    ("device", "instance", "expected"),
    [
        # Pull out speaker power
        (
            speaker_power_light,
            "speaker-power",
            [
                AferoState(
                    functionClass="toggle",
                    value="off",
                    lastUpdateTime=0,
                    functionInstance="speaker-power",
                ),
                AferoState(
                    functionClass="available",
                    value=True,
                    lastUpdateTime=0,
                    functionInstance=None,
                ),
            ],
        ),
        # Trim Light - main
        (
            trim_light,
            "main",
            [
                AferoState(
                    functionClass="color-mode",
                    value="white",
                    lastUpdateTime=0,
                    functionInstance="main",
                ),
                AferoState(
                    functionClass="color-rgb",
                    value={"color-rgb": {"r": 255, "b": 0, "g": 51}},
                    lastUpdateTime=0,
                    functionInstance="main",
                ),
                AferoState(
                    functionClass="color-temperature",
                    value=3000,
                    lastUpdateTime=0,
                    functionInstance="main",
                ),
                AferoState(
                    functionClass="brightness",
                    value=100,
                    lastUpdateTime=0,
                    functionInstance="main",
                ),
                AferoState(
                    functionClass="power",
                    value="on",
                    lastUpdateTime=0,
                    functionInstance="main",
                ),
                AferoState(
                    functionClass="available",
                    value=False,
                    lastUpdateTime=0,
                    functionInstance=None,
                ),
            ],
        ),
        # Trim Light - trim
        (
            trim_light,
            "trim",
            [
                AferoState(
                    functionClass="color-mode",
                    value="white",
                    lastUpdateTime=0,
                    functionInstance="trim",
                ),
                AferoState(
                    functionClass="color-rgb",
                    value={"color-rgb": {"r": 255, "b": 0, "g": 255}},
                    lastUpdateTime=0,
                    functionInstance="trim",
                ),
                AferoState(
                    functionClass="brightness",
                    value=100,
                    lastUpdateTime=0,
                    functionInstance="trim",
                ),
                AferoState(
                    functionClass="power",
                    value="off",
                    lastUpdateTime=0,
                    functionInstance="trim",
                ),
                AferoState(
                    functionClass="available",
                    value=False,
                    lastUpdateTime=0,
                    functionInstance=None,
                ),
            ],
        ),
    ],
)
def test_get_valid_states(device, instance, expected):
    assert light.get_valid_states(device, instance) == expected


def test_is_dual_channel_rgb_fixture():
    """RGBCW strips and flushmounts expose color/white channels on one fixture."""
    assert light.is_dual_channel_rgb_fixture(flushmount_light)
    assert light.is_dual_channel_rgb_fixture(rgbcw_strip_light)
    assert not light.is_dual_channel_rgb_fixture(trim_light)
    assert not light.is_dual_channel_rgb_fixture(a21_light)


def test_is_dual_channel_rgb_fixture_from_functions_without_states():
    """Dual-channel detection must not depend on runtime state values."""
    dev = AferoDevice(
        id="strip",
        device_id="strip-dev",
        model="AL-TP-RGBCW-60",
        device_class="light",
        default_name="Strip",
        default_image="icon",
        friendly_name="Strip",
        functions=rgbcw_strip_light.functions,
        states=[],
    )
    assert light.is_dual_channel_rgb_fixture(dev)
    assert light.get_split_instances(dev) == []


def test_preferred_brightness_instance_dual_channel():
    """Dual-channel lights use primary brightness when present."""
    assert light.preferred_brightness_instance(rgbcw_strip_light) == "primary"
    assert light.preferred_brightness_instance(flushmount_light) == "primary"


def test_preferred_brightness_instance_fallbacks():
    """Without primary, prefer null instance then the last brightness zone."""
    none_instance_dev = AferoDevice(
        id="strip-none",
        device_id="strip-dev",
        model="m",
        device_class="light",
        default_name="n",
        default_image="i",
        friendly_name="f",
        states=[
            AferoState(functionClass="brightness", value=50, functionInstance="color"),
            AferoState(functionClass="brightness", value=50, functionInstance=None),
        ],
    )
    assert light.preferred_brightness_instance(none_instance_dev) is None

    last_zone_dev = AferoDevice(
        id="strip-last",
        device_id="strip-dev",
        model="m",
        device_class="light",
        default_name="n",
        default_image="i",
        friendly_name="f",
        states=[
            AferoState(functionClass="brightness", value=50, functionInstance="color"),
            AferoState(functionClass="brightness", value=50, functionInstance="white"),
        ],
    )
    assert light.preferred_brightness_instance(last_zone_dev) == "white"


def test_should_use_brightness_state_non_brightness():
    """Non-brightness rows are always eligible for model updates."""
    assert (
        light.should_use_brightness_state(
            flushmount_light,
            AferoState(functionClass="power", value="on"),
        )
        is True
    )


def test_should_use_brightness_state_dual_channel_only_primary():
    """Dual-channel fixtures only apply primary brightness to the dimming cache."""
    color_state = AferoState(
        functionClass="brightness", value=99, functionInstance="color"
    )
    primary_state = AferoState(
        functionClass="brightness", value=40, functionInstance="primary"
    )
    assert not light.should_use_brightness_state(flushmount_light, color_state)
    assert light.should_use_brightness_state(flushmount_light, primary_state)


def test_apply_brightness_state_update_dual_channel_channels():
    """Inbound color, white, and primary brightness update the light model."""
    cur_item = _dual_channel_light(
        dimming=features.DimmingFeature(
            function_class="brightness",
            brightness=50,
            supported=[1, 100],
            function_instance="color",
        )
    )
    updated: set[str] = set()
    light.apply_brightness_state_update(
        flushmount_light,
        cur_item,
        AferoState(functionClass="brightness", value=25, functionInstance="color"),
        updated,
    )
    light.apply_brightness_state_update(
        flushmount_light,
        cur_item,
        AferoState(functionClass="brightness", value=75, functionInstance="white"),
        updated,
    )
    light.apply_brightness_state_update(
        flushmount_light,
        cur_item,
        AferoState(functionClass="brightness", value=40, functionInstance="primary"),
        updated,
    )
    assert cur_item.channels["color"].brightness == 25
    assert cur_item.channels["white"].brightness == 75
    assert cur_item.dimming.brightness == 40
    assert cur_item.dimming.function_instance == "primary"
    assert updated == {"channels", "dimming"}


def test_apply_brightness_state_update_syncs_function_instance_without_brightness_change():
    """Primary brightness instance must update even when the level is unchanged."""
    cur_item = _dual_channel_light(
        dimming=features.DimmingFeature(
            function_class="brightness",
            brightness=40,
            supported=[1, 100],
            function_instance="color",
        )
    )
    updated: set[str] = set()
    light.apply_brightness_state_update(
        flushmount_light,
        cur_item,
        AferoState(functionClass="brightness", value=40, functionInstance="primary"),
        updated,
    )
    assert cur_item.dimming.brightness == 40
    assert cur_item.dimming.function_instance == "primary"
    assert updated == {"dimming"}


def test_apply_brightness_state_update_skips_non_preferred_dimming():
    """Color-channel brightness must not overwrite cached primary dimming."""
    cur_item = _dual_channel_light()
    updated: set[str] = set()
    light.apply_brightness_state_update(
        flushmount_light,
        cur_item,
        AferoState(functionClass="brightness", value=99, functionInstance="color"),
        updated,
    )
    assert cur_item.channels["color"].brightness == 99
    assert updated == {"channels"}
    assert cur_item.dimming.brightness == 50
    assert cur_item.dimming.function_instance == "primary"


def test_get_split_instances_skips_toggle_matching_light_zone():
    """Do not expose a switch when the zone is already a split light."""
    multi_zone = AferoDevice(
        id="multi",
        device_id="d",
        model="m",
        device_class="light",
        default_name="n",
        default_image="i",
        friendly_name="f",
        states=[
            AferoState(functionClass="brightness", value=50, functionInstance="main"),
            AferoState(functionClass="brightness", value=50, functionInstance="trim"),
            AferoState(functionClass="toggle", value="on", functionInstance="main"),
            AferoState(functionClass="toggle", value="on", functionInstance="speaker"),
        ],
    )
    splits = light.get_split_instances(multi_zone)
    assert splits == [
        ("main", ResourceTypes.LIGHT),
        ("speaker", ResourceTypes.SWITCH),
        ("trim", ResourceTypes.LIGHT),
    ]


def test_get_color_modes_for_device_fallback_without_instance_match():
    """Use the first color-mode function when the zone instance does not match."""
    split_dev = AferoDevice(
        id=trim_light_primary_id,
        device_id=trim_light.device_id,
        model=trim_light.model,
        device_class="light",
        default_name=trim_light.default_name,
        default_image=trim_light.default_image,
        friendly_name="main",
        split=SplitDeviceId(trim_light.id, "light", "main"),
        states=[],
        functions=[
            {
                "functionClass": "color-mode",
                "functionInstance": "other",
                "values": [{"name": "white"}, {"name": "color"}],
            }
        ],
    )
    assert light.get_color_modes_for_device(split_dev) == ["white", "color"]


@pytest.mark.parametrize(
    ("color_mode", "color", "temperature", "effect", "expected"),
    [
        (None, None, None, None, "primary"),
        ("color", None, None, None, "color"),
        ("white", None, None, None, "white"),
        ("sequence", None, None, None, "color"),
        (None, (1, 2, 3), None, None, "color"),
        (None, None, 3000, None, "white"),
        (None, None, None, "sleep", "color"),
    ],
)
def test_resolve_brightness_instance_dual_channel(
    color_mode, color, temperature, effect, expected
):
    """Dual-channel PUTs target the active color or white channel when appropriate."""
    cur_item = Light(
        _id=flushmount_light.id,
        available=True,
        channels={
            "color": LightChannel(brightness=1),
            "white": LightChannel(brightness=100),
        },
        dimming=features.DimmingFeature(
            function_class="brightness",
            brightness=50,
            supported=[1, 100],
            function_instance="primary",
        ),
    )
    assert (
        light.resolve_brightness_instance(
            cur_item,
            color_mode=color_mode,
            color=color,
            temperature=temperature,
            effect=effect,
        )
        == expected
    )


def test_resolve_brightness_instance_from_cached_white_mode():
    """Brightness-only PUTs follow cached white mode when no explicit mode is passed."""
    cur_item = Light(
        _id=flushmount_light.id,
        available=True,
        channels={
            "color": LightChannel(),
            "white": LightChannel(),
        },
        color_mode=features.ColorModeFeature(
            mode="white", function_class="color-mode", function_instance=None
        ),
        dimming=features.DimmingFeature(
            function_class="brightness",
            brightness=50,
            supported=[1, 100],
            function_instance="primary",
        ),
    )
    assert light.resolve_brightness_instance(cur_item) == "white"


def test_resolve_brightness_instance_from_cached_color_mode():
    """Brightness-only PUTs follow cached color mode when no explicit mode is passed."""
    cur_item = _dual_channel_light(
        color_mode=features.ColorModeFeature(
            mode="color", function_class="color-mode", function_instance=None
        )
    )
    assert light.resolve_brightness_instance(cur_item) == "color"


def test_resolve_brightness_instance_from_cached_sequence_mode():
    """Cached sequence mode routes brightness to the color channel."""
    cur_item = _dual_channel_light(
        color_mode=features.ColorModeFeature(
            mode="sequence", function_class="color-mode", function_instance=None
        )
    )
    assert light.resolve_brightness_instance(cur_item) == "color"


def test_resolve_brightness_instance_non_dual_channel():
    """Non-dual-channel lights keep their configured dimming instance."""
    cur_item = Light(
        _id=a21_light.id,
        available=True,
        dimming=features.DimmingFeature(
            function_class="brightness",
            brightness=50,
            supported=[1, 100],
            function_instance="main",
        ),
    )
    assert light.resolve_brightness_instance(cur_item) == "main"
    assert (
        light.resolve_brightness_instance(Light(_id=a21_light.id, available=True))
        is None
    )


def test_should_use_brightness_state_split_zone():
    """Split zones accept every brightness row for their clone model."""
    split_dev = AferoDevice(
        id=trim_light_primary_id,
        device_id=trim_light.device_id,
        model=trim_light.model,
        device_class="light",
        default_name=trim_light.default_name,
        default_image=trim_light.default_image,
        friendly_name="main",
        split=SplitDeviceId(trim_light.id, "light", "main"),
    )
    main_brightness = AferoState(
        functionClass="brightness", value=50, functionInstance="main"
    )
    assert light.should_use_brightness_state(split_dev, main_brightness)


def test_state_matches_instance_non_split():
    """Unsplit lights accept shared null-instance color states."""
    rgb_state = AferoState(
        functionClass="color-rgb",
        value={"color-rgb": {"r": 10, "g": 20, "b": 30}},
        functionInstance=None,
    )
    assert state_matches_instance(flushmount_light, rgb_state) is True


def test_state_belongs_to_light_instance():
    """Zone filtering keeps availability global and rejects shared controls."""
    zone_dev = AferoDevice(
        id="x",
        device_id="d",
        model="m",
        device_class="light",
        default_name="n",
        default_image="i",
        friendly_name="f",
    )
    available = AferoState(functionClass="available", value=True, functionInstance=None)
    primary = AferoState(
        functionClass="brightness", value=50, functionInstance="primary"
    )
    main = AferoState(functionClass="power", value="on", functionInstance="main")
    assert light.state_belongs_to_light_instance(zone_dev, available, "main")
    assert not light.state_belongs_to_light_instance(zone_dev, primary, "main")
    assert light.state_belongs_to_light_instance(zone_dev, main, "main")


def test_resolve_function_instance_split_zone():
    """Split resources derive their function instance from the synthetic id."""
    split_dev = AferoDevice(
        id=trim_light_trim_id,
        device_id=trim_light.device_id,
        model=trim_light.model,
        device_class="light",
        default_name=trim_light.default_name,
        default_image=trim_light.default_image,
        friendly_name="trim",
        split=SplitDeviceId(trim_light.id, "light", "trim"),
    )
    assert light.resolve_function_instance(split_dev) == "trim"


def test_resolve_function_instance_from_color_mode_state():
    """Single lights use the color-mode state's function instance when present."""
    assert light.resolve_function_instance(flushmount_light) is None


def test_resolve_function_instance_without_color_mode():
    """Return None when no color-mode state exists on an unsplit device."""
    bare_dev = AferoDevice(
        id="bare",
        device_id="d",
        model="m",
        device_class="light",
        default_name="n",
        default_image="i",
        friendly_name="f",
        states=[],
    )
    assert light.resolve_function_instance(bare_dev) is None


def test_get_color_modes_for_device_empty():
    """Return an empty list when the device exposes no color-mode functions."""
    bare_dev = AferoDevice(
        id="bare",
        device_id="d",
        model="m",
        device_class="light",
        default_name="n",
        default_image="i",
        friendly_name="f",
        functions=[],
    )
    assert light.get_color_modes_for_device(bare_dev) == []


def test_is_dual_channel_rgb_fixture_from_capabilities():
    """Dual-channel detection includes brightness capabilities without live states."""
    dev = AferoDevice(
        id="cap-strip",
        device_id="d",
        model="m",
        device_class="light",
        default_name="n",
        default_image="i",
        friendly_name="f",
        capabilities=[
            AferoCapability(
                functionClass="brightness",
                type="numeric",
                schedulable=True,
                functionInstance="color",
            ),
            AferoCapability(
                functionClass="brightness",
                type="numeric",
                schedulable=True,
                functionInstance="white",
            ),
        ],
    )
    assert light.is_dual_channel_rgb_fixture(dev)


def test_process_effects():
    """Build per-instance effect sets and drop the preset-only custom placeholder."""
    functions = [
        {
            "functionClass": "color-sequence",
            "functionInstance": "preset",
            "values": [{"name": "fade"}, {"name": "custom"}],
        },
        {
            "functionClass": "color-sequence",
            "functionInstance": "custom",
            "values": [{"name": "rainbow"}],
        },
    ]
    assert process_effects(functions) == {
        "preset": {"fade"},
        "custom": {"rainbow"},
    }


def test_rgbcw_fixture_is_not_split_into_lights():
    """RGBCW strips remain a single light with no Switch clones for channels."""
    multi_devs, remove_dev = light.light_callback(rgbcw_strip_light)
    assert remove_dev is False
    assert multi_devs == []


def test_light_callback_flushmount_combined():
    """Flushmount stays one light with no Switch clones for channels."""
    multi_devs, remove_dev = light.light_callback(flushmount_light)
    assert remove_dev is False
    assert multi_devs == []


def test_light_speaker():
    multi_devs, remove_dev = light.light_callback(speaker_power_light)
    assert remove_dev is False
    assert len(multi_devs) == 1
    assert multi_devs[0].id == speaker_power_light_speaker_id
    assert multi_devs[0].device_class == ResourceTypes.SWITCH.value
    assert len(multi_devs[0].states) == 2


def test_light_callback_globe_flood_pir_toggles():
    """Defiant PIR flood splits light-sensor / motion toggles, not the light."""
    flood = utils.create_devices_from_data("light-globe-flood-pir.json")[0]
    multi_devs, remove_dev = light.light_callback(flood)
    assert remove_dev is False
    assert {dev.id: dev.device_class for dev in multi_devs} == {
        f"{flood.id}-light-light-sensor-enabled": ResourceTypes.SWITCH.value,
        f"{flood.id}-light-motion-detection-enabled": ResourceTypes.SWITCH.value,
    }


def test_light_callback_none():
    multi_devs, remove_dev = light.light_callback(a21_light)
    assert remove_dev is False
    assert len(multi_devs) == 0


def test_light_trim_callback():
    multi_devs, remove_dev = light.light_callback(trim_light)
    assert remove_dev is True
    assert len(multi_devs) == 3
    assert multi_devs[0].id == trim_light_primary_id
    assert multi_devs[0].friendly_name == f"{trim_light.friendly_name} - main"
    assert len(multi_devs[0].states) == 6
    assert multi_devs[0].device_class == ResourceTypes.LIGHT.value
    assert multi_devs[1].id == trim_light_trim_id
    assert len(multi_devs[1].states) == 5
    assert multi_devs[1].friendly_name == f"{trim_light.friendly_name} - trim"
    assert multi_devs[1].device_class == ResourceTypes.LIGHT.value
    assert multi_devs[2].id == trim_light.id
    assert len(multi_devs[2].states) == 7
    assert multi_devs[2].device_class == "parent-device"


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (
            AferoState(
                functionClass="power",
                value="on",
                lastUpdateTime=0,
                functionInstance="trim",
            ),
            True,
        ),
        (
            AferoState(
                functionClass="power",
                value="off",
                lastUpdateTime=0,
                functionInstance="main",
            ),
            False,
        ),
        (
            AferoState(
                functionClass="power",
                value="on",
                lastUpdateTime=0,
                functionInstance="global",
            ),
            False,
        ),
        (
            AferoState(
                functionClass="available",
                value=True,
                lastUpdateTime=0,
                functionInstance=None,
            ),
            True,
        ),
    ],
)
def test_state_matches_instance_trim_zone(state, expected):
    """Inbound split updates must ignore other zones and global controls."""
    trim_device = AferoDevice(
        id=trim_light_trim_id,
        device_id=trim_light.device_id,
        model=trim_light.model,
        device_class="light",
        default_name=trim_light.default_name,
        default_image=trim_light.default_image,
        friendly_name="trim",
        split=SplitDeviceId(trim_light.id, "light", "trim"),
    )
    assert state_matches_instance(trim_device, state) is expected


@pytest.mark.asyncio
async def test_parent_cache_keeps_full_states_after_trim_split(mocked_bridge):
    """Parent metadevice cache must stay the full device, not the parent-device shell."""
    await mocked_bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-with-trim.json")
    )
    await mocked_bridge.async_block_until_done()
    parent = mocked_bridge.get_afero_device(trim_light.id)
    assert parent.device_class == "light"
    assert any(
        s.functionClass == "power" and s.functionInstance == "main"
        for s in parent.states
    )
    assert any(
        s.functionClass == "power" and s.functionInstance == "trim"
        for s in parent.states
    )


@pytest.mark.asyncio
async def test_split_children_exclude_parent_id_and_dedupe(mocked_bridge):
    """Parent children list must not include the parent id and must not grow on re-split."""
    await mocked_bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-with-trim.json")
    )
    await mocked_bridge.async_block_until_done()
    parent = mocked_bridge.get_afero_device(trim_light.id)
    assert trim_light.id not in parent.children
    assert trim_light_trim_id in parent.children
    assert trim_light_primary_id in parent.children
    children_after_first = list(parent.children)
    await mocked_bridge.events.split_devices([parent])
    assert parent.children == children_after_first


@pytest.mark.asyncio
async def test_split_devices_cache_split_clones(mocked_bridge):
    """Split children must be cached as filtered clones, not the parent device."""
    await mocked_bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-with-trim.json")
    )
    await mocked_bridge.async_block_until_done()
    trim_cached = mocked_bridge.get_afero_device(trim_light_trim_id)
    assert trim_cached.split_identifier == "light"
    assert trim_cached.id == trim_light_trim_id
    assert all(
        s.functionInstance in (None, "trim") or s.functionClass == "available"
        for s in trim_cached.states
        if s.functionClass
        in ("power", "brightness", "color-rgb", "color-mode", "color-temperature")
    )


@pytest.mark.asyncio
async def test_trim_split_initializes_without_color_temperature(mocked_controller):
    """Trim zone has white/RGB in API but no trim color-temperature (Hubspace Kelvin UI gap)."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-with-trim.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    trim_dev = mocked_controller[trim_light_trim_id]
    main_dev = mocked_controller[trim_light_primary_id]
    assert trim_dev.color_temperature is None
    assert main_dev.color_temperature is not None
    assert trim_dev.color_mode is not None
    assert "white" in (trim_dev.color_modes or [])


def test_get_color_modes_for_device_trim_vs_main():
    """Each split zone uses its own color-mode function definition."""
    trim_light = utils.create_devices_from_data("light-with-trim.json")[0]
    # Build split-shaped devices like light_callback does
    trim_afero = AferoDevice(
        id=trim_light_trim_id,
        device_id=trim_light.device_id,
        model=trim_light.model,
        device_class="light",
        default_name=trim_light.default_name,
        default_image=trim_light.default_image,
        friendly_name="trim",
        split=SplitDeviceId(trim_light.id, "light", "trim"),
        states=light.get_valid_states(trim_light, "trim"),
        functions=trim_light.functions,
    )
    main_afero = AferoDevice(
        id=trim_light_primary_id,
        device_id=trim_light.device_id,
        model=trim_light.model,
        device_class="light",
        default_name=trim_light.default_name,
        default_image=trim_light.default_image,
        friendly_name="main",
        split=SplitDeviceId(trim_light.id, "light", "main"),
        states=light.get_valid_states(trim_light, "main"),
        functions=trim_light.functions,
    )
    trim_modes = light.get_color_modes_for_device(trim_afero)
    main_modes = light.get_color_modes_for_device(main_afero)
    assert trim_modes == ["sequence", "white", "color"]
    assert main_modes == ["circadian-rhythm", "sequence", "white", "color"]
    assert "circadian-rhythm" not in trim_modes


def test_get_color_mode_hints_for_device_penrose():
    """Penrose exposes night-light with the no-brightness category hint."""
    modes = light.get_color_modes_for_device(penrose_light)
    hints = light.get_color_mode_hints_for_device(penrose_light)
    assert "night-light" in modes
    assert hints == {"night-light": ["no-brightness"]}


def test_merge_afero_states_preserves_other_instances():
    """Partial API payloads must not drop other functionInstance rows."""
    existing = [
        AferoState(functionClass="power", value="on", functionInstance="main"),
        AferoState(functionClass="power", value="off", functionInstance="trim"),
    ]
    incoming = [
        AferoState(functionClass="power", value="off", functionInstance="main"),
    ]
    merged = merge_afero_states(existing, incoming)
    by_key = {(s.functionClass, s.functionInstance): s.value for s in merged}
    assert by_key[("power", "main")] == "off"
    assert by_key[("power", "trim")] == "off"


@pytest.mark.asyncio
async def test_generate_update_dev_merges_partial_trim_states(mocked_controller):
    """PUT response subsets must merge into the parent cache."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-with-trim.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    parent = mocked_controller._bridge.get_afero_device(trim_light.id)
    assert any(
        s.functionClass == "power" and s.functionInstance == "trim"
        for s in parent.states
    )
    mocked_controller.generate_update_dev(
        trim_light.id,
        [
            AferoState(
                functionClass="power",
                value="off",
                lastUpdateTime=0,
                functionInstance="main",
            )
        ],
    )
    assert any(
        s.functionClass == "power" and s.functionInstance == "trim"
        for s in parent.states
    )


@pytest.mark.asyncio
async def test_initialize_a21(mocked_controller):
    await mocked_controller.initialize_elem(a21_light)
    assert len(mocked_controller.items) == 1
    dev = mocked_controller.items[0]
    assert dev.id == "dd883754-e9f2-4c48-b755-09bf6ce776be"
    assert dev.on == features.OnFeature(
        function_class="power", function_instance=None, on=True
    )
    assert dev.color == features.ColorFeature(
        function_class="color-rgb",
        function_instance=None,
        red=232,
        green=255,
        blue=30,
    )
    assert dev.color_mode == features.ColorModeFeature(
        function_class="color-mode", function_instance=None, mode="white"
    )
    assert dev.color_temperature == features.ColorTemperatureFeature(
        function_class="color-temperature",
        function_instance=None,
        temperature=4000,
        supported=[
            2200,
            2300,
            2400,
            2500,
            2600,
            2700,
            2800,
            2900,
            3000,
            3100,
            3200,
            3300,
            3400,
            3500,
            3600,
            3700,
            3800,
            3900,
            4000,
            4100,
            4200,
            4300,
            4400,
            4500,
            4600,
            4700,
            4800,
            4900,
            5000,
            5100,
            5200,
            5300,
            5400,
            5500,
            5600,
            5700,
            5800,
            5900,
            6000,
            6100,
            6200,
            6300,
            6400,
            6500,
        ],
        prefix="",
    )
    assert dev.dimming == features.DimmingFeature(
        function_class="brightness",
        function_instance=None,
        brightness=50,
        supported=[
            1,
            2,
            3,
            4,
            5,
            6,
            7,
            8,
            9,
            10,
            11,
            12,
            13,
            14,
            15,
            16,
            17,
            18,
            19,
            20,
            21,
            22,
            23,
            24,
            25,
            26,
            27,
            28,
            29,
            30,
            31,
            32,
            33,
            34,
            35,
            36,
            37,
            38,
            39,
            40,
            41,
            42,
            43,
            44,
            45,
            46,
            47,
            48,
            49,
            50,
            51,
            52,
            53,
            54,
            55,
            56,
            57,
            58,
            59,
            60,
            61,
            62,
            63,
            64,
            65,
            66,
            67,
            68,
            69,
            70,
            71,
            72,
            73,
            74,
            75,
            76,
            77,
            78,
            79,
            80,
            81,
            82,
            83,
            84,
            85,
            86,
            87,
            88,
            89,
            90,
            91,
            92,
            93,
            94,
            95,
            96,
            97,
            98,
            99,
            100,
        ],
    )
    assert dev.effect == features.EffectFeature(
        function_class="color-sequence",
        function_instance="preset",
        effect="getting-ready",
        effects={
            "preset": {"jump-3", "fade-3", "fade-7", "jump-7", "flash"},
            "custom": {
                "dinner-party",
                "wake-up",
                "focus",
                "sleep",
                "valentines-day",
                "rainbow",
                "getting-ready",
                "christmas",
                "july-4th",
                "chill",
                "nightlight",
                "moonlight",
                "clarity",
            },
        },
    )


@pytest.mark.asyncio
async def test_initialize_zandra(mocked_controller):
    await mocked_controller.initialize_elem(zandra_light)
    assert len(mocked_controller.items) == 1
    dev = mocked_controller.items[0]
    assert dev.id == "3a0c5015-c19d-417f-8e08-e71cd5bc221b"
    assert dev.on == features.OnFeature(
        function_class="power", function_instance="light-power", on=True
    )
    assert dev.color is None
    assert dev.color_mode is None
    assert dev.color_temperature == features.ColorTemperatureFeature(
        function_class="color-temperature",
        function_instance=None,
        temperature=3000,
        supported=[2700, 3000, 3500, 4000, 5000, 6500],
        prefix="K",
    )


@pytest.mark.asyncio
async def test_initialize_dimmer(mocked_controller):
    await mocked_controller.initialize_elem(dimmer_light)
    assert len(mocked_controller.items) == 1
    dev = mocked_controller.items[0]
    assert dev.id == "ebda9f3b-05bc-4764-a9f7-e2d52f707130"
    assert dev.on == features.OnFeature(
        function_class="power", function_instance="gang-1", on=False
    )


@pytest.mark.asyncio
async def test_initialize_with_speed(mocked_controller):
    await mocked_controller.initialize_elem(speed_light)
    assert len(mocked_controller.items) == 1
    dev = mocked_controller.items[0]
    assert dev.id == "a2d36de5-8b91-411a-907a-ecb665422d00"
    assert dev.numbers == {
        ("speed", "color-sequence"): features.NumbersFeature(
            function_class="speed",
            function_instance="color-sequence",
            value=-10,
            min=-10,
            max=10,
            step=1,
            unit="speed",
            name="Effect Speed",
        )
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "afero_dev",
    [
        (a21_light),
        (zandra_light),
        (dimmer_light),
    ],
)
async def test_turn_on(afero_dev, mocked_controller, mocker):
    bridge = mocked_controller._bridge
    await bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(afero_dev)]
    )
    await bridge.async_block_until_done()
    await mocked_controller.initialize_elem(afero_dev)
    dev = mocked_controller.items[0]
    dev.on.on = False
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.turn_on(afero_dev.id)
    await bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        afero_dev.id,
        [
            {
                "functionClass": "power",
                "functionInstance": dev.on.function_instance,
                "value": "on",
                "lastUpdateTime": mocker.ANY,
            }
        ],
    )
    assert dev.is_on


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "afero_dev",
    [
        (a21_light),
        (zandra_light),
        (dimmer_light),
    ],
)
async def test_turn_off(afero_dev, mocked_controller, mocker):
    bridge = mocked_controller._bridge
    await bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(afero_dev)]
    )
    await bridge.async_block_until_done()
    dev = mocked_controller.items[0]
    dev.on.on = True
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.turn_off(afero_dev.id)
    await bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        afero_dev.id,
        [
            {
                "functionClass": "power",
                "functionInstance": dev.on.function_instance,
                "value": "off",
                "lastUpdateTime": mocker.ANY,
            }
        ],
    )
    assert not dev.is_on


@pytest.mark.asyncio
async def test_set_color_temperature(mocked_controller, mocker):
    bridge = mocked_controller._bridge
    await bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(a21_light)]
    )
    await bridge.async_block_until_done()
    assert len(mocked_controller.items) == 1
    dev = mocked_controller.items[0]
    dev.on.on = False
    dev.color_temperature.temperature = 2700
    dev.color_mode.mode = "color"
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_color_temperature(a21_light.id, 3475)
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        a21_light.id,
        [
            {
                "functionClass": "power",
                "functionInstance": None,
                "value": "on",
                "lastUpdateTime": mocker.ANY,
            },
            {
                "functionClass": "color-mode",
                "functionInstance": None,
                "value": "white",
                "lastUpdateTime": mocker.ANY,
            },
            {
                "functionClass": "color-temperature",
                "functionInstance": None,
                "value": "3500",
                "lastUpdateTime": mocker.ANY,
            },
        ],
    )
    assert dev.is_on
    assert dev.color_mode.mode == "white"
    assert dev.color_temperature.temperature == 3500


@pytest.mark.asyncio
async def test_set_state_temperature_defaults_color_mode_white(
    mocked_controller, mocker
):
    """CCT updates without an explicit color_mode must still send color-mode white."""
    await mocked_controller._bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(a21_light)]
    )
    await mocked_controller._bridge.async_block_until_done()
    dev = mocked_controller[a21_light.id]
    dev.color_mode.mode = "color"
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_state(a21_light.id, on=True, temperature=3475)
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        a21_light.id,
        [
            {
                "functionClass": "color-mode",
                "functionInstance": None,
                "value": "white",
                "lastUpdateTime": mocker.ANY,
            },
            {
                "functionClass": "color-temperature",
                "functionInstance": None,
                "value": "3500",
                "lastUpdateTime": mocker.ANY,
            },
        ],
    )


@pytest.mark.asyncio
async def test_set_brightness(mocked_controller, mocker):
    bridge = mocked_controller._bridge
    await bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(a21_light)]
    )
    await bridge.async_block_until_done()
    assert len(mocked_controller.items) == 1
    dev = mocked_controller.items[0]
    dev.on.on = False
    dev.dimming.brightness = 50
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_brightness(a21_light.id, 60)
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        a21_light.id,
        [
            {
                "functionClass": "power",
                "functionInstance": None,
                "value": "on",
                "lastUpdateTime": mocker.ANY,
            },
            {
                "functionClass": "brightness",
                "functionInstance": None,
                "value": 60,
                "lastUpdateTime": mocker.ANY,
            },
        ],
    )
    assert dev.is_on
    assert dev.dimming.brightness == 60


@pytest.mark.asyncio
async def test_initialize_dual_channel_tracks_channel_brightness(mocked_controller):
    """Combined dual-channel lights cache per-channel brightness on Light.channels."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("rgbcw-led-strip.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    dev = mocked_controller[rgbcw_strip_light.id]
    assert dev.is_dual_channel
    assert "color" in dev.channels
    assert "white" in dev.channels
    assert ("brightness", "color") not in dev.numbers
    assert ("brightness", "white") not in dev.numbers
    assert (
        f"{rgbcw_strip_light.id}-light-color" not in mocked_controller._bridge.switches
    )
    assert (
        f"{rgbcw_strip_light.id}-light-white" not in mocked_controller._bridge.switches
    )


@pytest.mark.asyncio
async def test_initialize_flushmount_combined(mocked_controller):
    """Flushmount stays one light with channels (no Switch clones)."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-flushmount.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    assert flushmount_light.id in mocked_controller._items
    assert f"{flushmount_light.id}-light-color" not in mocked_controller._items
    assert f"{flushmount_light.id}-light-white" not in mocked_controller._items
    dev = mocked_controller[flushmount_light.id]
    assert dev.is_dual_channel
    assert dev.supports_color
    assert dev.supports_color_temperature
    assert ("brightness", "color") not in dev.numbers
    assert ("brightness", "white") not in dev.numbers
    assert dev.channel_on("color") is not None
    assert (
        f"{flushmount_light.id}-light-color" not in mocked_controller._bridge.switches
    )
    assert (
        f"{flushmount_light.id}-light-white" not in mocked_controller._bridge.switches
    )


def test_resolve_color_mode_when_other_channel_on():
    """Exclusive color/white becomes mixed when the other channel is on."""
    cur_item = _dual_channel_light(
        color_modes=["color", "white", "mixed", "sequence"],
        channels={
            "color": LightChannel(brightness=1, on=True),
            "white": LightChannel(brightness=100, on=True),
        },
    )
    assert light.resolve_color_mode(cur_item, "color") == "mixed"
    assert light.resolve_color_mode(cur_item, "white") == "mixed"
    assert light.resolve_color_mode(cur_item, "sequence") == "sequence"


def test_resolve_color_mode_keeps_exclusive_when_other_off():
    """Exclusive modes stay exclusive when the other channel is off."""
    color_only = _dual_channel_light(
        color_modes=["color", "white", "mixed"],
        channels={
            "color": LightChannel(brightness=1, on=True),
            "white": LightChannel(brightness=100, on=False),
        },
    )
    assert light.resolve_color_mode(color_only, "color") == "color"
    white_only = _dual_channel_light(
        color_modes=["color", "white", "mixed"],
        channels={
            "color": LightChannel(brightness=1, on=False),
            "white": LightChannel(brightness=100, on=True),
        },
    )
    assert light.resolve_color_mode(white_only, "white") == "white"


def test_resolve_color_mode_ignores_unknown_other_channel():
    """None channel-on does not force mixed (unknown is not treated as on)."""
    cur_item = _dual_channel_light(
        color_modes=["color", "white", "mixed"],
        channels={
            "color": LightChannel(brightness=1, on=True),
            "white": LightChannel(brightness=100, on=None),
        },
    )
    assert light.resolve_color_mode(cur_item, "color") == "color"


@pytest.mark.asyncio
async def test_set_color_mode_keeps_exclusive_when_other_channel_off(
    mocked_controller, mocker
):
    """Combined flushmount stays exclusive when the white channel is off."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-flushmount.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    dev = mocked_controller[flushmount_light.id]
    if "white" in dev.channels:
        dev.channels["white"].on = False
    dev.color_mode.mode = "white"
    resp = mocker.AsyncMock()
    resp.status = 200
    json_resp = mocker.AsyncMock()
    json_resp.return_value = {"metadeviceId": flushmount_light.id, "values": []}
    resp.json = json_resp
    update_afero_api = mocker.patch.object(
        mocked_controller, "update_afero_api", return_value=resp
    )
    await mocked_controller.set_state(
        flushmount_light.id,
        on=True,
        color=(10, 20, 30),
        color_mode="color",
    )
    await mocked_controller._bridge.async_block_until_done()
    sent_states = update_afero_api.call_args[0][1]
    by_class = {state["functionClass"]: state for state in sent_states}
    assert by_class["color-mode"]["value"] == "color"
    assert by_class["color-rgb"]["functionInstance"] is None


@pytest.mark.asyncio
async def test_set_rgb(mocked_controller, mocker):
    bridge = mocked_controller._bridge
    await bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(a21_light)]
    )
    await bridge.async_block_until_done()
    assert len(mocked_controller.items) == 1
    dev = mocked_controller.items[0]
    dev.on.on = False
    dev.color_mode.mode = "white"
    dev.color.red = 100
    dev.color.green = 100
    dev.color.blue = 100
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_rgb(a21_light.id, 0, 20, 40)
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        a21_light.id,
        [
            {
                "functionClass": "power",
                "functionInstance": None,
                "value": "on",
                "lastUpdateTime": mocker.ANY,
            },
            {
                "functionClass": "color-rgb",
                "functionInstance": None,
                "value": {"color-rgb": {"r": 0, "g": 20, "b": 40}},
                "lastUpdateTime": mocker.ANY,
            },
            {
                "functionClass": "color-mode",
                "functionInstance": None,
                "value": "color",
                "lastUpdateTime": mocker.ANY,
            },
        ],
    )
    assert dev.is_on
    assert dev.color_mode.mode == "color"
    assert dev.color.red == 0
    assert dev.color.green == 20
    assert dev.color.blue == 40


@pytest.mark.asyncio
async def test_set_rgb_trim(mocked_controller, mocker):
    """Trim split lights must target the trim functionInstance, not main."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-with-trim.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    trim_dev = mocked_controller[trim_light_trim_id]
    trim_dev.on.on = False
    trim_dev.color_mode.mode = "white"
    trim_dev.color.red = 100
    trim_dev.color.green = 100
    trim_dev.color.blue = 100
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_rgb(trim_light_trim_id, 10, 20, 30)
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        trim_light.id,
        [
            {
                "functionClass": "power",
                "functionInstance": "trim",
                "value": "on",
                "lastUpdateTime": mocker.ANY,
            },
            {
                "functionClass": "color-rgb",
                "functionInstance": "trim",
                "value": {"color-rgb": {"r": 10, "g": 20, "b": 30}},
                "lastUpdateTime": mocker.ANY,
            },
            {
                "functionClass": "color-mode",
                "functionInstance": "trim",
                "value": "color",
                "lastUpdateTime": mocker.ANY,
            },
        ],
    )


@pytest.mark.asyncio
async def test_initialize_rgbcw_single_light_supports_rgb(mocked_controller):
    """RGBCW strips stay one light with shared color functions."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("rgbcw-led-strip.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    assert len(mocked_controller._bridge.lights._items) == 1
    dev = mocked_controller[rgbcw_strip_light.id]
    assert dev.supports_color
    assert dev.supports_color_temperature
    assert dev.color_mode is not None
    assert dev.dimming.function_instance == "primary"


@pytest.mark.asyncio
async def test_set_rgb_rgbcw_single_light(mocked_controller, mocker):
    """RGBCW strip color updates use shared null-instance color functions."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("rgbcw-led-strip.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    dev = mocked_controller[rgbcw_strip_light.id]
    dev.on.on = False
    dev.color_mode.mode = "white"
    if "white" in dev.channels:
        dev.channels["white"].on = False
    resp = mocker.AsyncMock()
    resp.status = 200
    json_resp = mocker.AsyncMock()
    json_resp.return_value = {"metadeviceId": rgbcw_strip_light.id, "values": []}
    resp.json = json_resp
    update_afero_api = mocker.patch.object(
        mocked_controller, "update_afero_api", return_value=resp
    )
    await mocked_controller.set_rgb(rgbcw_strip_light.id, 12, 34, 56)
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api.assert_called_once()
    assert update_afero_api.call_args[0][0] == rgbcw_strip_light.id
    sent_states = update_afero_api.call_args[0][1]
    instances = {
        state["functionClass"]: state["functionInstance"] for state in sent_states
    }
    assert instances["power"] == "primary"
    assert instances["color-rgb"] is None
    assert instances["color-mode"] is None
    by_class = {state["functionClass"]: state for state in sent_states}
    assert by_class["color-mode"]["value"] == "color"


@pytest.mark.asyncio
async def test_set_rgb_uses_mixed_when_white_channel_on(mocked_controller, mocker):
    """Flushmount RGB updates use mixed when the white channel is already on."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-flushmount.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    dev = mocked_controller[flushmount_light.id]
    if "white" in dev.channels:
        dev.channels["white"].on = True
    resp = mocker.AsyncMock()
    resp.status = 200
    json_resp = mocker.AsyncMock()
    json_resp.return_value = {"metadeviceId": flushmount_light.id, "values": []}
    resp.json = json_resp
    update_afero_api = mocker.patch.object(
        mocked_controller, "update_afero_api", return_value=resp
    )
    await mocked_controller.set_state(
        flushmount_light.id,
        on=True,
        color=(10, 20, 30),
        color_mode="color",
        brightness=40,
    )
    await mocked_controller._bridge.async_block_until_done()
    sent_states = update_afero_api.call_args[0][1]
    by_class = {state["functionClass"]: state for state in sent_states}
    assert by_class["color-mode"]["value"] == "mixed"
    assert by_class["brightness"]["functionInstance"] == "color"
    assert by_class["color-rgb"]["functionInstance"] is None


@pytest.mark.asyncio
async def test_set_state_channel_toggle_and_brightness(mocked_controller, mocker):
    """channel= toggles the channel and routes brightness to that instance."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-flushmount.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    # Color starts off so the toggle PUT is not duplicate-suppressed; white already
    # on so exclusive color-mode upgrades to mixed and is PUTted.
    mocked_controller[flushmount_light.id].channels["color"].on = False
    mocked_controller[flushmount_light.id].channels["white"].on = True
    resp = mocker.AsyncMock()
    resp.status = 200
    json_resp = mocker.AsyncMock()
    json_resp.return_value = {"metadeviceId": flushmount_light.id, "values": []}
    resp.json = json_resp
    update_afero_api = mocker.patch.object(
        mocked_controller, "update_afero_api", return_value=resp
    )
    await mocked_controller.set_state(
        flushmount_light.id,
        on=True,
        brightness=40,
        channel="color",
    )
    await mocked_controller._bridge.async_block_until_done()
    sent_states = update_afero_api.call_args[0][1]
    by_class = {state["functionClass"]: state for state in sent_states}
    assert by_class["toggle"]["functionInstance"] == "color"
    assert by_class["toggle"]["value"] == "on"
    assert by_class["brightness"]["functionInstance"] == "color"
    assert by_class["brightness"]["value"] == 40
    assert by_class["color-mode"]["value"] == "mixed"


@pytest.mark.asyncio
async def test_set_state_channel_off_moves_color_mode_to_remaining(
    mocked_controller, mocker
):
    """Turning a channel off PUTs exclusive mode for the channel that remains on."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("rgbcw-led-strip.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    dev = mocked_controller[rgbcw_strip_light.id]
    dev.channels["color"].on = True
    dev.channels["white"].on = True
    dev.color_mode.mode = "mixed"
    resp = mocker.AsyncMock()
    resp.status = 200
    json_resp = mocker.AsyncMock()
    json_resp.return_value = {"metadeviceId": rgbcw_strip_light.id, "values": []}
    resp.json = json_resp
    update_afero_api = mocker.patch.object(
        mocked_controller, "update_afero_api", return_value=resp
    )
    await mocked_controller.set_state(
        rgbcw_strip_light.id,
        on=False,
        channel="color",
    )
    await mocked_controller._bridge.async_block_until_done()
    sent_states = update_afero_api.call_args[0][1]
    by_class = {state["functionClass"]: state for state in sent_states}
    assert by_class["toggle"]["functionInstance"] == "color"
    assert by_class["toggle"]["value"] == "off"
    assert by_class["color-mode"]["value"] == "white"


@pytest.mark.asyncio
async def test_set_state_channel_off_leaves_mode_when_nothing_remains(
    mocked_controller, mocker
):
    """Turning off the last active channel does not force a color-mode PUT."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("rgbcw-led-strip.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    dev = mocked_controller[rgbcw_strip_light.id]
    dev.channels["color"].on = True
    dev.channels["white"].on = False
    dev.color_mode.mode = "color"
    resp = mocker.AsyncMock()
    resp.status = 200
    json_resp = mocker.AsyncMock()
    json_resp.return_value = {"metadeviceId": rgbcw_strip_light.id, "values": []}
    resp.json = json_resp
    update_afero_api = mocker.patch.object(
        mocked_controller, "update_afero_api", return_value=resp
    )
    await mocked_controller.set_state(
        rgbcw_strip_light.id,
        on=False,
        channel="color",
    )
    await mocked_controller._bridge.async_block_until_done()
    sent_states = update_afero_api.call_args[0][1]
    classes = {state["functionClass"] for state in sent_states}
    assert "toggle" in classes
    assert "color-mode" not in classes


def test_color_mode_after_channel_off():
    """Helper picks exclusive remaining mode without treating the off channel as on."""
    both_on = _dual_channel_light(
        color_modes=["color", "white", "mixed"],
        channels={
            "color": LightChannel(brightness=100, on=True),
            "white": LightChannel(brightness=50, on=True),
        },
    )
    assert light.color_mode_after_channel_off(both_on, "color") == "white"
    assert light.color_mode_after_channel_off(both_on, "white") == "color"
    color_only = _dual_channel_light(
        color_modes=["color", "white", "mixed"],
        channels={
            "color": LightChannel(brightness=100, on=True),
            "white": LightChannel(brightness=50, on=False),
        },
    )
    assert light.color_mode_after_channel_off(color_only, "color") is None
    # More than one channel still on → mixed when supported.
    multi_on = _dual_channel_light(
        color_modes=["color", "white", "mixed"],
        channels={
            "color": LightChannel(brightness=100, on=True),
            "white": LightChannel(brightness=50, on=True),
            "accent": LightChannel(brightness=25, on=True),
        },
    )
    assert light.color_mode_after_channel_off(multi_on, "accent") == "mixed"
    no_mixed = _dual_channel_light(
        color_modes=["color", "white"],
        channels={
            "color": LightChannel(brightness=100, on=True),
            "white": LightChannel(brightness=50, on=True),
            "accent": LightChannel(brightness=25, on=True),
        },
    )
    assert light.color_mode_after_channel_off(no_mixed, "accent") is None


@pytest.mark.asyncio
async def test_set_state_unknown_channel_does_not_toggle_primary(
    mocked_controller, mocker
):
    """Unknown channel is ignored instead of falling through to primary power."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-flushmount.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    resp = mocker.AsyncMock()
    resp.status = 200
    json_resp = mocker.AsyncMock()
    json_resp.return_value = {"metadeviceId": flushmount_light.id, "values": []}
    resp.json = json_resp
    update_afero_api = mocker.patch.object(
        mocked_controller, "update_afero_api", return_value=resp
    )
    await mocked_controller.set_state(
        flushmount_light.id,
        on=False,
        channel="not-a-channel",
    )
    await mocked_controller._bridge.async_block_until_done()
    # No API write when the only requested change was an invalid channel on=.
    assert update_afero_api.call_count == 0 or not update_afero_api.call_args[0][1]


@pytest.mark.asyncio
async def test_set_state_skips_unchanged_channel_toggle(
    mocked_controller, mocker, caplog
):
    """Channel on= matching channels cache is suppressed by dataclass_to_afero."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("rgbcw-led-strip.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    dev = mocked_controller[rgbcw_strip_light.id]
    dev.channels["color"].on = True
    dev.channels["white"].on = False
    dev.color_mode.mode = "color"
    resp = mocker.AsyncMock()
    resp.status = 200
    json_resp = mocker.AsyncMock()
    json_resp.return_value = {"metadeviceId": rgbcw_strip_light.id, "values": []}
    resp.json = json_resp
    update_afero_api = mocker.patch.object(
        mocked_controller, "update_afero_api", return_value=resp
    )
    with caplog.at_level("DEBUG"):
        await mocked_controller.set_state(
            rgbcw_strip_light.id,
            on=True,
            channel="color",
        )
        await mocked_controller._bridge.async_block_until_done()
    assert update_afero_api.call_count == 0
    assert "No states to send. Skipping" in caplog.text


@pytest.mark.asyncio
async def test_set_state_skips_unchanged_channel_brightness(
    mocked_controller, mocker, caplog
):
    """Channel brightness matching channels cache is suppressed."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("rgbcw-led-strip.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    dev = mocked_controller[rgbcw_strip_light.id]
    dev.channels["color"].on = True
    dev.channels["color"].brightness = 40
    dev.channels["white"].on = False
    dev.color_mode.mode = "color"
    resp = mocker.AsyncMock()
    resp.status = 200
    json_resp = mocker.AsyncMock()
    json_resp.return_value = {"metadeviceId": rgbcw_strip_light.id, "values": []}
    resp.json = json_resp
    update_afero_api = mocker.patch.object(
        mocked_controller, "update_afero_api", return_value=resp
    )
    with caplog.at_level("DEBUG"):
        await mocked_controller.set_state(
            rgbcw_strip_light.id,
            brightness=40,
            channel="color",
        )
        await mocked_controller._bridge.async_block_until_done()
    assert update_afero_api.call_count == 0
    assert "No states to send. Skipping" in caplog.text


@pytest.mark.asyncio
async def test_update_elem_channel_toggle(mocked_controller):
    """Inbound color/white toggles update Light.channels.on."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-flushmount.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    dev = mocked_controller[flushmount_light.id]
    update = utils.create_devices_from_data("light-flushmount.json")[0]
    utils.modify_state(
        update,
        AferoState(functionClass="toggle", functionInstance="white", value="on"),
    )
    await mocked_controller.update_elem(update)
    assert dev.channels["white"].on is True


@pytest.mark.asyncio
async def test_set_channel_brightness_via_channel_kwarg(mocked_controller, mocker):
    """Brightness with channel= targets that channel's brightness instance."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("rgbcw-led-strip.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    resp = mocker.AsyncMock()
    resp.status = 200
    json_resp = mocker.AsyncMock()
    json_resp.return_value = {"metadeviceId": rgbcw_strip_light.id, "values": []}
    resp.json = json_resp
    update_afero_api = mocker.patch.object(
        mocked_controller, "update_afero_api", return_value=resp
    )
    await mocked_controller.set_state(
        rgbcw_strip_light.id,
        brightness=55,
        channel="white",
    )
    await mocked_controller._bridge.async_block_until_done()
    sent_states = update_afero_api.call_args[0][1]
    brightness = next(s for s in sent_states if s["functionClass"] == "brightness")
    assert brightness["functionInstance"] == "white"
    assert brightness["value"] == 55


@pytest.mark.asyncio
async def test_set_brightness_trim(mocked_controller, mocker):
    """Trim split brightness updates must target the trim functionInstance."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-with-trim.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    trim_dev = mocked_controller[trim_light_trim_id]
    trim_dev.on.on = False
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_brightness(trim_light_trim_id, 42)
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        trim_light.id,
        [
            {
                "functionClass": "power",
                "functionInstance": "trim",
                "value": "on",
                "lastUpdateTime": mocker.ANY,
            },
            {
                "functionClass": "brightness",
                "functionInstance": "trim",
                "value": 42,
                "lastUpdateTime": mocker.ANY,
            },
        ],
    )


@pytest.mark.asyncio
async def test_update_elem_trim_ignores_main_power(mocked_controller):
    """Inbound updates must not apply main-zone power to the trim entity."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-with-trim.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    trim_dev = mocked_controller[trim_light_trim_id]
    trim_dev.on.on = True
    await mocked_controller.update_elem(
        _trim_update_with_states(trim_dev, main_power="off")
    )
    assert trim_dev.on.on is True


@pytest.mark.asyncio
async def test_update_elem_trim_ignores_main_brightness(mocked_controller):
    """Inbound main brightness must not change trim dimming."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-with-trim.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    trim_dev = mocked_controller[trim_light_trim_id]
    trim_brightness = trim_dev.dimming.brightness
    await mocked_controller.update_elem(
        _trim_update_with_states(
            trim_dev,
            main_brightness=10,
        )
    )
    assert trim_dev.dimming.brightness == trim_brightness


@pytest.mark.asyncio
async def test_update_elem_trim_ignores_main_color(mocked_controller):
    """Inbound main RGB must not change trim color."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-with-trim.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    trim_dev = mocked_controller[trim_light_trim_id]
    await mocked_controller.update_elem(
        _trim_update_with_states(
            trim_dev,
            main_color_rgb={"color-rgb": {"r": 1, "g": 2, "b": 3}},
        )
    )
    assert trim_dev.color.red != 1
    assert trim_dev.color.green != 2
    assert trim_dev.color.blue != 3


@pytest.mark.asyncio
async def test_update_elem_ignores_color_temperature_without_feature(mocked_controller):
    """Inbound main CCT rows must not crash trim resources with no CCT capability."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-with-trim.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    trim_dev = mocked_controller[trim_light_trim_id]
    updates = await mocked_controller.update_elem(
        _trim_update_with_states(
            trim_dev,
            main_color_temperature=3000,
        )
    )
    assert trim_dev.color_temperature is None
    assert "color_temperature" not in updates


@pytest.mark.asyncio
async def test_set_white_trim_sends_color_mode_not_cct(mocked_controller, mocker):
    """White-only zones use color-mode white, never main's color-temperature."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-with-trim.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    trim_dev = mocked_controller[trim_light_trim_id]
    assert trim_dev.supports_color_white
    trim_dev.color_mode.mode = "color"
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_white(trim_light_trim_id, on=None, brightness=40)
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        trim_light.id,
        [
            {
                "functionClass": "color-mode",
                "functionInstance": "trim",
                "value": "white",
                "lastUpdateTime": mocker.ANY,
            },
            {
                "functionClass": "brightness",
                "functionInstance": "trim",
                "value": 40,
                "lastUpdateTime": mocker.ANY,
            },
        ],
    )


@pytest.mark.asyncio
async def test_set_color_temperature_trim_routes_to_white(mocked_controller, mocker):
    """set_color_temperature on a no-CCT zone must not emit color-temperature."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-with-trim.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    trim_dev = mocked_controller[trim_light_trim_id]
    assert trim_dev.supports_color_white
    assert trim_dev.color_temperature is None
    trim_dev.color_mode.mode = "color"
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_color_temperature(trim_light_trim_id, 2700)
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        trim_light.id,
        [
            {
                "functionClass": "power",
                "functionInstance": "trim",
                "value": "on",
                "lastUpdateTime": mocker.ANY,
            },
            {
                "functionClass": "color-mode",
                "functionInstance": "trim",
                "value": "white",
                "lastUpdateTime": mocker.ANY,
            },
        ],
    )


@pytest.mark.asyncio
async def test_set_color_temperature_missing_device(mocked_controller, mocker):
    """Unknown device id must not call the API."""
    update_afero_api = mocker.patch.object(mocked_controller, "update_afero_api")
    await mocked_controller.set_color_temperature("missing-light-id", 3000)
    update_afero_api.assert_not_awaited()


@pytest.mark.asyncio
async def test_set_color_temperature_no_cct_no_white(mocked_controller, mocker):
    """Lights without CCT or white mode must not send updates."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-with-trim.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    trim_dev = mocked_controller[trim_light_trim_id]
    trim_dev.color_modes = ["color", "sequence"]
    update_afero_api = mocker.patch.object(mocked_controller, "update_afero_api")
    await mocked_controller.set_color_temperature(trim_light_trim_id, 2700)
    update_afero_api.assert_not_awaited()


@pytest.mark.asyncio
async def test_set_color_temperature_trim_logs_ignored_kelvin(
    mocked_controller, mocker, caplog
):
    """No-CCT zones log that the requested Kelvin value is ignored."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-with-trim.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    caplog.set_level("INFO")
    await mocked_controller.set_color_temperature(trim_light_trim_id, 2700)
    update_afero_api.assert_awaited_once_with(
        trim_light.id,
        [
            {
                "functionClass": "power",
                "functionInstance": "trim",
                "value": "on",
                "lastUpdateTime": mocker.ANY,
            },
            {
                "functionClass": "color-mode",
                "functionInstance": "trim",
                "value": "white",
                "lastUpdateTime": mocker.ANY,
            },
        ],
    )
    assert "ignoring 2700 K" in caplog.text


@pytest.mark.asyncio
async def test_set_white_trim_already_white_resends_color_mode(
    mocked_controller, mocker
):
    """Explicit white on a no-CCT trim zone must PUT color-mode even if cache is white."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-with-trim.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    trim_dev = mocked_controller[trim_light_trim_id]
    trim_dev.color_mode.mode = "white"
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_white(trim_light_trim_id, on=None, brightness=40)
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        trim_light.id,
        [
            {
                "functionClass": "color-mode",
                "functionInstance": "trim",
                "value": "white",
                "lastUpdateTime": mocker.ANY,
            },
            {
                "functionClass": "brightness",
                "functionInstance": "trim",
                "value": 40,
                "lastUpdateTime": mocker.ANY,
            },
        ],
    )


@pytest.mark.asyncio
async def test_set_state_temperature_respects_explicit_color_mode(
    mocked_controller, mocker
):
    """Explicit color_mode must not be overridden when routing temperature on no-CCT zones."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-with-trim.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    trim_dev = mocked_controller[trim_light_trim_id]
    trim_dev.color_mode.mode = "white"
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_state(
        trim_light_trim_id, on=True, temperature=2700, color_mode="color"
    )
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        trim_light.id,
        [
            {
                "functionClass": "power",
                "functionInstance": "trim",
                "value": "on",
                "lastUpdateTime": mocker.ANY,
            },
            {
                "functionClass": "color-mode",
                "functionInstance": "trim",
                "value": "color",
                "lastUpdateTime": mocker.ANY,
            },
        ],
    )


@pytest.mark.asyncio
async def test_update_elem_ignores_trim_zone_color_temperature_without_feature(
    mocked_controller,
):
    """Inbound trim CCT rows must be ignored when the zone has no CCT feature."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-with-trim.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    trim_dev = mocked_controller[trim_light_trim_id]
    assert trim_dev.color_temperature is None
    dev_update = AferoDevice(
        id=trim_light_trim_id,
        device_id=trim_light.device_id,
        model=trim_light.model,
        device_class="light",
        default_name=trim_light.default_name,
        default_image=trim_light.default_image,
        friendly_name=trim_dev.device_information.name,
        split=SplitDeviceId(trim_light.id, "light", "trim"),
        states=[
            AferoState(
                functionClass="color-temperature",
                value=3000,
                lastUpdateTime=0,
                functionInstance="trim",
            )
        ],
    )
    updates = await mocked_controller.update_elem(dev_update)
    assert trim_dev.color_temperature is None
    assert "color_temperature" not in updates


@pytest.mark.asyncio
async def test_set_state_temperature_routes_to_white_without_cct(
    mocked_controller, mocker
):
    """set_state with temperature on no-CCT zones uses color-mode, not CCT."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-with-trim.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    trim_dev = mocked_controller[trim_light_trim_id]
    trim_dev.color_mode.mode = "color"
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_state(
        trim_light_trim_id, on=True, temperature=2700, color_mode=None
    )
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        trim_light.id,
        [
            {
                "functionClass": "power",
                "functionInstance": "trim",
                "value": "on",
                "lastUpdateTime": mocker.ANY,
            },
            {
                "functionClass": "color-mode",
                "functionInstance": "trim",
                "value": "white",
                "lastUpdateTime": mocker.ANY,
            },
        ],
    )


@pytest.mark.asyncio
async def test_update_elem_trim_ignores_main_color_mode(mocked_controller):
    """Inbound main color-mode must not change trim mode (e.g. main white vs trim RGB)."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-with-trim.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    trim_dev = mocked_controller[trim_light_trim_id]
    trim_mode = trim_dev.color_mode.mode
    await mocked_controller.update_elem(
        _trim_update_with_states(trim_dev, main_color_mode="white")
    )
    assert trim_dev.color_mode.mode == trim_mode


@pytest.mark.asyncio
async def test_update_elem_main_ignores_trim_power(mocked_controller):
    """Inbound trim power must not change main on-state (symmetric with trim tests)."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-with-trim.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    main_dev = mocked_controller[trim_light_primary_id]
    main_dev.on.on = True
    await mocked_controller.update_elem(
        AferoDevice(
            id=trim_light_primary_id,
            device_id=trim_light.device_id,
            model=trim_light.model,
            device_class=ResourceTypes.LIGHT.value,
            default_name=trim_light.default_name,
            default_image=trim_light.default_image,
            friendly_name=f"{trim_light.friendly_name} - main",
            split=SplitDeviceId(trim_light.id, "light", "main"),
            states=[
                AferoState(
                    functionClass="power",
                    value="off",
                    lastUpdateTime=0,
                    functionInstance="trim",
                ),
            ],
        )
    )
    assert main_dev.on.on is True


@pytest.mark.asyncio
async def test_set_rgb_main_split(mocked_controller, mocker):
    """Main split lights must target the main functionInstance, not trim."""
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-with-trim.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    main_dev = mocked_controller[trim_light_primary_id]
    main_dev.on.on = False
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_rgb(trim_light_primary_id, 4, 5, 6)
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        trim_light.id,
        [
            {
                "functionClass": "power",
                "functionInstance": "main",
                "value": "on",
                "lastUpdateTime": mocker.ANY,
            },
            {
                "functionClass": "color-rgb",
                "functionInstance": "main",
                "value": {"color-rgb": {"r": 4, "g": 5, "b": 6}},
                "lastUpdateTime": mocker.ANY,
            },
            {
                "functionClass": "color-mode",
                "functionInstance": "main",
                "value": "color",
                "lastUpdateTime": mocker.ANY,
            },
        ],
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "effect",
    [
        ("rainbow"),
        ("fade-7"),
    ],
)
async def test_set_effect(effect, mocked_controller, mocker):
    bridge = mocked_controller._bridge
    await bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(a21_light)]
    )
    await bridge.async_block_until_done()
    assert len(mocked_controller.items) == 1
    dev = mocked_controller.items[0]
    dev.on.on = False
    dev.effect.effect = None
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_effect(a21_light.id, effect)
    await mocked_controller._bridge.async_block_until_done()
    expected = [
        {
            "functionClass": "power",
            "functionInstance": None,
            "value": "on",
            "lastUpdateTime": mocker.ANY,
        },
        {
            "functionClass": "color-mode",
            "functionInstance": None,
            "value": "sequence",
            "lastUpdateTime": mocker.ANY,
        },
        {
            "functionClass": "color-sequence",
            "functionInstance": "preset",
            "value": "custom" if effect == "rainbow" else effect,
            "lastUpdateTime": mocker.ANY,
        },
    ]
    if effect == "rainbow":
        expected.append(
            {
                "functionClass": "color-sequence",
                "functionInstance": "custom",
                "value": "rainbow",
                "lastUpdateTime": mocker.ANY,
            }
        )
    update_afero_api.assert_awaited_once_with(a21_light.id, expected)
    assert dev.is_on
    assert dev.color_mode.mode == "sequence"
    assert dev.effect.effect == effect


@pytest.mark.asyncio
async def test_update_elem_speed(mocked_controller):
    bridge = mocked_controller._bridge
    await bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(speed_light)]
    )
    await bridge.async_block_until_done()
    assert len(mocked_controller.items) == 1
    dev = mocked_controller.items[0]
    dev.numbers[("speed", "color-sequence")].value = 0
    updates = await mocked_controller.update_elem(speed_light)
    dev = mocked_controller.items[0]
    assert updates == {"number-('speed', 'color-sequence')"}
    assert dev.numbers[("speed", "color-sequence")].value == -10


@pytest.mark.asyncio
async def test_update_elem(mocked_controller):
    bridge = mocked_controller._bridge
    await bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(a21_light)]
    )
    await bridge.async_block_until_done()
    assert len(mocked_controller.items) == 1
    dev = mocked_controller.items[0]
    dev.available = False
    dev.on.on = False
    dev_update = utils.create_devices_from_data("light-a21.json")[0]
    new_states = [
        AferoState(
            functionClass="color-temperature",
            value="3000K",
            lastUpdateTime=0,
            functionInstance=None,
        ),
        AferoState(
            functionClass="brightness",
            value=40,
            lastUpdateTime=0,
            functionInstance=None,
        ),
        AferoState(
            functionClass="color-rgb",
            value={
                "color-rgb": {
                    "r": 2,
                    "g": 3,
                    "b": 4,
                }
            },
            lastUpdateTime=0,
            functionInstance=None,
        ),
        AferoState(
            functionClass="power", value="on", lastUpdateTime=0, functionInstance=None
        ),
        AferoState(
            functionClass="color-mode",
            value="color",
            lastUpdateTime=0,
            functionInstance=None,
        ),
        AferoState(
            functionClass="available",
            value=True,
            lastUpdateTime=0,
            functionInstance=None,
        ),
    ]
    for state in new_states:
        utils.modify_state(dev_update, state)
    updates = await mocked_controller.update_elem(dev_update)
    dev = mocked_controller.items[0]
    assert dev.on.on is True
    assert dev.color_temperature.temperature == 3000
    assert dev.dimming.brightness == 40
    assert dev.color.red == 2
    assert dev.color.green == 3
    assert dev.color.blue == 4
    assert dev.color_mode.mode == "color"
    assert updates == {
        "on",
        "color_temperature",
        "dimming",
        "color",
        "color_mode",
        "available",
    }


@pytest.mark.asyncio
async def test_update_elem_no_updates(mocked_controller):
    bridge = mocked_controller._bridge
    await bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(a21_light)]
    )
    await bridge.async_block_until_done()
    assert len(mocked_controller.items) == 1
    assert not await mocked_controller.update_elem(a21_light)


states_custom = [
    AferoState(
        functionClass="color-sequence",
        functionInstance="preset",
        lastUpdateTime=0,
        value="custom",
    ),
    AferoState(
        functionClass="color-sequence",
        functionInstance="custom",
        lastUpdateTime=0,
        value="rainbow",
    ),
]

states_preset = [
    AferoState(
        functionClass="color-sequence",
        functionInstance="preset",
        lastUpdateTime=0,
        value="fade-7",
    ),
    AferoState(
        functionClass="color-sequence",
        functionInstance="custom",
        lastUpdateTime=0,
        value="rainbow",
    ),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("new_states", "expected"),
    [
        (states_custom, "rainbow"),
        (states_preset, "fade-7"),
    ],
)
async def test_update_elem_effect(new_states, expected, mocked_controller):
    bridge = mocked_controller._bridge
    await bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(a21_light)]
    )
    await bridge.async_block_until_done()
    assert len(mocked_controller.items) == 1
    dev_update = utils.create_devices_from_data("light-a21.json")[0]
    for state in new_states:
        utils.modify_state(dev_update, state)
    await mocked_controller.update_elem(dev_update)
    dev = mocked_controller.items[0]
    assert dev.effect.effect == expected


@pytest.mark.asyncio
async def test_set_state_empty(mocked_controller, mocker):
    await mocked_controller.initialize_elem(a21_light)
    update_afero_api = mocker.patch.object(mocked_controller, "update_afero_api")
    await mocked_controller.set_state(a21_light.id)
    update_afero_api.assert_not_awaited()


@pytest.mark.asyncio
async def test_light_emitting(bridge):
    dev_update = utils.create_devices_from_data("light-a21.json")[0]
    add_event = {
        "type": "add",
        "device_id": dev_update.id,
        "device": dev_update,
    }
    # Simulate a poll
    bridge.events.emit(event.EventType.RESOURCE_ADDED, add_event)
    await bridge.async_block_until_done()
    assert len(bridge.lights._items) == 1
    # Simulate an update
    utils.modify_state(
        dev_update,
        AferoState(
            functionClass="available",
            functionInstance=None,
            value=False,
        ),
    )
    update_event = {
        "type": "update",
        "device_id": dev_update.id,
        "device": dev_update,
    }
    bridge.events.emit(event.EventType.RESOURCE_UPDATED, update_event)
    await bridge.async_block_until_done()
    assert len(bridge.lights._items) == 1
    assert not bridge.lights._items[dev_update.id].available


@pytest.mark.asyncio
async def test_set_state_no_dev(mocked_controller, mocker, caplog):
    caplog.set_level(0)
    await mocked_controller.initialize_elem(a21_light)
    mocked_controller._bridge.add_device(a21_light.id, mocked_controller)
    update_afero_api = mocker.patch.object(mocked_controller, "update_afero_api")
    await mocked_controller.set_state("not-a-device")
    update_afero_api.assert_not_awaited()
    mocked_controller._bridge.request.assert_not_called()
    assert "Unable to find device" in caplog.text


seq_custom = {
    "preset": AferoState(
        functionClass="color-sequence",
        value="custom",
        lastUpdateTime=0,
        functionInstance="preset",
    ),
    "custom": AferoState(
        functionClass="color-sequence",
        value="rainbow",
        lastUpdateTime=0,
        functionInstance="custom",
    ),
}

seq_preset = {
    "preset": AferoState(
        functionClass="color-sequence",
        value="fade-3",
        lastUpdateTime=0,
        functionInstance="preset",
    ),
    "custom": AferoState(
        functionClass="color-sequence",
        value="rainbow",
        lastUpdateTime=0,
        functionInstance="custom",
    ),
}

light1_effects = {
    "preset": {"fade-3"},
    "custom": {"rainbow"},
}
light1 = Light(
    _id="test-light-1",
    available=True,
    effect=EffectFeature(
        function_class="color-sequence",
        function_instance="custom",
        effect="getting-ready",
        effects=light1_effects,
    ),
    device_information=DeviceInformation(model="TBD"),
)
light1_no_update = Light(
    _id="test-light-1",
    available=True,
    effect=EffectFeature(
        function_class="color-sequence",
        function_instance="custom",
        effect="rainbow",
        effects=light1_effects,
    ),
    device_information=DeviceInformation(model="TBD"),
)
light1_no_update_preset = Light(
    _id="test-light-1",
    available=True,
    effect=EffectFeature(
        function_class="color-sequence",
        function_instance="preset",
        effect="fade-3",
        effects=light1_effects,
    ),
    device_information=DeviceInformation(model="TBD"),
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("elem", "color_seq_states", "expected_effect", "updated"),
    [
        (light1, {}, "getting-ready", False),
        (light1, seq_custom, "rainbow", True),
        (light1_no_update, seq_custom, "rainbow", False),
        (light1, seq_preset, "fade-3", True),
        (light1_no_update_preset, seq_preset, "fade-3", False),
    ],
)
async def test_update_elem_color(
    mocked_controller, elem, color_seq_states, expected_effect, updated
):
    updates = await mocked_controller.update_elem_color(elem, color_seq_states)
    assert len(updates) == int(updated)
    assert elem.effect.effect == expected_effect


def test_process_color_temps():
    temps = [{"name": "2700K"}, {"name": "3000"}]
    assert process_color_temps(temps) == [2700, 3000]


@pytest.mark.asyncio
async def test_emitting(bridge):
    # Simulate the discovery process for a combined dual-channel fixture
    await bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-flushmount.json")
    )
    await bridge.async_block_until_done()
    assert len(bridge.lights._items) == 1
    dev = bridge.lights[flushmount_light.id]
    assert dev.on.on
    assert "color" in dev.channels
    assert bridge.devices[flushmount_light.id].available is True
    dev_update = utils.create_devices_from_data("light-flushmount.json")[0]
    utils.modify_state(
        dev_update,
        AferoState(
            functionClass="brightness",
            functionInstance="color",
            value=50,
        ),
    )
    utils.modify_state(
        dev_update,
        AferoState(
            functionClass="available",
            functionInstance=None,
            value=False,
        ),
    )
    await bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(dev_update)]
    )
    await bridge.async_block_until_done()
    assert bridge.lights[flushmount_light.id].channels["color"].brightness == 50
    assert bridge.lights[flushmount_light.id].dimming.brightness == 1
    assert bridge.devices[flushmount_light.id].available is False


@pytest.mark.asyncio
async def test_set_state_white_light(mocked_controller, mocker):
    bridge = mocked_controller._bridge
    await bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(speaker_power_light)]
    )
    await bridge.async_block_until_done()
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_state(
        speaker_power_light.id, on=True, force_white_mode=75
    )
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        speaker_power_light.id,
        [
            {
                "functionClass": "power",
                "functionInstance": None,
                "value": "on",
                "lastUpdateTime": mocker.ANY,
            },
            {
                "functionClass": "color-mode",
                "functionInstance": None,
                "value": "white",
                "lastUpdateTime": mocker.ANY,
            },
            {
                "functionClass": "brightness",
                "functionInstance": None,
                "value": 75,
                "lastUpdateTime": mocker.ANY,
            },
        ],
    )
    assert mocked_controller[speaker_power_light.id].on.on is True
    assert mocked_controller[speaker_power_light.id].color_mode.mode == "white"
    assert mocked_controller[speaker_power_light.id].dimming.brightness == 75


@pytest.mark.asyncio
async def test_set_state_speed(mocked_controller, mocker):
    bridge = mocked_controller._bridge
    await bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(speed_light)]
    )
    await bridge.async_block_until_done()
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_state(
        speed_light.id,
        numbers={("speed", "color-sequence"): 5, ("doesnt-exist", "color-sequence"): 5},
    )
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        speed_light.id,
        [
            {
                "functionClass": "speed",
                "functionInstance": "color-sequence",
                "value": 5,
                "lastUpdateTime": mocker.ANY,
            }
        ],
    )
    assert (
        mocked_controller[speed_light.id].numbers[("speed", "color-sequence")].value
        == 5
    )


@pytest.mark.asyncio
async def test_set_state_night_light_mode_before_power(mocked_controller, mocker):
    """Enabling a no-brightness mode from off must PUT color-mode before power."""
    await mocked_controller._bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(penrose_light)]
    )
    await mocked_controller._bridge.async_block_until_done()
    dev = mocked_controller[penrose_light.id]
    dev.on.on = False
    dev.color_mode.mode = "white"
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_state(
        penrose_light.id, on=True, color_mode="night-light"
    )
    await mocked_controller._bridge.async_block_until_done()
    assert update_afero_api.call_args_list == [
        mocker.call(
            penrose_light.id,
            [
                {
                    "functionClass": "color-mode",
                    "functionInstance": None,
                    "value": "night-light",
                    "lastUpdateTime": mocker.ANY,
                }
            ],
        ),
        mocker.call(
            penrose_light.id,
            [
                {
                    "functionClass": "power",
                    "functionInstance": None,
                    "value": "on",
                    "lastUpdateTime": mocker.ANY,
                },
                {
                    "functionClass": "color-mode",
                    "functionInstance": None,
                    "value": "night-light",
                    "lastUpdateTime": mocker.ANY,
                },
            ],
        ),
    ]


@pytest.mark.asyncio
async def test_set_state_night_light_omits_brightness(mocked_controller, mocker):
    """no-brightness modes must not send brightness even when requested."""
    await mocked_controller._bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(penrose_light)]
    )
    await mocked_controller._bridge.async_block_until_done()
    dev = mocked_controller[penrose_light.id]
    dev.on.on = True
    dev.color_mode.mode = "white"
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_state(
        penrose_light.id, on=True, color_mode="night-light", brightness=50
    )
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        penrose_light.id,
        [
            {
                "functionClass": "color-mode",
                "functionInstance": None,
                "value": "night-light",
                "lastUpdateTime": mocker.ANY,
            }
        ],
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode",
    [
        {"color_mode": "white", "force_white_mode": 75},
        {"color_mode": "white"},
        {"force_white_mode": 75},
    ],
)
async def test_set_state_turn_off_drops_color_mode(
    mocked_controller, mocker, caplog, mode
):
    """Turning off must never PUT a color-mode change alongside power."""
    await mocked_controller._bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(penrose_light)]
    )
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    with caplog.at_level("WARNING"):
        await mocked_controller.set_state(penrose_light.id, on=False, **mode)
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        penrose_light.id,
        [
            {
                "functionClass": "power",
                "functionInstance": None,
                "value": "off",
                "lastUpdateTime": mocker.ANY,
            }
        ],
    )
    assert "Ignoring color-mode changes while turning off" in caplog.text


@pytest.mark.asyncio
async def test_set_state_mode_before_power_aborts_on_failure(
    mocked_controller, mocker, caplog
):
    """If the pre-power color-mode PUT fails, do not power the light on."""
    await mocked_controller._bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(penrose_light)]
    )
    await mocked_controller._bridge.async_block_until_done()
    dev = mocked_controller[penrose_light.id]
    dev.on.on = False
    dev.color_mode.mode = "white"
    update_afero_api = utils.mock_update_api(
        mocked_controller, mocker, return_value=False
    )
    with caplog.at_level("WARNING"):
        await mocked_controller.set_state(
            penrose_light.id, on=True, color_mode="night-light"
        )
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        penrose_light.id,
        [
            {
                "functionClass": "color-mode",
                "functionInstance": None,
                "value": "night-light",
                "lastUpdateTime": mocker.ANY,
            }
        ],
    )
    assert "aborting turn-on" in caplog.text
    assert not dev.is_on


# Issue jdeath/Hubspace-Homeassistant#281: Grand Duchess tree exposes only
# ``brightness-presets`` (low/medium/high) rather than ``brightness``.
christmas_tree_light = utils.create_devices_from_data("light-christmas-tree.json")[2]


@pytest.mark.asyncio
async def test_initialize_brightness_presets(mocked_controller):
    await mocked_controller.initialize_elem(christmas_tree_light)
    dev = mocked_controller[christmas_tree_light.id]
    assert dev.supports_dimming
    assert isinstance(dev.dimming, features.BrightnessPresetsFeature)
    assert dev.dimming.brightness == 100
    assert dev.brightness == 100
    assert dev.dimming.supported == [33, 66, 100]
    assert dev.dimming.presets == {"low": 33, "medium": 66, "high": 100}
    assert dev.dimming.ranges == {
        "low": (1, 33),
        "medium": (34, 66),
        "high": (67, 100),
    }
    assert dev.dimming.function_class == "brightness-presets"
    assert dev.dimming.function_instance is None
    assert dev.supports_effects


@pytest.mark.parametrize(
    ("brightness", "expected"),
    [
        (0, "low"),
        (1, "low"),
        (33, "low"),
        (34, "medium"),
        (50, "medium"),
        (66, "medium"),
        (67, "high"),
        (100, "high"),
        # Between ranges (HA sends whole numbers, but be safe)
        (33.5, "low"),
    ],
)
def test_brightness_presets_preset_for(brightness, expected):
    feat = light.build_brightness_presets(
        christmas_tree_light,
        next(
            s
            for s in christmas_tree_light.states
            if s.functionClass == "brightness-presets"
        ),
    )
    assert feat.preset_for(brightness) == expected


def test_build_brightness_presets_ignored_with_brightness_function():
    dev = utils.create_devices_from_data("light-christmas-tree.json")[2]
    dev.functions.append(
        {
            "functionClass": "brightness",
            "functionInstance": None,
            "values": [
                {"name": "brightness", "range": {"min": 1, "max": 100, "step": 1}}
            ],
        }
    )
    state = next(s for s in dev.states if s.functionClass == "brightness-presets")
    assert light.build_brightness_presets(dev, state) is None


def test_build_brightness_presets_requires_values():
    dev = utils.create_devices_from_data("light-christmas-tree.json")[2]
    func = next(f for f in dev.functions if f["functionClass"] == "brightness-presets")
    func["values"][0]["deviceValues"] = []
    state = next(s for s in dev.states if s.functionClass == "brightness-presets")
    assert light.build_brightness_presets(dev, state) is None


def test_build_brightness_presets_requires_function():
    dev = utils.create_devices_from_data("light-christmas-tree.json")[2]
    dev.functions = [
        f for f in dev.functions if f["functionClass"] != "brightness-presets"
    ]
    state = next(s for s in dev.states if s.functionClass == "brightness-presets")
    assert light.build_brightness_presets(dev, state) is None


def test_build_brightness_presets_unknown_state_value():
    dev = utils.create_devices_from_data("light-christmas-tree.json")[2]
    state = next(s for s in dev.states if s.functionClass == "brightness-presets")
    state.value = "turbo"
    assert light.build_brightness_presets(dev, state) is None


def test_build_brightness_presets_without_range_expression():
    """A preset with no ``low...high`` expression snaps by closest percentage."""
    dev = utils.create_devices_from_data("light-christmas-tree.json")[2]
    func = next(f for f in dev.functions if f["functionClass"] == "brightness-presets")
    medium = next(v for v in func["values"] if v["name"] == "medium")
    medium["deviceValues"][0]["expression"] = ""
    state = next(s for s in dev.states if s.functionClass == "brightness-presets")
    feat = light.build_brightness_presets(dev, state)
    assert feat.presets == {"low": 33, "medium": 66, "high": 100}
    assert feat.ranges == {"low": (1, 33), "high": (67, 100)}
    assert feat.preset_for(50) == "medium"


@pytest.mark.asyncio
async def test_initialize_brightness_presets_first_state_wins(mocked_controller):
    """A second ``brightness-presets`` state does not replace the first."""
    dev = utils.create_devices_from_data("light-christmas-tree.json")[2]
    dev.states.append(
        AferoState(
            functionClass="brightness-presets",
            functionInstance=None,
            value="low",
        )
    )
    await mocked_controller.initialize_elem(dev)
    assert mocked_controller[dev.id].dimming.brightness == 100


@pytest.mark.asyncio
async def test_update_elem_brightness_presets_ignored_for_numeric_dimmer(
    mocked_controller,
):
    await mocked_controller.initialize_elem(a21_light)
    dev = mocked_controller[a21_light.id]
    brightness = dev.dimming.brightness
    dev_update = utils.create_devices_from_data("light-a21.json")[0]
    dev_update.states = [
        AferoState(
            functionClass="brightness-presets", functionInstance=None, value="low"
        )
    ]
    assert await mocked_controller.update_elem(dev_update) == set()
    assert not isinstance(dev.dimming, features.BrightnessPresetsFeature)
    assert dev.dimming.brightness == brightness


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("brightness", "expected_value", "expected_brightness"),
    [(10, "low", 33), (50, "medium", 66)],
)
async def test_set_brightness_presets(
    mocked_controller, mocker, brightness, expected_value, expected_brightness
):
    bridge = mocked_controller._bridge
    await bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(christmas_tree_light)]
    )
    await bridge.async_block_until_done()
    dev = mocked_controller[christmas_tree_light.id]
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_brightness(christmas_tree_light.id, brightness)
    await bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        christmas_tree_light.id,
        [
            {
                "functionClass": "brightness-presets",
                "functionInstance": None,
                "value": expected_value,
                "lastUpdateTime": mocker.ANY,
            },
        ],
    )
    assert dev.dimming.brightness == expected_brightness


@pytest.mark.asyncio
async def test_set_brightness_presets_same_preset_is_noop(mocked_controller, mocker):
    """80% is still ``high``: nothing to send when the tree is already high."""
    bridge = mocked_controller._bridge
    await bridge.events.generate_events_from_data(
        [utils.create_hs_raw_from_device(christmas_tree_light)]
    )
    await bridge.async_block_until_done()
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_brightness(christmas_tree_light.id, 80)
    await bridge.async_block_until_done()
    update_afero_api.assert_not_called()


@pytest.mark.asyncio
async def test_update_elem_brightness_presets(mocked_controller):
    await mocked_controller.initialize_elem(christmas_tree_light)
    dev = mocked_controller[christmas_tree_light.id]
    dev_update = utils.create_devices_from_data("light-christmas-tree.json")[2]
    dev_update.states = [
        AferoState(
            functionClass="brightness-presets", functionInstance=None, value="low"
        )
    ]
    assert await mocked_controller.update_elem(dev_update) == {"dimming"}
    assert dev.dimming.brightness == 33
    # Unknown preset names are ignored
    dev_update.states[0].value = "turbo"
    assert await mocked_controller.update_elem(dev_update) == set()
    assert dev.dimming.brightness == 33


rgbic_strip = utils.create_devices_from_data("light-rgbic-strip.json")[0]


async def _seed_rgbic(mocked_controller):
    await mocked_controller._bridge.events.generate_events_from_data(
        utils.create_hs_raw_from_dump("light-rgbic-strip.json")
    )
    await mocked_controller._bridge.async_block_until_done()
    return mocked_controller[rgbic_strip.id]


@pytest.mark.asyncio
async def test_initialize_rgbic_strip_color_individual(mocked_controller):
    dev = await _seed_rgbic(mocked_controller)
    assert dev.color_individual == features.ColorIndividualFeature(
        slot="custom-1",
        slots=["custom-1", "custom-2", "custom-3"],
        function_class="color-individual",
        function_instance="custom",
    )
    assert "individual" in dev.color_modes
    assert dev.color_mode.mode == "white"


@pytest.mark.asyncio
async def test_lights_without_color_individual_unchanged(mocked_controller):
    await mocked_controller.initialize_elem(a21_light)
    dev = mocked_controller[a21_light.id]
    assert dev.color_individual is None


@pytest.mark.asyncio
async def test_initialize_rgbic_color_individual_without_function(mocked_controller):
    strip = utils.create_devices_from_data("light-rgbic-strip.json")[0]
    strip.functions = [
        f for f in strip.functions if f["functionClass"] != "color-individual"
    ]
    await mocked_controller.initialize_elem(strip)
    dev = mocked_controller[strip.id]
    # Without its function definition the active slot is still read.
    assert dev.color_individual.slots == ["custom-1"]


@pytest.mark.asyncio
async def test_update_rgbic_color_individual(mocked_controller):
    dev = await _seed_rgbic(mocked_controller)
    strip = utils.create_devices_from_data("light-rgbic-strip.json")[0]
    strip.states = [
        AferoState(
            functionClass="color-individual",
            functionInstance="custom",
            value="custom-3",
        ),
    ]
    updates = await mocked_controller.update_elem(strip)
    assert updates == {"color_individual"}
    assert dev.color_individual.slot == "custom-3"
    # Same values again: nothing changes.
    assert await mocked_controller.update_elem(strip) == set()


@pytest.mark.asyncio
async def test_update_rgbic_circadian_rhythm_color_mode(mocked_controller):
    """color-mode 10 (the app's Circadian Rhythm Mode) is kept as a raw value."""
    dev = await _seed_rgbic(mocked_controller)
    strip = utils.create_devices_from_data("light-rgbic-strip.json")[0]
    strip.states = [
        AferoState(functionClass="color-mode", functionInstance=None, value="10"),
    ]
    updates = await mocked_controller.update_elem(strip)
    assert updates == {"color_mode"}
    assert dev.color_mode.mode == "10"
    # Same values again: nothing changes.
    assert await mocked_controller.update_elem(strip) == set()


@pytest.mark.asyncio
async def test_update_color_individual_ignored_without_feature(mocked_controller):
    await mocked_controller.initialize_elem(a21_light)
    dev = mocked_controller[a21_light.id]
    update = copy.deepcopy(a21_light)
    update.states = [
        AferoState(
            functionClass="color-individual", functionInstance="custom", value="x"
        )
    ]
    assert await mocked_controller.update_elem(update) == set()
    assert dev.color_individual is None


@pytest.mark.asyncio
async def test_activate_color_sequence_v2(mocked_controller, mocker):
    dev = await _seed_rgbic(mocked_controller)
    dev.on.on = True
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.activate_color_sequence_v2(rgbic_strip.id, "custom-3")
    await mocked_controller._bridge.async_block_until_done()
    update_afero_api.assert_awaited_once_with(
        rgbic_strip.id,
        [
            {
                "functionClass": "color-mode",
                "functionInstance": None,
                "value": "individual",
                "lastUpdateTime": mocker.ANY,
            },
            {
                "functionClass": "color-individual",
                "functionInstance": "custom",
                "value": "custom-3",
                "lastUpdateTime": mocker.ANY,
            },
        ],
    )
    assert dev.color_mode.mode == "individual"
    assert dev.color_individual.slot == "custom-3"


@pytest.mark.asyncio
async def test_activate_color_sequence_v2_turns_light_on(mocked_controller, mocker):
    dev = await _seed_rgbic(mocked_controller)
    dev.on.on = False
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.activate_color_sequence_v2(rgbic_strip.id, "custom-2")
    await mocked_controller._bridge.async_block_until_done()
    states = update_afero_api.await_args.args[1]
    assert [(s["functionClass"], s["value"]) for s in states] == [
        ("power", "on"),
        ("color-mode", "individual"),
        ("color-individual", "custom-2"),
    ]
    assert dev.is_on
    assert dev.color_individual.slot == "custom-2"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method", ["set_color_sequence_v2", "activate_color_sequence_v2"]
)
async def test_color_sequence_v2_unknown_slot_or_device(
    mocked_controller, mocker, caplog, method
):
    caplog.set_level(logging.INFO)
    await _seed_rgbic(mocked_controller)
    await mocked_controller.initialize_elem(a21_light)
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await getattr(mocked_controller, method)(rgbic_strip.id, "custom-9")
    await getattr(mocked_controller, method)(a21_light.id, "custom-1")
    await getattr(mocked_controller, method)("not-a-device", "custom-1")
    update_afero_api.assert_not_called()
    assert "Ignoring unknown color-sequence-v2 slot 'custom-9'" in caplog.text
    assert "Unable to find device not-a-device" in caplog.text


@pytest.mark.asyncio
async def test_set_state_ignores_color_individual_unsupported(
    mocked_controller, mocker
):
    """Lights without the function ignore the new set_state argument."""
    await mocked_controller.initialize_elem(a21_light)
    dev = mocked_controller[a21_light.id]
    dev.on.on = True
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_state(a21_light.id, color_individual="custom-1")
    update_afero_api.assert_not_called()


def _rainbow(count=20):
    return [((i * 13) % 256, (i * 29) % 256, (i * 47) % 256) for i in range(count)]


@pytest.mark.asyncio
async def test_initialize_rgbic_strip_color_sequence_v2(mocked_controller):
    dev = await _seed_rgbic(mocked_controller)
    assert dev.supports_color_sequence_v2
    assert sorted(dev.color_sequence_v2) == ["custom-1", "custom-2", "custom-3"]
    assert dev.active_color_sequence_v2 is dev.color_sequence_v2["custom-1"]
    expected = {
        "custom-1": (255, 0, 0),
        "custom-2": (0, 255, 0),
        "custom-3": (0, 0, 255),
    }
    for instance, rgb in expected.items():
        slot = dev.color_sequence_v2[instance]
        assert len(slot.frames) == 20
        assert {(f.red, f.green, f.blue, f.brightness) for f in slot.frames} == {
            (*rgb, 100)
        }
        assert slot.motion_effect is features.ColorSequenceMotionEffect.STEADY
        assert slot.motion_speed == 50
        assert slot.brightness_depth == 100
        assert (slot.trail, slot.remix) == (False, False)
        raw = next(
            s.value
            for s in rgbic_strip.states
            if s.functionClass == "color-sequence-v2" and s.functionInstance == instance
        )
        assert slot.api_value == raw


@pytest.mark.asyncio
async def test_lights_without_color_sequence_v2_unchanged(mocked_controller):
    await mocked_controller.initialize_elem(a21_light)
    dev = mocked_controller[a21_light.id]
    assert dev.color_sequence_v2 == {}
    assert dev.supports_color_sequence_v2 is False


@pytest.mark.asyncio
async def test_initialize_rgbic_skips_malformed_slot(mocked_controller):
    strip = utils.create_devices_from_data("light-rgbic-strip.json")[0]
    utils.modify_state(
        strip,
        AferoState(
            functionClass="color-sequence-v2",
            functionInstance="custom-2",
            value="00800001",
        ),
    )
    await mocked_controller.initialize_elem(strip)
    dev = mocked_controller[strip.id]
    assert sorted(dev.color_sequence_v2) == ["custom-1", "custom-3"]


@pytest.mark.asyncio
async def test_update_rgbic_color_sequence_v2(mocked_controller):
    dev = await _seed_rgbic(mocked_controller)
    strip = utils.create_devices_from_data("light-rgbic-strip.json")[0]
    new_value = copy.deepcopy(dev.color_sequence_v2["custom-3"].api_value)
    new_value["color-sequence-v2"]["motionEffect"] = 4
    new_value["color-sequence-v2"]["sequenceFlags"] = 2
    new_value["color-sequence-v2"]["frameBuffer"]["framebuffer"][0]["r"] = 9
    strip.states = [
        AferoState(
            functionClass="color-sequence-v2",
            functionInstance="custom-3",
            value=new_value,
        ),
        AferoState(
            functionClass="color-sequence-v2",
            functionInstance="custom-1",
            value=dev.color_sequence_v2["custom-1"].api_value,
        ),
        AferoState(
            functionClass="color-sequence-v2",
            functionInstance="custom-2",
            value="not-a-slot",
        ),
        AferoState(
            functionClass="color-individual",
            functionInstance="custom",
            value="custom-3",
        ),
    ]
    before_custom_2 = dev.color_sequence_v2["custom-2"]
    updates = await mocked_controller.update_elem(strip)
    assert updates == {"color_sequence_v2", "color_individual"}
    slot = dev.color_sequence_v2["custom-3"]
    assert slot.motion_effect is features.ColorSequenceMotionEffect.MIDDLE_OUT
    assert slot.trail is True
    assert slot.frames[0].red == 9
    assert dev.color_sequence_v2["custom-2"] is before_custom_2
    assert dev.active_color_sequence_v2 is slot
    # Same values again: nothing changes.
    assert await mocked_controller.update_elem(strip) == set()


@pytest.mark.asyncio
async def test_set_color_sequence_v2(mocked_controller, mocker):
    dev = await _seed_rgbic(mocked_controller)
    dev.on.on = False
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    colors = _rainbow()
    await mocked_controller.set_color_sequence_v2(
        rgbic_strip.id,
        "custom-1",
        frames=[*colors[:19], (*colors[19], 40)],
        motion_effect=features.ColorSequenceMotionEffect.ROTATE_RIGHT,
        motion_speed=30,
        trail=True,
    )
    await mocked_controller._bridge.async_block_until_done()
    expected_frames = [
        {
            "r": r,
            "g": g,
            "b": b,
            "colorBrightness": 100,
            "cct": 0,
            "whiteBrightness": 0,
        }
        for r, g, b in colors
    ]
    expected_frames[19]["colorBrightness"] = 40
    expected_slot = {
        "color-sequence-v2": {
            "id": 0,
            "version": 1,
            "headerFlags": 128,
            "sequenceFlags": 2,
            "motionEffect": 1,
            "motionSpeed": 30,
            "brightnessEffect": 0,
            "brightnessSpeed": 50,
            "brightnessDepth": 100,
            "frameBuffer": {"flags": 0, "framebuffer": expected_frames},
        }
    }
    update_afero_api.assert_awaited_once_with(
        rgbic_strip.id,
        [
            {
                "functionClass": "power",
                "functionInstance": None,
                "value": "on",
                "lastUpdateTime": mocker.ANY,
            },
            {
                "functionClass": "color-mode",
                "functionInstance": None,
                "value": "individual",
                "lastUpdateTime": mocker.ANY,
            },
            {
                "functionClass": "color-sequence-v2",
                "functionInstance": "custom-1",
                "value": expected_slot,
                "lastUpdateTime": mocker.ANY,
            },
            {
                "functionClass": "color-individual",
                "functionInstance": "custom",
                "value": "custom-1",
                "lastUpdateTime": mocker.ANY,
            },
        ],
    )
    assert dev.is_on
    assert dev.color_mode.mode == "individual"
    assert dev.color_individual.slot == "custom-1"
    assert dev.color_sequence_v2["custom-1"].api_value == expected_slot
    assert dev.color_sequence_v2["custom-1"].frames[19].brightness == 40


@pytest.mark.asyncio
async def test_set_color_sequence_v2_without_activate(mocked_controller, mocker):
    dev = await _seed_rgbic(mocked_controller)
    current = dev.color_sequence_v2["custom-2"]
    dev.color_sequence_v2["custom-2"] = replace(current, sequence_flags=3)
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_color_sequence_v2(
        rgbic_strip.id,
        "custom-2",
        remix=False,
        brightness_effect=7,
        brightness_speed=24,
        brightness_depth=0,
        activate=False,
    )
    await mocked_controller._bridge.async_block_until_done()
    states = update_afero_api.await_args.args[1]
    assert [(s["functionClass"], s["functionInstance"]) for s in states] == [
        ("color-sequence-v2", "custom-2")
    ]
    body = states[0]["value"]["color-sequence-v2"]
    assert body["sequenceFlags"] == 2
    assert body["frameBuffer"]["flags"] == 0
    assert (body["brightnessEffect"], body["brightnessSpeed"]) == (7, 24)
    assert body["brightnessDepth"] == 0
    assert (
        body["frameBuffer"]["framebuffer"]
        == (current.api_value["color-sequence-v2"]["frameBuffer"]["framebuffer"])
    )
    assert dev.color_mode.mode == "white"


@pytest.mark.asyncio
async def test_set_color_sequence_v2_sends_unchanged_slot(mocked_controller, mocker):
    """A write is never suppressed by a cache that already matches."""
    await _seed_rgbic(mocked_controller)
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_color_sequence_v2(
        rgbic_strip.id, "custom-1", activate=False
    )
    states = update_afero_api.await_args.args[1]
    assert [s["functionClass"] for s in states] == ["color-sequence-v2"]


@pytest.mark.asyncio
async def test_set_state_ignores_color_sequence_v2_unsupported(
    mocked_controller, mocker
):
    """Lights without the functions ignore the new set_state arguments."""
    await mocked_controller.initialize_elem(a21_light)
    dev = mocked_controller[a21_light.id]
    dev.on.on = True
    slot = features.ColorSequenceV2Feature(
        frames=(),
        function_class="color-sequence-v2",
        function_instance="custom-1",
    )
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_state(
        a21_light.id, color_sequence_v2=slot, color_individual="custom-1"
    )
    update_afero_api.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"frames": _rainbow(19)}, "Expected 20 frames"),
        ({"frames": _rainbow(21)}, "Expected 20 frames"),
        ({"frames": [(0, 0)] * 20}, r"expected \(r, g, b\)"),
        ({"frames": [(0, 0, 0, 0, 0)] * 20}, r"expected \(r, g, b\)"),
        ({"frames": [(256, 0, 0)] * 20}, "red must be between"),
        ({"frames": [(0, -1, 0)] * 20}, "green must be between"),
        ({"frames": [(0, 0, 1.5)] * 20}, "blue must be an integer"),
        ({"frames": [(0, 0, 0, 101)] * 20}, "brightness must be between"),
        ({"frames": [(0, 0, 0, True)] * 20}, "brightness must be an integer"),
        ({"motion_speed": 0}, "motion_speed must be between"),
        ({"brightness_speed": 101}, "brightness_speed must be between"),
        ({"brightness_depth": -1}, "brightness_depth must be between"),
        ({"motion_effect": 7}, "is not a valid ColorSequenceMotionEffect"),
        ({"brightness_effect": 8}, "is not a valid ColorSequenceBrightnessEffect"),
        ({"motion_effect": True}, "motion_effect must be an integer"),
        ({"brightness_effect": False}, "brightness_effect must be an integer"),
        (
            {
                "frames": [features.ColorSequenceFrame(red=0, green=0, blue=0, cct=-1)]
                * 20
            },
            "cct must be between",
        ),
        (
            {
                "frames": [
                    features.ColorSequenceFrame(
                        red=0, green=0, blue=0, white_brightness=101
                    )
                ]
                * 20
            },
            "white_brightness must be between",
        ),
    ],
)
async def test_set_color_sequence_v2_validation(
    mocked_controller, mocker, kwargs, message
):
    await _seed_rgbic(mocked_controller)
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    with pytest.raises((TypeError, ValueError), match=message):
        await mocked_controller.set_color_sequence_v2(
            rgbic_strip.id, "custom-1", **kwargs
        )
    update_afero_api.assert_not_called()


@pytest.mark.asyncio
async def test_set_color_sequence_v2_accepts_frame_objects(mocked_controller, mocker):
    dev = await _seed_rgbic(mocked_controller)
    frames = tuple(
        features.ColorSequenceFrame.from_tuple(color)
        for color in [(0, 0, 0, 0)] * 19 + [(1, 2, 3)]
    )
    utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_color_sequence_v2(
        rgbic_strip.id, "custom-2", frames=frames
    )
    await mocked_controller._bridge.async_block_until_done()
    assert dev.color_sequence_v2["custom-2"].frames == frames


@pytest.mark.asyncio
async def test_set_color_sequence_v2_tuples_keep_frame_fields(
    mocked_controller, mocker
):
    """Tuple frames change colour and brightness only; cct, white_brightness and
    unmodelled keys keep the segment's current values."""
    dev = await _seed_rgbic(mocked_controller)
    current = dev.color_sequence_v2["custom-1"]
    dev.color_sequence_v2["custom-1"] = replace(
        current,
        frames=tuple(
            replace(
                frame,
                brightness=0,
                cct=2700 + index,
                white_brightness=50,
                extra={"future": index},
            )
            for index, frame in enumerate(current.frames)
        ),
    )
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_color_sequence_v2(
        rgbic_strip.id,
        "custom-1",
        frames=[(1, 2, 3)] * 10 + [(4, 5, 6, 40)] * 10,
        activate=False,
    )
    await mocked_controller._bridge.async_block_until_done()
    sent = update_afero_api.await_args.args[1][0]["value"]["color-sequence-v2"]
    framebuffer = sent["frameBuffer"]["framebuffer"]
    assert framebuffer[0] == {
        "future": 0,
        "r": 1,
        "g": 2,
        "b": 3,
        "colorBrightness": 100,
        "cct": 2700,
        "whiteBrightness": 50,
    }
    assert framebuffer[19] == {
        "future": 19,
        "r": 4,
        "g": 5,
        "b": 6,
        "colorBrightness": 40,
        "cct": 2719,
        "whiteBrightness": 50,
    }
    assert [frame.cct for frame in dev.color_sequence_v2["custom-1"].frames] == list(
        range(2700, 2720)
    )


@pytest.mark.asyncio
async def test_set_color_sequence_v2_frame_objects_written_as_given(
    mocked_controller, mocker
):
    """ColorSequenceFrame objects replace the current frame whole."""
    dev = await _seed_rgbic(mocked_controller)
    current = dev.color_sequence_v2["custom-1"]
    dev.color_sequence_v2["custom-1"] = replace(
        current,
        frames=tuple(
            replace(frame, cct=2700, white_brightness=50) for frame in current.frames
        ),
    )
    frames = (features.ColorSequenceFrame(red=1, green=2, blue=3),) * 20
    utils.mock_update_api(mocked_controller, mocker)
    await mocked_controller.set_color_sequence_v2(
        rgbic_strip.id, "custom-1", frames=frames, activate=False
    )
    await mocked_controller._bridge.async_block_until_done()
    assert dev.color_sequence_v2["custom-1"].frames == frames


@pytest.mark.asyncio
@pytest.mark.parametrize("current_count", [0, 5])
async def test_set_color_sequence_v2_tuples_over_shorter_slot(
    mocked_controller, mocker, current_count
):
    """Frames must match the slot's current length; nothing is sent otherwise."""
    dev = await _seed_rgbic(mocked_controller)
    current = dev.color_sequence_v2["custom-1"]
    dev.color_sequence_v2["custom-1"] = replace(
        current, frames=current.frames[:current_count]
    )
    update_afero_api = utils.mock_update_api(mocked_controller, mocker)
    with pytest.raises(ValueError, match=f"Expected {current_count} frames"):
        await mocked_controller.set_color_sequence_v2(
            rgbic_strip.id, "custom-1", frames=[(1, 2, 3)] * 20
        )
    update_afero_api.assert_not_called()
