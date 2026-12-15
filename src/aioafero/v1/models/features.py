"""Feature Schemas used by various Afero resources."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum, IntEnum
from typing import Any, Self

from aioafero.util import percentage_to_ordered_list_item


@dataclass(frozen=True, slots=True)
class AferoValueEmission:
    """One outbound Afero state derived from a feature."""

    function_class: str
    function_instance: str | None
    value: Any


@dataclass(kw_only=True)
class AferoFeature:
    """Base feature with required Afero function identity."""

    function_class: str
    function_instance: str | None

    @property
    def api_value(self) -> Any:
        """Value member to send to the Afero API."""
        raise NotImplementedError

    def iter_afero_values(self) -> list[AferoValueEmission]:
        """Return outbound states owned by this feature."""
        return [
            AferoValueEmission(
                self.function_class,
                self.function_instance,
                self.api_value,
            )
        ]


@dataclass(kw_only=True)
class ColorModeFeature(AferoFeature):
    """Represent the current mode (ie white, color) Feature object."""

    mode: str

    @property
    def api_value(self) -> str:
        """Value to send to Afero API."""
        return self.mode


@dataclass(kw_only=True)
class ColorFeature(AferoFeature):
    """Represent `RGB` Feature object."""

    red: int
    green: int
    blue: int

    @property
    def api_value(self) -> dict[str, dict[str, int]]:
        """Value to send to Afero API."""
        return {
            "color-rgb": {
                "r": self.red,
                "g": self.green,
                "b": self.blue,
            }
        }


class ColorSequenceMotionEffect(IntEnum):
    """Motion effect of a ``color-sequence-v2`` slot (app names)."""

    STEADY = 0
    ROTATE_RIGHT = 1
    ROTATE_LEFT = 2
    SHUFFLE = 3
    MIDDLE_OUT = 4
    MIDDLE_IN = 5
    BOUNCE = 6


class ColorSequenceBrightnessEffect(IntEnum):
    """Brightness effect of a ``color-sequence-v2`` slot (app names)."""

    STEADY = 0
    LIGHTNING = 1
    OUTER_PHASE = 2
    INNER_PHASE = 3
    ALTER_PHASE = 4
    BREATHING = 5
    IMPULSE = 6
    TWINKLE = 7


# Trail / Remix are bits 1 / 0 of REST ``sequenceFlags`` (raw header byte 9),
# confirmed on a live strip.
#: ``sequenceFlags`` bit for the app's "Trail" toggle.
COLOR_SEQUENCE_TRAIL_FLAG = 0x02
#: ``sequenceFlags`` bit for the app's "Remix" toggle.
COLOR_SEQUENCE_REMIX_FLAG = 0x01

_FRAME_KEYS = frozenset({"r", "g", "b", "colorBrightness", "cct", "whiteBrightness"})
_SEQUENCE_KEYS = frozenset(
    {
        "id",
        "version",
        "headerFlags",
        "sequenceFlags",
        "motionEffect",
        "motionSpeed",
        "brightnessEffect",
        "brightnessSpeed",
        "brightnessDepth",
        "frameBuffer",
    }
)
_FRAME_BUFFER_KEYS = frozenset({"flags", "framebuffer"})


def _api_int(value: Any) -> int:
    """Return ``value`` when it is a plain integer (not a bool)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"expected an integer, got {value!r}")
    return int(value)


def _enum_or_int[E: IntEnum](enum_cls: type[E], value: Any) -> E | int:
    """Return the enum member for ``value``, or the raw int when unknown."""
    value = _api_int(value)
    try:
        return enum_cls(value)
    except ValueError:
        return value


