"""Test the color-sequence-v2 raw codec against captured strip payloads."""

import copy

import pytest

from aioafero.v1.conclave import color_sequence
from aioafero.v1.conclave.color_sequence import (
    ColorSequenceCodecError,
    decode_color_sequence_v2,
    encode_color_sequence_v2,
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

# Header seen after writing frameBuffer.flags = 2 over REST (Rotate Right at
# 30): raw byte 10 carries frameBuffer.flags.
FRAME_FLAGS_HEADER = "0080000101" + "1E00326400" + "0214"
# White probe written over REST: segment 1 r/g/b 255, colorBrightness 100,
# cct 2700, whiteBrightness 50; the strip pushed back FF FF FF 64 8C 0A 32.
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
def test_round_trip(payload):
    decoded = decode_color_sequence_v2(payload)
    assert encode_color_sequence_v2(decoded) == payload
    assert decode_color_sequence_v2(bytes.fromhex(payload)) == decoded
    assert decode_color_sequence_v2(payload.lower()) == decoded


def test_decode_edited_slot_fields():
    decoded = decode_color_sequence_v2(EDITED_352)
    assert {k: v for k, v in decoded.items() if k != "frameBuffer"} == {
        "id": 0,
        "headerFlags": 128,
        "sequenceFlags": 3,
        "version": 1,
        "motionEffect": 6,
        "motionSpeed": 77,
        "brightnessEffect": 7,
        "brightnessSpeed": 24,
        "brightnessDepth": 55,
    }
    frame_buffer = decoded["frameBuffer"]
    assert frame_buffer["flags"] == 0
    frames = frame_buffer["framebuffer"]
    assert len(frames) == 20
    assert frames[0] == {
        "r": 0,
        "g": 0,
        "b": 255,
        "colorBrightness": 100,
        "cct": 0,
        "whiteBrightness": 0,
    }
    # Segment 5 turned off in the app keeps its colour at brightness 0.
    assert frames[4]["r"] == 255
    assert frames[4]["colorBrightness"] == 0
    assert decode_color_sequence_v2(TRAIL_352)["sequenceFlags"] == 2


def test_decode_edited_slot_sequence_flags():
    assert decode_color_sequence_v2(EDITED_352)["sequenceFlags"] == 3


def test_frame_buffer_flags_byte_10_round_trips():
    """Raw byte 10 is REST frameBuffer.flags (meaning unknown), carried as is."""
    payload = FRAME_FLAGS_HEADER + FACTORY_351[24:]
    decoded = decode_color_sequence_v2(payload)
    assert decoded["frameBuffer"]["flags"] == 2
    assert decoded["sequenceFlags"] == 0
    assert (decoded["motionEffect"], decoded["motionSpeed"]) == (1, 30)
    assert encode_color_sequence_v2(decoded) == payload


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
    assert frames[1]["cct"] == 0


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
    assert encode_color_sequence_v2(decoded) == "008000010032003264000000"


def test_encode_defaults_missing_white_fields():
    body = decode_color_sequence_v2(FACTORY_351)
    for frame in body["frameBuffer"]["framebuffer"]:
        del frame["cct"]
        del frame["whiteBrightness"]
    assert encode_color_sequence_v2(body) == FACTORY_351


def test_encode_defaults_missing_frame_flags():
    body = decode_color_sequence_v2(FACTORY_351)
    del body["frameBuffer"]["flags"]
    assert encode_color_sequence_v2(body) == FACTORY_351


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda b: b["frameBuffer"]["framebuffer"][0].update(cct=65536), "uint16"),
        (lambda b: b["frameBuffer"]["framebuffer"][0].update(cct=-1), "uint16"),
        (lambda b: b["frameBuffer"]["framebuffer"][0].update(cct=True), "uint16"),
        (
            lambda b: b["frameBuffer"]["framebuffer"][3].update(whiteBrightness=256),
            "not a byte",
        ),
        (lambda b: b.pop("sequenceFlags"), "invalid"),
        (lambda b: b.pop("motionSpeed"), "invalid"),
        (lambda b: b["frameBuffer"]["framebuffer"][0].pop("r"), "invalid"),
        (lambda b: b.update(frameBuffer=None), "invalid"),
        (lambda b: b.update(motionSpeed=256), "not a byte"),
        (lambda b: b.update(motionSpeed=-1), "not a byte"),
        (lambda b: b.update(motionSpeed=True), "not a byte"),
        (lambda b: b["frameBuffer"]["framebuffer"][0].update(g="1"), "not a byte"),
        (
            lambda b: b["frameBuffer"].update(
                framebuffer=b["frameBuffer"]["framebuffer"] * 13
            ),
            "more than 255 frames",
        ),
    ],
)
def test_encode_rejects(mutate, message):
    body = decode_color_sequence_v2(FACTORY_351)
    mutate(body)
    with pytest.raises(ColorSequenceCodecError, match=message):
        encode_color_sequence_v2(body)


def test_codec_error_is_value_error():
    assert issubclass(color_sequence.ColorSequenceCodecError, ValueError)
