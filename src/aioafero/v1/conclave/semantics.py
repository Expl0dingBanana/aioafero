"""Build a per-device attribute index from metadevice semantics.

Conclave ``attribute.id`` values map to ``deviceValues[].key`` in each device's
``description.functions[]`` semantics — **per-device-profile**, never a global
enum.

This module turns the cached ``AferoDevice.functions`` into a lookup index
keyed by ``str(attribute.id)``. The decoded ``(functionClass, functionInstance,
value)`` triple feeds straight back into the existing
:class:`~aioafero.device.AferoState` cache that REST polls already populate.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import TYPE_CHECKING, Any

from .color_sequence import ColorSequenceCodecError, decode_color_sequence_v2

if TYPE_CHECKING:  # pragma: no cover
    from aioafero.device import AferoDevice


@dataclass(frozen=True)
class SemanticBinding:
    """One ``deviceValues[]`` entry from a metadevice's semantics.

    :param function_class: ``functionClass`` for the parent function
        (e.g. ``power``, ``brightness``, ``color-mode``).
    :param function_instance: Optional ``functionInstance``
        (e.g. ``light-power``, ``fan-power``).
    :param value_name: Name of the ``functions[].values[]`` entry
        (e.g. ``on``, ``off``, ``sequence``, ``hanukkah-fade``).
    :param device_value: Optional encoded value from ``deviceValues[].value``
        — set for enum mappings (e.g. color modes) and blob mappings
        (e.g. custom effect sequences); ``None`` for numeric/free-form values.
    :param function_type: Parent function ``type`` (``numeric``, ``category``,
        ``boolean``, ``object``, ``string``). Drives REST value coercion.
    """

    function_class: str
    function_instance: str | None
    value_name: str | None
    device_value: str | None
    function_type: str | None = None


AttributeIndex = dict[str, list[SemanticBinding]]


def build_attribute_index(device: AferoDevice) -> AttributeIndex:
    """Walk ``device.functions`` and index attribute key → binding(s).

    Multiple bindings per key are normal (e.g. key ``1`` → power on/off with
    distinct ``deviceValue``; key ``5`` → multiple color modes).

    :param device: Discovered :class:`~aioafero.device.AferoDevice` with its
        ``functions`` populated (post REST discovery).

    :returns: Dict mapping ``str(attribute.id)`` to a list of
        :class:`SemanticBinding` entries in declaration order.
    """
    index: AttributeIndex = {}
    for func in device.functions or []:
        if not isinstance(func, dict):
            continue
        function_class = func.get("functionClass")
        if not function_class:
            continue
        raw_type = func.get("type")
        function_type = raw_type if isinstance(raw_type, str) else None
        function_instance = func.get("functionInstance")
        for value in func.get("values", []) or []:
            if not isinstance(value, dict):
                continue
            value_name = value.get("name")
            for dv in value.get("deviceValues", []) or []:
                if not isinstance(dv, dict) or dv.get("type") != "attribute":
                    continue
                key = dv.get("key")
                if key is None:
                    continue
                binding = SemanticBinding(
                    function_class=function_class,
                    function_instance=function_instance,
                    value_name=value_name,
                    device_value=_as_str(dv.get("value")),
                    function_type=function_type,
                )
                index.setdefault(str(key), []).append(binding)
    return index


def resolve_binding(
    index: AttributeIndex,
    attribute_id: object,
    attribute_value: object,
    attribute_data: object | None = None,
) -> SemanticBinding | None:
    """Resolve a single push attribute to one :class:`SemanticBinding`.

    Resolution order:

    1. Look up bindings by ``str(attribute_id)``; return ``None`` if unknown.
    2. If exactly one binding is registered, use it (numeric / free-form
       attribute — value carries through unchanged).
    3. Otherwise, prefer a binding whose ``device_value`` matches the
       attribute's decoded ``value`` (enum keys like ``power``, ``color-mode``).
    4. Fall back to matching ``device_value`` against the raw ``data`` blob
       (used for ``color-sequence/custom`` on key ``300`` where Conclave pushes
       the encoded blob and the friendly name lives in semantics).
    """
    if attribute_id is None:
        return None
    bindings = index.get(str(attribute_id))
    if not bindings:
        return None
    if len(bindings) == 1:
        return bindings[0]
    for candidate in (_as_str(attribute_value), _as_str(attribute_data)):
        if candidate is None:
            continue
        matched = _binding_for_device_value(bindings, candidate)
        if matched is not None:
            return matched
    return bindings[0]


def coerce_rest_state_value(
    binding: SemanticBinding,
    attribute_value: object,
    attribute_data: object | None = None,
) -> object | None:
    """Translate a Conclave attribute payload into REST-shaped ``AferoState.value``.

    Conclave delivers ``attribute.value`` as text. REST stores whatever the
    function ``type`` declares:

    * ``category`` — the semantics name (``on``, ``comfort``, ``3500K``).
      ``3500K`` is that name, not a suffix added for color temperature.
    * ``numeric`` — a JSON number (``53``, ``-70``, ``18.3``).
    * ``boolean`` — ``True`` / ``False``.

    ``color-rgb`` is decoded from six hexadecimal digits into the REST channel
    mapping; an invalid RGB update returns ``None`` so callers can preserve the
    last valid cached state instead of publishing a malformed value.

    ``color-sequence-v2`` slots (attributes ``351`` to ``353`` on segmented
    strips) are decoded from their raw bytes into the REST object; a payload
    the codec cannot decode also returns ``None``.

    Other ``object`` and ``string`` functions pass through the decoded value.
    """
    if binding.function_class == "color-rgb":
        return _coerce_color_rgb(attribute_value)
    if binding.function_class == "color-sequence-v2":
        return _coerce_color_sequence_v2(attribute_value, attribute_data)

    value_str = _as_str(attribute_value)
    data_str = _as_str(attribute_data)

    named = _semantic_value_name(binding, value_str, data_str)
    if named is not None:
        return named

    if binding.function_type == "numeric":
        numeric = _coerce_numeric(attribute_value)
        if numeric is not None:
            return numeric
    elif binding.function_type == "boolean":
        boolean = _coerce_bool(attribute_value)
        if boolean is not None:
            return boolean

    return attribute_value


def _coerce_color_rgb(value: object) -> dict[str, dict[str, int]] | None:
    """Return a REST-shaped RGB value from Conclave hex or REST state."""
    if isinstance(value, str):
        if len(value) == 6 and all(char in "0123456789abcdefABCDEF" for char in value):
            # Conclave sends RGB attribute changes as six hexadecimal digits
            # (for example ``"FF0000"``); REST exposes channel mappings.
            channels = {
                "r": int(value[0:2], 16),
                "g": int(value[2:4], 16),
                "b": int(value[4:6], 16),
            }
        else:
            return None
    elif isinstance(value, dict):
        # REST discovery wraps channels by function class; preserve that public
        # shape as the normalized controller input.
        channels = value.get("color-rgb")
    else:
        return None
    if not isinstance(channels, dict):
        return None
    rgb: dict[str, int] = {}
    for channel in ("r", "g", "b"):
        component = channels.get(channel)
        if type(component) is not int or not 0 <= component <= 255:
            return None
        rgb[channel] = component
    return {"color-rgb": rgb}


def _coerce_color_sequence_v2(
    value: object, data: object | None
) -> dict[str, dict[str, Any]] | None:
    """Return a REST-shaped ``color-sequence-v2`` value from a Conclave push."""
    if isinstance(value, dict):
        # Already REST-shaped (e.g. replayed REST state); pass through.
        return value if isinstance(value.get("color-sequence-v2"), dict) else None
    for candidate in (value, data):
        if not isinstance(candidate, str):
            continue
        try:
            return {"color-sequence-v2": decode_color_sequence_v2(candidate)}
        except ColorSequenceCodecError:
            continue
    return None


def _binding_for_device_value(
    bindings: list[SemanticBinding],
    candidate: str,
) -> SemanticBinding | None:
    """Return the first binding whose ``device_value`` matches ``candidate``."""
    for binding in bindings:
        if binding.device_value is not None and _values_equal(
            binding.device_value, candidate
        ):
            return binding
    return None


def _semantic_value_name(
    binding: SemanticBinding,
    value_str: str | None,
    data_str: str | None,
) -> str | None:
    """Return the semantics ``value_name`` when a push matches ``device_value``."""
    if binding.device_value is None or binding.value_name is None:
        return None
    for candidate in (value_str, data_str):
        if candidate is not None and _values_equal(binding.device_value, candidate):
            return binding.value_name
    return None


def _coerce_numeric(value: object) -> int | float | None:
    """Parse a Conclave numeric string into the int or float REST would store."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    if not math.isfinite(number):
        return None
    if number.is_integer():
        return int(number)
    return number


def _coerce_bool(value: object) -> bool | None:
    """Parse a Conclave boolean string into the ``bool`` REST would store."""
    if isinstance(value, bool):
        return value
    if not isinstance(value, str):
        return None
    token = value.strip().lower()
    if token in {"1", "true"}:
        return True
    if token in {"0", "false"}:
        return False
    return None


def _as_str(value: object) -> str | None:
    """Convert an attribute or deviceValues payload into a comparable string."""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return str(value)


def _values_equal(device_value: str, candidate: str) -> bool:
    """Compare a semantics ``deviceValue`` to a Conclave attribute.

    Hex blobs compare case-insensitively. Decimal attributes such as power
    compare numerically so ``01`` matches Conclave's decoded ``1`` (and ``00``
    matches ``0``).
    """
    if device_value.lower() == candidate.lower():
        return True
    if device_value.isdigit() and candidate.isdigit():
        return int(device_value) == int(candidate)
    return False