@dataclass(frozen=True, kw_only=True)
class ColorSequenceFrame:
    """One segment of a ``color-sequence-v2`` slot.

    ``cct`` is a kelvin value (raw: unsigned 16-bit little-endian) and
    ``white_brightness`` the white channel level, 0-100 like ``brightness``
    (raw: one byte holding the same number). The app's pattern editor never
    sets them; they are carried through unchanged.
    """

    red: int
    green: int
    blue: int
    #: Segment brightness, 0-100 (0 turns the segment off and keeps its colour).
    brightness: int = 100
    cct: int = 0
    white_brightness: int = 0
    #: REST keys this library does not model, kept so emit is lossless.
    extra: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_api(cls, data: Mapping[str, Any]) -> Self:
        """Build a frame from one REST ``framebuffer`` entry."""
        return cls(
            red=_api_int(data["r"]),
            green=_api_int(data["g"]),
            blue=_api_int(data["b"]),
            brightness=_api_int(data["colorBrightness"]),
            cct=_api_int(data.get("cct", 0)),
            white_brightness=_api_int(data.get("whiteBrightness", 0)),
            extra={k: v for k, v in data.items() if k not in _FRAME_KEYS},
        )

    @classmethod
    def from_tuple(cls, value: Sequence[int]) -> Self:
        """Build a frame from ``(red, green, blue)`` or ``(red, green, blue, brightness)``."""
        if len(value) not in (3, 4):
            raise ValueError(f"expected (r, g, b) or (r, g, b, brightness): {value!r}")
        return cls(
            red=value[0],
            green=value[1],
            blue=value[2],
            brightness=value[3] if len(value) == 4 else 100,
        )

    def to_api(self) -> dict[str, Any]:
        """Return the REST ``framebuffer`` entry for this frame."""
        return {
            **self.extra,
            "r": self.red,
            "g": self.green,
            "b": self.blue,
            "colorBrightness": self.brightness,
            "cct": self.cct,
            "whiteBrightness": self.white_brightness,
        }


@dataclass(kw_only=True)
class ColorSequenceV2Feature(AferoFeature):
    """One per-segment pattern slot (``color-sequence-v2`` / ``custom-N``).

    ``frames`` holds one entry per segment, first segment first. Trail and
    Remix are bits of ``sequence_flags``. ``sequence_id``, ``version``,
    ``header_flags`` and ``frame_flags`` are carried through unchanged so that
    parse then emit is lossless. Effect numbers the library does not know stay
    plain ``int`` values.
    """

    frames: tuple[ColorSequenceFrame, ...]
    motion_effect: ColorSequenceMotionEffect | int = ColorSequenceMotionEffect.STEADY
    motion_speed: int = 50
    brightness_effect: ColorSequenceBrightnessEffect | int = (
        ColorSequenceBrightnessEffect.STEADY
    )
    brightness_speed: int = 50
    brightness_depth: int = 100
    #: REST ``frameBuffer.flags`` (raw header byte 10); meaning unknown.
    frame_flags: int = 0
    sequence_id: int = 0
    version: int = 1
    header_flags: int = 0
    #: REST ``sequenceFlags``; see :attr:`trail` and :attr:`remix`.
    sequence_flags: int = 0
    #: Top-level REST keys this library does not model.
    extra: Mapping[str, Any] = field(default_factory=dict)
    #: ``frameBuffer`` REST keys this library does not model.
    frame_buffer_extra: Mapping[str, Any] = field(default_factory=dict)

    @property
    def trail(self) -> bool:
        """Return whether the "Trail" option is on."""
        return bool(self.sequence_flags & COLOR_SEQUENCE_TRAIL_FLAG)

    @property
    def remix(self) -> bool:
        """Return whether the "Remix" option is on."""
        return bool(self.sequence_flags & COLOR_SEQUENCE_REMIX_FLAG)

    @property
    def api_value(self) -> dict[str, dict[str, Any]]:
        """Value to send to Afero API."""
        return {
            "color-sequence-v2": {
                **self.extra,
                "id": self.sequence_id,
                "version": self.version,
                "headerFlags": self.header_flags,
                "sequenceFlags": self.sequence_flags,
                "motionEffect": int(self.motion_effect),
                "motionSpeed": self.motion_speed,
                "brightnessEffect": int(self.brightness_effect),
                "brightnessSpeed": self.brightness_speed,
                "brightnessDepth": self.brightness_depth,
                "frameBuffer": {
                    **self.frame_buffer_extra,
                    "flags": self.frame_flags,
                    "framebuffer": [frame.to_api() for frame in self.frames],
                },
            }
        }

    @classmethod
    def from_api_value(
        cls,
        value: Any,
        function_instance: str | None,
    ) -> Self | None:
        """Parse a REST state value; return ``None`` when it is malformed."""
        try:
            body = value["color-sequence-v2"]
            frame_buffer = body["frameBuffer"]
            return cls(
                function_class="color-sequence-v2",
                function_instance=function_instance,
                frames=tuple(
                    ColorSequenceFrame.from_api(frame)
                    for frame in frame_buffer["framebuffer"]
                ),
                motion_effect=_enum_or_int(
                    ColorSequenceMotionEffect, body["motionEffect"]
                ),
                motion_speed=_api_int(body["motionSpeed"]),
                brightness_effect=_enum_or_int(
                    ColorSequenceBrightnessEffect, body["brightnessEffect"]
                ),
                brightness_speed=_api_int(body["brightnessSpeed"]),
                brightness_depth=_api_int(body["brightnessDepth"]),
                frame_flags=_api_int(frame_buffer.get("flags", 0)),
                sequence_id=_api_int(body.get("id", 0)),
                version=_api_int(body.get("version", 1)),
                header_flags=_api_int(body.get("headerFlags", 0)),
                sequence_flags=_api_int(body.get("sequenceFlags", 0)),
                extra={k: v for k, v in body.items() if k not in _SEQUENCE_KEYS},
                frame_buffer_extra={
                    k: v for k, v in frame_buffer.items() if k not in _FRAME_BUFFER_KEYS
                },
            )
        except (KeyError, TypeError, AttributeError):
            return None


