"""Test the color-sequence-v2 raw codec against captured strip payloads."""

import copy

import pytest

from aioafero.v1.conclave.color_sequence import (
    HEADER_LENGTH,
    ColorSequenceCodecError,
    decode_color_sequence_v2,
)
from tests.v1 import utils

# Raw Conclave payloads of attributes 351-353 captured from an AL-TP-RGBICTW-1
# (20 segments). FACTORY_* are the factory slots (all red / green / blue).
# TRAIL_352 has Trail on; EDITED_352 has segment 5 off, Bounce at speed 77,
# Twinkle at speed 24, depth 55, Trail and Remix on (sequenceFlags 3).
FACTORY_351 = (
    "008000010032003264000014FF000064000000FF000064000000FF000064000000FF00006400"
    "0000FF000064000000FF000064000000FF000064000000FF000064000000FF000064000000FF"
    "000064000000FF000064000000FF000064000000FF000064000000FF000064000000FF000064"
    "000000FF000064000000FF000064000000FF000064000000FF000064000000FF000064000000"
)
FACTORY_352 = (
    "00800001003200326400001400FF006400000000FF006400000000FF006400000000FF006400"
    "000000FF006400000000FF006400000000FF006400000000FF006400000000FF006400000000"
    "FF006400000000FF006400000000FF006400000000FF006400000000FF006400000000FF0064"
    "00000000FF006400000000FF006400000000FF006400000000FF006400000000FF0064000000"
)
FACTORY_353 = (
    "0080000100320032640000140000FF640000000000FF640000000000FF640000000000FF6400"
    "00000000FF640000000000FF640000000000FF640000000000FF640000000000FF6400000000"
    "00FF640000000000FF640000000000FF640000000000FF640000000000FF640000000000FF64"
    "0000000000FF640000000000FF640000000000FF640000000000FF640000000000FF64000000"
)
TRAIL_352 = (
    "0080000106320732640200140000FF640000000000FF640000000000FF640000000000FF6400"
    "0000FF00000000000000FF006400000000FF006400000000FF006400000000FF006400000000"
    "FF00640000000000FF6400000000FF006400000000FF00640000000000FF640000000000FF64"
    "0000000000FF640000000000FF640000000000FF640000000000FF640000000000FF64000000"
)
EDITED_352 = (
    "00800001064D0718370300140000FF640000000000FF640000000000FF640000000000FF6400"
    "0000FF00000000000000FF006400000000FF006400000000FF006400000000FF006400000000"
    "FF00640000000000FF6400000000FF006400000000FF00640000000000FF640000000000FF64"
    "0000000000FF640000000000FF640000000000FF640000000000FF640000000000FF64000000"
)

# Header pushed after writing frameBuffer.flags = 2 over REST (Rotate Right at
# 30), followed below by the factory frames: raw byte 10 carries
# frameBuffer.flags.
FRAME_FLAGS_HEADER = "0080000101" + "1E00326400" + "0214"
# White probe written over REST: segment 1 r/g/b 255, colorBrightness 100,
# cct 2700, whiteBrightness 50; the strip pushed back FF FF FF 64 8C 0A 32.
# That frame is placed in front of the factory custom-1 frames here.
WHITE_PROBE_FRAME = "FFFFFF648C0A32"
WHITE_PROBE_352 = FACTORY_351[:24] + WHITE_PROBE_FRAME + FACTORY_351[24 + 14 :]

RGBIC_STRIP = utils.create_devices_from_data("light-rgbic-strip.json")[0]


def _rest_slot(instance: str) -> dict:
    """Return the REST body of a slot from the strip dump."""
    state = next(
        s
        for s in RGBIC_STRIP.states
        if s.functionClass == "color-sequence-v2" and s.functionInstance == instance
    )
    return copy.deepcopy(state.value["color-sequence-v2"])


@pytest.mark.parametrize(
    ("payload", "instance"),
    [
        (FACTORY_351, "custom-1"),
        (FACTORY_352, "custom-2"),
        (FACTORY_353, "custom-3"),
    ],
)
def test_decode_matches_rest_value(payload, instance):
    """The raw push decodes to exactly what REST returns for the same slot."""
    assert decode_color_sequence_v2(payload) == _rest_slot(instance)


@pytest.mark.parametrize(
    "payload",
    [FACTORY_351, FACTORY_352, FACTORY_353, TRAIL_352, EDITED_352, WHITE_PROBE_352],
)
def test_decode_accepts_lower_case(payload):
    assert decode_color_sequence_v2(payload.lower()) == decode_color_sequence_v2(
        payload
    )


def test_decode_edited_slot_header():
    decoded = decode_color_sequence_v2(EDITED_352)
    assert {
        k: v for k, v in decoded.items() if k not in ("frameBuffer", "sequenceFlags")
    } == {
        "id": 0,
        "headerFlags": 128,
        "version": 1,
        "motionEffect": 6,
        "motionSpeed": 77,
        "brightnessEffect": 7,
        "brightnessSpeed": 24,
        "brightnessDepth": 55,
    }


def test_decode_segment_turned_off_keeps_colour():
    """Segment 5 turned off in the app keeps its colour at brightness 0."""
    frame = decode_color_sequence_v2(EDITED_352)["frameBuffer"]["framebuffer"][4]
    assert (frame["r"], frame["colorBrightness"]) == (255, 0)


def test_decode_trail_sequence_flags():
    assert decode_color_sequence_v2(TRAIL_352)["sequenceFlags"] == 2


def test_decode_edited_slot_sequence_flags():
    assert decode_color_sequence_v2(EDITED_352)["sequenceFlags"] == 3


def test_frame_buffer_flags_byte_10():
    """Raw byte 10 is REST frameBuffer.flags (meaning unknown), carried as is."""
    payload = FRAME_FLAGS_HEADER + FACTORY_351[24:]
    assert decode_color_sequence_v2(payload)["frameBuffer"]["flags"] == 2


def test_white_probe_vector():
    """cct is uint16 little-endian kelvin, whiteBrightness one byte."""
    frames = decode_color_sequence_v2(WHITE_PROBE_352)["frameBuffer"]["framebuffer"]
    assert frames[0] == {
        "r": 255,
        "g": 255,
        "b": 255,
        "colorBrightness": 100,
        "cct": 2700,
        "whiteBrightness": 50,
    }


def test_decode_white_brightness_above_100_passes_through():
    """The byte is copied as is, like REST reads."""
    payload = _with_byte(WHITE_PROBE_352, HEADER_LENGTH + 6, 150)
    frame = decode_color_sequence_v2(payload)["frameBuffer"]["framebuffer"][0]
    assert frame["whiteBrightness"] == 150


def _with_byte(payload: str, index: int, value: int) -> str:
    raw = bytearray.fromhex(payload)
    raw[index] = value
    return raw.hex()


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ("zz", "not hexadecimal"),
        ("0080000100", "shorter than the header"),
        (_with_byte(FACTORY_351, 2, 1), "header byte 2"),
        (_with_byte(FACTORY_351, 11, 21), "frame count"),
        (FACTORY_351[:-2], "frame count"),
    ],
)
def test_decode_rejects(payload, message):
    with pytest.raises(ColorSequenceCodecError, match=message):
        decode_color_sequence_v2(payload)


def test_decode_empty_frame_buffer():
    decoded = decode_color_sequence_v2("008000010032003264000000")
    assert decoded["frameBuffer"] == {"flags": 0, "framebuffer": []}
