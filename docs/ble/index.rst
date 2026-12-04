=====================================
Afero BLE "softhub" — what we learned
=====================================

.. note::

   **Purpose and scope.** This chapter is interoperability and security
   research, performed only on devices and Afero/Hubspace accounts the authors
   own, to document how the platform works for ``aioafero`` and the Home
   Assistant community. It records findings — it is **not** a tool or guide for
   defeating any protection measure. As shown below, the platform permits no
   local/offline control, and nothing here (no keys, no working bypass) would
   enable it. Every identifier shown is a public protocol value; no private
   keys, credentials, or account secrets are included. "Afero" and "Hubspace"
   are used nominatively to identify the systems studied; the authors are not
   affiliated with or endorsed by either.

This chapter records a reverse-engineering investigation into whether
``aioafero`` can talk to Afero/Hubspace devices directly over Bluetooth LE —
and in particular whether that could give **local** (LAN-only / offline)
control, independent of the Afero cloud.

It is written for the next person who picks this up. Read the TL;DR first; it
will probably save you weeks.

.. contents::
   :local:
   :depth: 2


TL;DR
=====

- **Local / offline control of an Afero device is not possible.** It is not a
  missing reverse-engineering step — it is how the system is built. Afero's
  model is strictly *device → hub → cloud*. There is no local control path.
- A "soft hub" (the phone app's built-in hub, an Afero Secure Hub, or a
  self-hosted Developer Hub) is a **transparent BLE ↔ cloud relay**. During a
  device session it performs **no cryptography**: the Afero cloud is the real
  Bluetooth peer and the hub just copies opaque frames between the BLE GATT
  link and its cloud (Conclave) connection.
- Therefore ``aioafero`` *can* act as a soft hub, but only as a **cloud-coupled
  BLE bridge** (useful for reaching a **BLE-only** device that has no Wi-Fi),
  never as a local controller. Every command still round-trips to Afero.
- The only cryptographic thing a soft hub ever does is a **one-time cloud
  registration**: it generates its own P-256 identity and signs one value to
  bind itself to the account. An exploratory ``aioafero`` implementation of
  this (``SoftHubRegistrar``) was built during the investigation and verified
  to work end-to-end, then removed (see `State of the code`_).

If your goal is offline control, stop here. If your goal is "let Home Assistant
be the Afero hub for a BLE-only device," read on.


Afero's architecture
====================