@dataclass(kw_only=True)
class ColorIndividualFeature(AferoFeature):
    """Active ``color-sequence-v2`` slot (``color-individual`` / ``custom``)."""

    slot: str
    slots: list[str]

    @property
    def api_value(self) -> str:
        """Value to send to Afero API."""
        return self.slot


@dataclass(kw_only=True)
class ColorTemperatureFeature(AferoFeature):
    """Represent Current temperature Feature."""

    temperature: int
    supported: list[int]
    prefix: str = ""

    @property
    def api_value(self) -> str:
        """Value to send to Afero API."""
        return f"{self.temperature}{self.prefix}"


class CurrentPositionEnum(Enum):
    """Enum with available current position modes."""

    LOCKED = "locked"
    LOCKING = "locking"
    UNKNOWN = "unknown"
    UNLOCKED = "unlocked"
    UNLOCKING = "unlocking"

    @classmethod
    def _missing_(cls, value):
        return cls.UNKNOWN


@dataclass(kw_only=True)
class CurrentPositionFeature(AferoFeature):
    """Represents the current position of the lock."""

    position: CurrentPositionEnum

    @property
    def api_value(self) -> str:
        """Value to send to Afero API."""
        return self.position.value


@dataclass(kw_only=True)
class CurrentTemperatureFeature(AferoFeature):
    """Represents the current temperature."""

    temperature: float

    @property
    def api_value(self) -> float:
        """Value to send to Afero API."""
        return round(self.temperature, 1)


@dataclass(kw_only=True)
class DimmingFeature(AferoFeature):
    """Represent Current temperature Feature."""

    brightness: int
    supported: list[int]

    @property
    def api_value(self) -> int:
        """Value to send to Afero API."""
        return self.brightness


@dataclass(kw_only=True)
class BrightnessPresetsFeature(DimmingFeature):
    """Brightness exposed by the device as named presets (``brightness-presets``).

    ``brightness`` is a percentage like :class:`DimmingFeature`, so callers can
    treat it as a normal dimmer; the API receives the preset name instead.
    """

    #: Preset name to the percentage it represents (e.g. ``low`` -> 33).
    presets: dict[str, int]
    #: Preset name to the inclusive ``(low, high)`` percentages the device maps
    #: to it. Brightness outside every range snaps to the preset with the
    #: closest percentage.
    ranges: dict[str, tuple[int, int]]

    def preset_for(self, brightness: float) -> str:
        """Return the preset name a brightness percentage selects."""
        for name, (low, high) in self.ranges.items():
            if low <= brightness <= high:
                return name
        return min(self.presets, key=lambda name: abs(self.presets[name] - brightness))

    def snap(self, brightness: float) -> int:
        """Return the percentage of the preset a brightness percentage selects."""
        return self.presets[self.preset_for(brightness)]

    @property
    def api_value(self) -> str:
        """Value to send to Afero API."""
        return self.preset_for(self.brightness)


@dataclass(kw_only=True)
class DirectionFeature(AferoFeature):
    """Represent Current Fan direction Feature."""

    forward: bool

    @property
    def api_value(self) -> str:
        """Value to send to Afero API."""
        return "forward" if self.forward else "reverse"


@dataclass(kw_only=True)
class EffectFeature(AferoFeature):
    """Represent the current effect."""

    effect: str
    effects: dict[str, set[str]]

    @property
    def api_value(self) -> str:
        """Canonical effect value; multi-state emission uses ``iter_afero_values``."""
        return self.effect

    def iter_afero_values(self) -> list[AferoValueEmission]:
        """Emit ordered color-sequence states for the selected effect."""
        seq_key = next(
            (
                effect_group
                for effect_group, effects in self.effects.items()
                if self.effect in effects
            ),
            None,
        )
        if seq_key is None:
            return []
        preset_val = self.effect if self.is_preset(self.effect) else seq_key
        states = [
            AferoValueEmission(self.function_class, "preset", preset_val),
        ]
        if seq_key != "preset":
            states.append(AferoValueEmission(self.function_class, seq_key, self.effect))
        return states

    def is_preset(self, effect: str) -> bool:
        """Determine if the current state is a preset effect."""
        return effect in self.effects.get("preset", ())


