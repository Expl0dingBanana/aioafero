Lights
======

``bridge.lights`` owns ``Light`` models for on/off, dimming, color, color temperature,
and effects. Split main/trim zones appear as separate ``Light`` resources (see
:doc:`../device_splitting`).

Night-light color-mode
----------------------

Some fixtures (e.g. Hampton Bay Penrose) expose ``night-light`` as a ``color-mode``
value with the ``no-brightness`` category hint. That is distinct from any nightlight
*sequence* effect.

* ``"night-light" in Light.color_modes`` — capability check
* ``Light.color_mode_hints`` / ``color_mode_has_hint()`` — API category hints
* ``set_state(..., color_mode="night-light")`` — omit brightness; select mode before
  power when turning on from off (aborting if that PUT fails); never send a
  color-mode change with turn-off. Leave night-light with a separate
  ``set_state(..., color_mode=...)`` while on, or ``set_state(on=False)``.


Brightness presets
------------------

Some lights (e.g. the Grand Duchess Christmas tree) have no numeric ``brightness``
function and instead expose a ``brightness-presets`` category such as ``low`` /
``medium`` / ``high``. Since 9.5.0 these are dimmable like any other light:

* ``Light.dimming`` is a
  :class:`~aioafero.v1.models.features.BrightnessPresetsFeature` (a
  ``DimmingFeature`` subclass), so ``Light.supports_dimming`` and
  ``Light.brightness`` work as usual, in percent.
* Each preset's percentage comes from its device value (``presets``, e.g.
  ``low`` → 33); ``dimming.supported`` lists only those percentages.
* ``set_state(..., brightness=…)`` snaps to the preset whose range contains the
  value (``ranges``), or the nearest preset otherwise, and sends the preset name.
  ``dimming.preset_for(pct)`` / ``dimming.snap(pct)`` show what a value would pick.

A light with a numeric ``brightness`` function ignores ``brightness-presets`` and
behaves as before. Presets without a numeric device value disable this mapping.


Per-segment patterns (``color-sequence-v2``)
--------------------------------------------

Segmented strips such as the EcoSmart ``AL-TP-RGBICTW-1`` (20 segments) have three
pattern slots, ``custom-1`` to ``custom-3`` (the app's "Edit Pattern" screen, shown
in its "String Lights" tab). Since 9.6.0 they are parsed and writable, and the
active slot can be switched. Lights without these functions are unchanged
(``color_sequence_v2`` is empty and ``color_individual`` is ``None``).

