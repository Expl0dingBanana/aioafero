"""Decoder for ``color-sequence-v2`` slots pushed over Conclave.

REST returns a ``color-sequence-v2`` slot already parsed as JSON. Conclave
pushes the same slot as the device attribute (``351`` / ``352`` / ``353`` on
segmented strips such as ``AL-TP-RGBICTW-1``): a hex string of a 12-byte header
followed by one 7-byte record per segment.

Header layout (byte: REST field), established on a live strip by changing one
setting at a time in the Hubspace app and reading the pushed bytes, then
writing over REST to separate the Trail and Remix bits of ``sequenceFlags``
and to cover the fields the app cannot reach (``frameBuffer.flags`` and a
white frame):

* ``0``: ``id``
* ``1``: ``headerFlags``
* ``2``: unknown; not tied to any REST field and only ever seen as ``00``.
  The decoder refuses a non-zero value (it cannot be represented in the REST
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
(unsigned 16-bit little-endian kelvin), ``whiteBrightness`` (0-100). Both
brightness bytes hold the REST number unchanged: a REST write of
``whiteBrightness`` 50 was pushed back as ``0x32``. A brightness byte above 100
is passed through as is (see :func:`decode_color_sequence_v2`).
"""

from __future__ import annotations

from typing import Any

HEADER_LENGTH = 12
FRAME_LENGTH = 7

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


def decode_color_sequence_v2(payload: str) -> dict[str, Any]:
    """Decode a raw slot payload into the REST ``color-sequence-v2`` body.

    ``colorBrightness`` and ``whiteBrightness`` are copied from their bytes
    without a range check, so the result matches what REST returns for the
    same slot (REST reads are not range-checked either). A value above 100
    is kept as is; ``LightController.set_color_sequence_v2`` checks it only
    when ``frames`` are passed.

    :param payload: Hex string of the raw attribute.

    :returns: The inner REST object (the value under the ``color-sequence-v2``
        key of the REST state).

    :raises ColorSequenceCodecError: When the payload is not hex, is too
        short, has a frame count that does not match its length, or has a
        non-zero header byte 2 (meaning unknown).
    """
    try:
        raw = bytes.fromhex(payload)
    except ValueError as err:
        raise ColorSequenceCodecError("payload is not hexadecimal") from err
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
                # Only 0 and 50 have been seen; whether the strip accepts more
                # than 100 is untested, so the byte is not range-checked here.
                "whiteBrightness": frame[6],
            }
        )
    body["frameBuffer"] = {"flags": raw[10], "framebuffer": frames}
    return body