@dataclass(kw_only=True)
class HVACModeFeature(AferoFeature):
    """Represent HVAC Mode Feature."""

    mode: str | None
    previous_mode: str | None
    supported_modes: set[str]
    modes: set[str]

    @property
    def api_value(self) -> str | None:
        """Value to send to Afero API."""
        return self.mode


@dataclass(kw_only=True)
class ModeFeature(AferoFeature):
    """Represent Current Fan mode Feature."""

    mode: str | None
    modes: set[str]

    @property
    def api_value(self) -> str | None:
        """Value to send to Afero API."""
        return self.mode


@dataclass(kw_only=True)
class NumbersFeature(AferoFeature):
    """Represents a numeric value."""

    value: float
    min: float
    max: float
    step: float
    name: str | None
    unit: str | None

    @property
    def api_value(self) -> float:
        """Value to send to Afero API."""
        return self.value


@dataclass(kw_only=True)
class OnFeature(AferoFeature):
    """Represent `On` Feature object as used by various Afero resources."""

    on: bool

    @property
    def api_value(self) -> str:
        """Value to send to Afero API."""
        return "on" if self.on else "off"


@dataclass(kw_only=True)
class OpenFeature(AferoFeature):
    """Represent `Open` Feature object."""

    open: bool

    @property
    def api_value(self) -> str:
        """Value to send to Afero API."""
        return "on" if self.open else "off"


@dataclass(kw_only=True)
class PositionFeature(AferoFeature):
    """Represent a position (e.g. blinds where 100 is fully open).

    ``min`` / ``max`` / ``step`` come from the device's function definition.
    """

    position: int
    min: int = 0
    max: int = 100
    step: int = 1

    def snap(self, position: float) -> int:
        """Return the nearest position the device accepts."""
        stepped = self.min + round((position - self.min) / self.step) * self.step
        return max(self.min, min(self.max, stepped))

    @property
    def api_value(self) -> int:
        """Value to send to Afero API."""
        return self.position


@dataclass(kw_only=True)
class PresetFeature(AferoFeature):
    """Represent the current preset."""

    enabled: bool

    @property
    def api_value(self) -> str:
        """Value to send to Afero API."""
        return "enabled" if self.enabled else "disabled"


@dataclass(kw_only=True)
class SecuritySensorConfigFeature(AferoFeature):
    """Represent the current security sensor configuration."""

    sensor_id: int
    chirpMode: int  # noqa: N815
    triggerType: int  # noqa: N815
    bypassType: int  # noqa: N815
    key_name: str

    @property
    def api_value(self) -> dict[str, dict[str, int]]:
        """Value to send to Afero API."""
        return {
            self.key_name: {
                "chirpMode": self.chirpMode,
                "triggerType": self.triggerType,
                "bypassType": self.bypassType,
            }
        }


@dataclass(kw_only=True)
class SelectFeature(AferoFeature):
    """Represent available options and currently selected."""

    selected: str
    selects: set[str]
    name: str

    @property
    def api_value(self) -> str:
        """Value to send to Afero API."""
        return self.selected


@dataclass(kw_only=True)
class SecuritySystemDisarmPin(AferoFeature):
    """Represent the disarm pin feature."""

    pin: int

    @property
    def api_value(self) -> str:
        """Value to send to Afero API."""
        return str(self.pin)


@dataclass(kw_only=True)
class SecuritySensorSirenFeature(AferoFeature):
    """Represent the current state of the siren."""

    result_code: int | None
    command: int | None

    @property
    def api_value(self) -> dict[str, dict[str, int | None]] | None:
        """Value to send to Afero API."""
        if self.result_code is None and self.command is None:
            return None
        return {
            "security-siren-action": {
                "resultCode": self.result_code,
                "command": self.command,
            }
        }


@dataclass(kw_only=True)
class SpeedFeature(AferoFeature):
    """Represent Current Fan speed Feature."""

    speed: int
    speeds: list[str]

    @property
    def api_value(self) -> str:
        """Value to send to Afero API."""
        return percentage_to_ordered_list_item(self.speeds, self.speed)


@dataclass(kw_only=True)
class TargetTemperatureFeature(AferoFeature):
    """Represents the target temperature for auto."""

    value: float
    min: float
    max: float
    step: float

    @property
    def api_value(self) -> float:
        """Value to send to Afero API."""
        return self.value