* ``Light.color_sequence_v2`` — slot instance →
  :class:`~aioafero.v1.models.features.ColorSequenceV2Feature`: ``frames`` (one
  :class:`~aioafero.v1.models.features.ColorSequenceFrame` per segment: ``red``,
  ``green``, ``blue``, ``brightness`` 0-100), ``motion_effect``
  (:class:`~aioafero.v1.models.features.ColorSequenceMotionEffect`),
  ``motion_speed`` 1-100, ``brightness_effect``
  (:class:`~aioafero.v1.models.features.ColorSequenceBrightnessEffect`),
  ``brightness_speed`` 1-100, ``brightness_depth`` 0-100, and ``trail`` /
  ``remix`` (bits 1 and 0 of ``sequence_flags``, the cloud's ``sequenceFlags``).
  ``frame_flags`` (the cloud's ``frameBuffer.flags``) is kept as a plain integer;
  its meaning is unknown.
* ``Light.color_individual`` — the active slot
  (:class:`~aioafero.v1.models.features.ColorIndividualFeature`): ``slot`` and
  the light's ``slots``; ``Light.active_color_sequence_v2`` returns that slot's
  feature and ``Light.supports_color_sequence_v2`` the capability.
* The slot is shown while ``color-mode`` is ``individual``.

.. code-block:: python

   from aioafero.v1.models.features import ColorSequenceMotionEffect

   # One (r, g, b) or (r, g, b, brightness) tuple per segment: 20 on this strip.
   colors = [(255, 0, 0)] * 10 + [(0, 0, 255, 50)] * 10
   await bridge.lights.set_color_sequence_v2(
       light.id,
       "custom-1",
       frames=colors,
       motion_effect=ColorSequenceMotionEffect.ROTATE_RIGHT,
       motion_speed=30,
   )
   await bridge.lights.activate_color_sequence_v2(light.id, "custom-2")

``activate_color_sequence_v2`` sends power on (when the light is off),
``color-mode`` ``individual`` and ``color-individual`` = the slot in one update.
A slot the light does not list is ignored (logged).

``set_color_sequence_v2`` keeps any field left as ``None``, always writes the whole
slot (never suppressed by the cache) and, unless ``activate=False``, sends power on,
``color-mode`` ``individual`` and ``color-individual`` = the slot in the same
update. ``frames`` takes tuples as above or
:class:`~aioafero.v1.models.features.ColorSequenceFrame` objects. The frame count
must match the slot's current length; values out of range raise ``ValueError``
(non-integers raise ``TypeError``).

Each frame also carries ``cct`` (kelvin) and ``white_brightness`` (0-100). The app's
pattern editor never sets them; they are kept unchanged on write unless ``frames``
passes ``ColorSequenceFrame`` objects, which are written as given. Their visible
effect on the strip has not been documented yet. Effect numbers outside the known
enums are kept as plain ``int`` values. Conclave pushes of the raw slot attributes
are decoded into the same model (see :doc:`../conclave`).


Dual-channel RGB+WW fixtures
----------------------------

Fixtures with separate ``color`` and ``white`` brightness channels (RGBCW strips,
flushmounts, and similar) always stay one combined ``Light``. Capability is detected
from the device; aioafero does not split color/white into separate light resources.
Integrations that want dual entities create them themselves.

Combined fixtures expose:

* ``Light.channels`` — map of instance name → ``LightChannel`` (brightness + on)
* ``Light.is_dual_channel``
* ``Light.channel_brightness(name)`` / ``Light.channel_on(name)``
* ``Light.dimming`` — overall brightness (usually ``primary``)

Color/white toggles are tracked on ``Light.channels`` only — they are not cloned
into Switch resources.

See ``is_dual_channel_rgb_fixture``. True multi-zone fixtures (main/trim) still
split into separate lights; see ``get_split_instances``.

**Color modes:** Afero exposes ``color-mode`` values such as ``color``,
``white``, ``sequence``, and (on these fixtures) ``mixed``.
``mixed`` is a single color-mode controller that keeps both the RGB and white
drivers active together — not a separate HA entity, and not the same idea as
``is_dual_channel`` (which describes the hardware: independent color/white
brightness and toggles).

**Writing:** ``set_state`` routes dimming by command context on combined fixtures
(RGB → ``color``, CCT → ``white``). Pass ``channel="color"|"white"`` to toggle that
channel (instead of primary power) and to route brightness to that channel when
``color_mode`` is omitted. Turning a channel **off** moves ``color-mode`` to the
remaining channel when one is still on (so leaving ``mixed`` becomes exclusive
``color`` or ``white``). Exclusive ``color`` / ``white`` color-mode requests
resolve to ``mixed`` when another channel is already on (``LightChannel.on is True``),
so the PUT does not shut off the other driver. Unknown ``channel`` values are ignored
(with a log) rather than falling through to primary power.

Controller
----------

.. autoclass:: aioafero.v1.controllers.light.LightController
   :members:
   :show-inheritance:
   :inherited-members: get_device, subscribe, items
   :no-index:

Model
-----

.. autoclass:: aioafero.v1.models.light.LightChannel
   :members:
   :no-index:

.. autoclass:: aioafero.v1.models.light.Light
   :members:
   :show-inheritance:
   :no-index:
