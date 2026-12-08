"""Raw codec for ``color-sequence-v2`` slots pushed over Conclave.

REST returns a ``color-sequence-v2`` slot already parsed as JSON. Conclave
pushes the same slot as the device attribute (``351`` / ``352`` / ``353`` on
segmented strips such as ``AL-TP-RGBICTW-1``): a hex string of a 12-byte header
followed by one 7-byte record per segment.

Header layout (byte: REST field), confirmed on a live strip by writing the
REST field and reading the pushed bytes:

* ``0``: ``id``
* ``1``: ``headerFlags``
* ``2``: unknown; not tied to any REST field and only ever seen as ``00``.
  The codec refuses a non-zero value (it cannot be represented in the REST
  object) rather than drop it silently.
* ``3``: ``version``
* ``4``: ``motionEffect``
* ``5``: ``motionSpeed``
* ``6``: ``brightnessEffect``
* ``7``: ``brightnessSpeed``
* ``8``: ``brightnessDepth``
* ``9``: ``sequenceFlags`` (bit 1 Trail, bit 0 Remix)
* ``10``: ``frameBuffer.flags`` (meaning unknown; carried through as is)
* ``11``: number of frames

Frame layout: ``r``, ``g``, ``b``, ``colorBrightness`` (0-100), ``cct``
(unsigned 16-bit little-endian kelvin), ``whiteBrightness``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

HEADER_LENGTH = 12
FRAME_LENGTH = 7
MAX_FRAMES = 255

# REST field for each header byte; ``None`` marks the unknown byte 2.
_HEADER_FIELDS: tuple[str | None, ...] = (
    "id",
    "headerFlags",
    None,
    "version",
    "motionEffect",
    "motionSpeed",
    "brightnessEffect",
    "brightnessSpeed",
    "brightnessDepth",
    "sequenceFlags",
)


class ColorSequenceCodecError(ValueError):
    """Raised when a ``color-sequence-v2`` payload cannot be converted."""


def decode_color_sequence_v2(payload: str | bytes) -> dict[str, Any]:
    """Decode a raw slot payload into the REST ``color-sequence-v2`` body.

    :param payload: Hex string (as Conclave sends it) or raw bytes.

    :returns: The inner REST object (the value under the ``color-sequence-v2``
        key of the REST state).

    :raises ColorSequenceCodecError: When the payload is not hex, is too
        short, has a frame count that does not match its length, or has a
        non-zero header byte 2 (meaning unknown).
    """
    if isinstance(payload, str):
        try:
            raw = bytes.fromhex(payload)
        except ValueError as err:
            raise ColorSequenceCodecError("payload is not hexadecimal") from err
    else:
        raw = bytes(payload)
    if len(raw) < HEADER_LENGTH:
        raise ColorSequenceCodecError("payload shorter than the header")
    if raw[2] != 0:
        raise ColorSequenceCodecError("header byte 2 is non-zero (meaning unknown)")
    count = raw[11]
    if len(raw) != HEADER_LENGTH + count * FRAME_LENGTH:
        raise ColorSequenceCodecError("frame count does not match payload length")
    body: dict[str, Any] = {
        name: raw[index]
        for index, name in enumerate(_HEADER_FIELDS)
        if name is not None
    }
    frames = []
    for index in range(count):
        start = HEADER_LENGTH + index * FRAME_LENGTH
        frame = raw[start : start + FRAME_LENGTH]
        frames.append(
            {
                "r": frame[0],
                "g": frame[1],
                "b": frame[2],
                "colorBrightness": frame[3],
                "cct": int.from_bytes(frame[4:6], "little"),
                "whiteBrightness": frame[6],
            }
        )
    body["frameBuffer"] = {"flags": raw[10], "framebuffer": frames}
    return body


def encode_color_sequence_v2(value: Mapping[str, Any]) -> str:
    """Encode a REST ``color-sequence-v2`` body into the raw slot payload.

    :param value: The inner REST object (as returned by
        :func:`decode_color_sequence_v2`).

    :returns: Upper-case hex string, as Conclave sends it.

    :raises ColorSequenceCodecError: When a field is missing or out of range
        (bytes 0-255, ``cct`` 0-65535), or there are more than 255 frames.
    """
    try:
        frame_buffer = value["frameBuffer"]
        frames = list(frame_buffer["framebuffer"])
        if len(frames) > MAX_FRAMES:
            raise ColorSequenceCodecError(f"more than {MAX_FRAMES} frames")
        header = [0 if name is None else value[name] for name in _HEADER_FIELDS]
        header.extend([frame_buffer.get("flags", 0), len(frames)])
        out = bytearray(_as_bytes(header))
        for frame in frames:
            out.extend(
                _as_bytes(
                    [frame["r"], frame["g"], frame["b"], frame["colorBrightness"]]
                )
            )
            cct = frame.get("cct", 0)
            if type(cct) is not int or not 0 <= cct <= 0xFFFF:
                raise ColorSequenceCodecError(f"cct {cct!r} is not a uint16")
            out.extend(cct.to_bytes(2, "little"))
            out.extend(_as_bytes([frame.get("whiteBrightness", 0)]))
    except (KeyError, TypeError) as err:
        raise ColorSequenceCodecError(
            f"invalid color-sequence-v2 value: {err}"
        ) from err
    return out.hex().upper()


def _as_bytes(values: list[Any]) -> bytes:
    """Convert integers to bytes, rejecting anything that is not a byte."""
    for item in values:
        if type(item) is not int or not 0 <= item <= 255:
            raise ColorSequenceCodecError(f"value {item!r} is not a byte")
    return bytes(values)