Every connected Afero device requires a **hub** to reach the cloud (confirmed
by Afero's own developer docs, e.g. *StandaloneHub*). A hub — whether the Afero
Secure Hub, the phone app's embedded soft hub, or the self-hosted Developer Hub
— is a **bridge to the Afero cloud**, not an autonomous controller. Every
public Home Assistant integration for Hubspace is ``iot_class: cloud_polling``
for the same reason.

"Offline" in the Afero docs always means *device unreachable*, never a local
control mode. Hubspace devices expose no local protocol (no Zigbee / Z-Wave /
Matter / Thread / ESPHome), so there is nothing to talk to locally.


The soft hub is a pure relay
============================

The central finding. When the phone app provisions or talks to a Bluetooth
device, the app does **not** run the secure protocol itself — it relays it.

This was proven by instrumenting the phone's native ``libhubby`` with Frida
during a live provisioning:

- ``ECDSA_do_sign`` / ``KSPSession::SignData`` / ``EVP_DigestSign`` fired
  **zero times** in the phone during the whole handshake.
- Every handshake frame appeared in plaintext at ``libhubby``'s relay API
  (``kiban::HubConclave::HandleDeviceWrite`` for cloud→device,
  ``kiban::HubConclave::SendDeviceMessage`` for device→cloud).
- The finished handshake **signature arrived from the cloud** as a relay frame
  and the phone merely wrote those bytes to the device over BLE.

So the cloud is the Bluetooth peer. It chooses the hub's session ephemeral,
holds the signing key, performs the key-exchange ECDH, and encrypts/decrypts
**every** control-channel frame. The hub holds no device key and reads nothing;
it copies bytes. The ~300 ms gap you see between the device's key message and
the hub's reply is the cloud round-trip.


The KSP BLE protocol (reference)
================================

Enough of the on-wire protocol to recognise what you are relaying. Afero calls
it **KSP** ("kiban" is the internal name; the GATT service UUID ends
``…af af 5a 7a``).

GATT channels
-------------

MTU-20 chunked. Handles are per-connection; the UUIDs are stable:

.. list-table::
   :header-rows: 1
   :widths: 25 25 50

   * - Purpose
     - Char (TX → RX)
     - Notes
   * - Negotiation
     - ``fffc`` → ``fffb``
     - handshake (cleartext, signed)
   * - Control
     - ``fffe`` → ``fffd``
     - attribute set/get, AES-128-GCM
   * - Setup / Wi-Fi
     - ``fe02`` → ``fe01``
     - onboarding (SecretMessage)
   * - Flow-control
     - ``fe04`` / ``fe03``
     - 6-byte credit acks

Frame format
------------

On the **negotiation channel** (``fffc`` / ``fffb``) each BLE frame is cleartext:
``LE16(total_len) ‖ msgType(1) ‖ counter(1) ‖ body``. Message types seen in the
handshake: ``0x01`` GET-STARTLINK, ``0x15`` / ``0x16`` the two AUTH-000 blobs,
``0x17`` the binding signature, ``0x18`` / ``0x19`` done. The **control**
channel is encrypted and uses a different layout
(``LE16 ‖ LE32(seq) ‖ ciphertext ‖ 6-byte tag``); see :doc:`protocol-reference`.

The handshake
-------------

Observed, in order (direction is the relay direction)::

    dev → cloud   fffb   0400010031ff                 GET-STARTLINK
    cloud → dev   fffc   0x15  AUTH-000 (344 B)        cloud identity + ephemeral
    dev → cloud   fffb   0x16  AUTH-000 (274 B)        device identity + ephemeral
    cloud → dev   fffc   0x17  (64-B signature)        cloud signs the binding
    dev/cloud            0x18 / 0x19                   done

Both AUTH-000 blobs carry an on-curve P-256 point (an identity / signer cert) at
offset 18, and the session ephemeral at offset 146. Those offsets count from the
``msgType`` byte; the AUTH-000 blob itself begins two bytes later (after
``msgType`` and ``counter``), so they are offsets 16 and 144 *within the blob*.
:doc:`protocol-reference` lists the blob-relative offsets.

The binding signature (``0x17``) is::

    0x17 = ECDSA-P256( SHA256( device_ephemeral ‖ softhub_ephemeral ) )

signed by the key at offset 18 of the **cloud's** AUTH-000 blob. That key is a
**constant Afero signer certificate** (public X starts ``d3c5ae4f…``): it is
byte-identical across different soft hubs and is embedded by the cloud into
every association blob, selected by ``signerId`` (observed ``23040``). Its
private key is in **neither client binary searched** (``libhubby.so`` and the
Flutter ``libapp.so``), which is why the cloud — not the hub — signs.

Control channel
---------------

After the handshake, ``fffe``/``fffd`` carry attribute traffic as
AES-128-GCM with a **6-byte tag and no AAD**. The key schedule splits the raw
ECDH secret directly (``aes_key = S[0:16]``, ``iv_base = S[20:32]``; the IV's
low 32 bits carry a per-frame sequence). This is documented for completeness,
but **a relay hub never needs it** — the cloud holds the key and the frames
pass through encrypted.


The Conclave device-relay protocol
==================================

This is the actual job of a soft hub: bridge BLE GATT ↔ the cloud's Conclave
stream. The messages (captured in plaintext at ``libhubby``'s API) are:

- ``channelId`` is the **BLE characteristic UUID16**: ``0xfffc`` = 65532,
  ``0xfffb`` = 65531, ``0xfffe`` = 65534, ``0xfffd`` = 65533.
- ``data`` is the **full BLE frame including its LE16 length prefix**, hex.

.. code-block:: text

   cloud → device  (write this to the GATT char):
     {"id": <deviceId>, "requestId": <int>, "timestampMs": <ms>,
      "payload": {"channelId": <uuid16>, "data": "<hexframe>"}}

   device → cloud  (a GATT notification the hub forwards):
     {"id": <deviceId>, "payload": {"channelId": <uuid16>, "data": "<hexframe>"}}

   discovery:   up {"id": ["<deviceId>"]}
                down {"peripherals": [{"id": "<deviceId>", "linkable": true}]}
   status:      up {"id": <deviceId>,
                    "status": {"visible", "rssi", "flags", "dirty",
                               "rebooted", "connectable"}}
   attribute:   {"id": <deviceId>, "attribute": {"id": 65009, "data": "<hex>"}}

A relay implementation connects BLE (subscribing to ``fffb``/``fffd``/…), opens
Conclave as the registered soft hub, and shuttles these frames. No crypto.


Soft hub registration (the one thing the hub signs)
===================================================

Before a device will trust a soft hub, the hub must be registered on the
account. This is a cloud-only REST flow (plain HTTPS to ``api2.afero.net``) in
which the hub generates a P-256 identity and signs one value:

#. ``POST /v1/softDeviceAssociations`` (anonymous) ``{"version", "signerId"}``
   → ``associationId``.
#. ``POST /v1/accounts/{accountId}/devices`` (authenticated, account bearer)
   ``{"associationId"}`` — a long-poll that advances the state machine; runs
   concurrently with the key exchange.
#. Poll ``GET /v1/softDeviceAssociations/{id}/stage``; on
   ``serviceAssociationData`` POST the hub's public key to
   ``…/deviceAssociationData`` and an ECDSA proof to ``…/deviceKeysSignature``
   (both hex-ASCII text bodies), then poll to ``complete``.

The signature is ``ECDSA-SHA256`` over the hub's pubkey ‖ the server pubkey,
with the hub's **own** identity key. That is the full extent of the hub's
cryptography — it proves "I am a hub on this account" and is unrelated to any
device.

The investigation implemented and verified this as ``SoftHubRegistrar``: it
reached ``complete`` with a real account-bound soft-hub device record. That
code was removed with the rest of the exploratory package (see
`State of the code`_).


What a working aioafero soft hub would require
==============================================

Only two things, neither cryptographic beyond registration:

#. **Register** — generate a P-256 identity and run the registration flow. This
   was built and verified during the investigation (``SoftHubRegistrar``) and
   then removed.
#. **Relay** — connect the device over BLE (e.g. ``bleak``), open Conclave as
   the registered hub, and copy frames per the relay protocol above.

The one remaining engineering unknown is the **Conclave wire encoding** of the
device-relay messages — i.e. how the JSON shapes above ride ``aioafero``'s
existing Conclave channel (see :doc:`../user/conclave`). That is mapping, not
reverse-engineering; the payload semantics are fully known.

The byte-level detail for all of the above — GATT map, handshake frames,
AUTH-000 layout, control-channel crypto, message formats and the registration
flow — is collected in :doc:`protocol-reference`.

**Reality check:** the result is a cloud-coupled bridge. It only adds value for
**BLE-only** devices (no Wi-Fi), where the cloud cannot otherwise reach the
device and Home Assistant can serve as the hub. For Wi-Fi devices the existing
cloud integration already controls them directly, so the BLE relay adds
nothing.


State of the code
=================

The shipped library contains **no BLE code**. During the investigation an exploratory
``aioafero.v1.ble`` package was written, but it was **removed** once the relay
finding showed it could only ever be a cloud-coupled bridge (no local control),
and because much of it assumed a model that turned out to be wrong. It is not
part of the shipped library. For the record, what it contained:

- **Sound (reflected the real protocol):** a soft-hub registration flow,
  verified end-to-end (``SoftHubRegistrar``, see
  `Soft hub registration (the one thing the hub signs)`_), plus
  protocol encoders and the control-channel crypto primitives, which match
  :doc:`protocol-reference`.
- **Based on the superseded "hub does the BLE crypto locally" model:** a local
  negotiation path (signed key-share + ECDH) and its transport. The relay
  finding shows the cloud performs the handshake, so a real soft hub does
  **not** negotiate locally — it relays.

Anyone resuming this work should start from :doc:`protocol-reference` rather
than reconstruct that package: the registration flow and the relay shapes are
the reusable parts, and the local-handshake code was a dead end.


How this was established (methodology)
======================================

For anyone re-checking the claims:

- **Protocol capture:** Android BLE HCI snoop + a transparent man-in-the-middle
  for the cloud side (see :doc:`../mitm/index`). A proxy breaks BLE discovery
  and hits cert pinning, so the reliable technique is **Frida with the proxy
  off**, hooking the TLS ``SSL_write``/``SSL_read`` and the
  ``kiban::HubConclave`` relay methods inside ``libhubby`` to read plaintext
  before it is encrypted.
- **Signature scheme:** recovered offline by brute-forcing which public key and
  preimage verify the captured ``0x17`` (exactly one combination does), then
  cross-validated against a fresh live provisioning.
- **"Pure relay":** confirmed by the cloud-originated signature frame plus the
  complete absence of local signing calls during provisioning.

The working captures, scratch probes and a running worklog were kept outside
the repo during the investigation; this document is the distilled, checked-in
record.
