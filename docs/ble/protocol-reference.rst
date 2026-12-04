=================================
Afero KSP BLE protocol reference
=================================

Byte-level reference for Afero's **KSP** Bluetooth stack (internal name
"kiban"). It is the companion to :doc:`index`, which explains *why* a soft hub
cannot give local control; this page is the on-wire detail for anyone reading a
capture or deciding what a relay would have to move.

It was recovered by static reverse-engineering of the phone's native
``libhubby.so`` (P-256 / OpenSSL, aarch64) cross-checked against live Frida
captures of a real provisioning. Everything here describes bytes on the wire —
a relay hub never has to *produce* any of it except the registration in
`Soft hub registration`_.

.. note::

   **Scope.** Interoperability and security research on the authors' own
   devices and accounts; see :doc:`index` for the full purpose-and-scope note.
   The values below are public protocol constants and ``<placeholders>`` — no
   private keys, credentials, or account secrets. This documents how to *decode*
   the protocol, not how to forge or bypass it: the binding signature key is
   cloud-held and is not reproducible from anything here.

.. contents::
   :local:
   :depth: 2


GATT channel map
================

Service base UUID ``7a5aXXXX-6469-7575-454c-426e6162696b`` (the tail is ASCII
"kiban"). All channels are MTU-20 chunked. GATT handles are assigned
per-connection; the 16-bit UUIDs are stable:

.. list-table::
   :header-rows: 1
   :widths: 25 25 50

   * - Purpose
     - Char (TX → RX)
     - Direction of each char
   * - Negotiation
     - ``fffc`` → ``fffb``
     - ``fffc`` hub→device, ``fffb`` device→hub
   * - Control
     - ``fffe`` → ``fffd``
     - ``fffe`` hub→device, ``fffd`` device→hub
   * - Setup / Wi-Fi
     - ``fe02`` → ``fe01``
     - onboarding only
   * - Flow-control
     - ``fe04`` / ``fe03``
     - 6-byte credit acks

The flow-control ack is 6 bytes, ``0400ea00`` followed by the little-endian
16-bit UUID of the notify characteristic being acknowledged (e.g. ``fdff`` acks
``fffd``, ``fbff`` acks ``fffb``). That trailer is the UUID, **not** a GATT
handle. The consumer app-acks each notify characteristic it drains.


The device session is a relay
=============================

The hub never interprets KSP frames. It copies them verbatim between a BLE
characteristic and the Afero cloud over the Conclave stream. The relay messages
below were captured in plaintext at ``libhubby``'s ``kiban::HubConclave`` API.

Conclave device-relay messages
------------------------------

- ``channelId`` in the relay JSON is the **BLE characteristic UUID16**:
  ``0xfffc`` = 65532 (negotiation, hub→device), ``0xfffb`` = 65531
  (negotiation, device→hub), ``0xfffe`` = 65534 (control, hub→device),
  ``0xfffd`` = 65533 (control, device→hub).
- ``data`` is the **full BLE KSP frame including its LE16 length prefix**, hex.

.. code-block:: text

   cloud → device   (HubConclave::HandleDeviceWrite — hub writes to the char):
     {"id": <deviceId>, "requestId": <int>, "timestampMs": <ms>,
      "payload": {"channelId": <uuid16>, "data": "<hexframe>"}}

   device → cloud   (HubConclave::SendDeviceMessage — hub forwards a notify):
     {"id": <deviceId>, "payload": {"channelId": <uuid16>, "data": "<hexframe>"}}

   discovery:   up   {"id": ["<deviceId>"]}
                down {"peripherals": [{"id": "<deviceId>", "linkable": true}]}
   status:      up   {"id": <deviceId>,
                      "status": {"visible", "rssi", "flags", "dirty",
                                 "rebooted", "connectable"}}
   attribute:        {"id": <deviceId>, "attribute": {"id": 65009, "data": "<hex>"}}

The KSP record layer is transport-agnostic: the identical bytes ride BLE GATT
and the Conclave channel. ``aioafero`` already speaks Conclave for its own
subscribe path (see :doc:`../user/conclave`).

The handshake
-------------

Observed clean sequence. Directions are relay directions; the ``data`` shown
has the 2-byte LE16 length prefix stripped to a frame body ``F``.

.. code-block:: text

   dev → cloud  fffb  01 ..             GET-STARTLINK (0400010031ff)   virgin device initiates
   cloud → dev  fffc  15 ..             0x15 AUTH-000 (344-B frame)    cloud identity + hub ephemeral
   dev → cloud  fffb  16 ..             0x16 AUTH-000 (274-B frame)    device identity + device ephemeral
   cloud → dev  fffc  17 ‖ <64-B sig>   0x17 binding signature (66 B)  cloud signs the binding
   dev / cloud        18 .. / 19 ..     done

Within the frame body ``F`` of each AUTH-000 message (``F[0]`` is ``msgType``,
``F[1]`` is ``counter``, so the AUTH-000 blob begins at ``F[2]`` and blob offset
``n`` equals ``F[n+2]`` — e.g. blob offset 16 is ``F[18]``):

- **0x15** (hub blob): signer ``A = F[18:82]`` is the **constant Afero signer**
  (public X starts ``d3c5ae4f…``); the hub's session ephemeral is ``F[146:210]``.
- **0x16** (device blob): ``A = F[18:82]`` is the device's own per-device
  subkey; the device's session ephemeral is ``F[146:210]``.
- **0x17**: ``sig = F[2:66]`` (ECDSA ``r‖s``), and

  .. code-block:: text

     0x17 = ECDSA-P256( SHA256( device_ephemeral ‖ hub_ephemeral ) )

  verified by the signer ``A`` of the **0x15** blob — i.e. signed by the
  ``d3c5ae4f`` signer.

The ``d3c5ae4f`` signer is a **constant Afero signer certificate** selected by
``signerId`` (observed ``23040``). It is byte-identical across different soft
hubs and is embedded by the cloud into every association blob; its private key
is in **neither client binary searched** (``libhubby.so`` and the Flutter
``libapp.so``), which is why the cloud — never the hub — produces the signature.

After the handshake, the control channel (``fffe`` / ``fffd``) carries AES-GCM
frames (see `Control channel crypto`_). Those are the cloud reading and writing
device attributes; the hub relays them opaquely because it never holds the key.


Wire reference
==============

Enough to decode a capture. A relay hub produces none of this except the
registration signature.

AUTH-000 blob
-------------

The blob begins with ASCII ``"AUTH-000"``. Offsets are within the blob:

.. code-block:: text

   Cloud / registration form (406 B, from serviceAssociationData — no ephemeral):
     hdr16 ‖ A[16:80] ‖ B[80:144] ‖ C[144:214] ‖ D[214:278] ‖ E[278:342] ‖ F[342:406]

   BLE form (342 B — ephemeral spliced in, E/F dropped):
     hdr16 ‖ A[16:80] ‖ B[80:144] ‖ MIDDLE[144:208] ‖ C[208:278] ‖ D[278:342]

- ``hdr16`` = ``"AUTH-000"`` (8) ‖ ``52d1a95e`` (4) ‖ ``105a`` (2) ‖ ``0100`` (2).
- ``A`` = identity subkey — the constant ``d3c5ae4f`` signer in the hub/cloud
  blob, a per-device key in the device blob.
- ``C`` = ``105aa5d1a95e`` (6) ‖ ``G`` pubkey (64).
- ``MIDDLE`` = the per-session **ephemeral pubkey** (X‖Y); present only in the
  BLE form.
- ``E`` = the device **static identity (leaf) pubkey**, at blob offset 278 in
  the cloud form. This is the ``serverPublic`` the registration signature
  commits to.
- Signatures are all ECDSA P-256 / SHA-256: ``B`` = ``G`` signs
  ``SHA256(hdr ‖ A)``; ``D`` = a baked-in Afero signer signs ``SHA256(C)``;
  ``F`` = ``A`` signs ``E``. Trust chain: **SIGNER → G → A → E**.

.. note::

   Two different keys both get called a "signer", so pin the names down.
   **SIGNER** is the baked-in root trust anchor (the 20-byte signer IDs in
   `Trust model and identities`_); it signs ``D`` and is never sent in full.
   ``A`` is the mid-chain, per-``signerId`` association key — the ``d3c5ae4f``
   key that signs the ``0x17`` binding. Wherever this page says "the constant
   Afero signer" it means ``A``, not the root SIGNER.

Control channel crypto
----------------------

Performed by the cloud and relayed opaquely; documented for decoding captures.

- **Key schedule (no KDF):** from the 32-byte handshake ECDH secret ``S``,
  ``aes_key = S[0:16]`` (AES-128) and ``iv_base = S[20:32]`` (12 B).
  ``S[16:20]`` is unused.
- **Cipher:** AES-128-GCM, **no AAD**, **6-byte (truncated) tag**. The ``IV`` is
  ``iv_base`` with its trailing 32 bits (big-endian) replaced by
  ``(u32(iv_base[8:12]) + seq) mod 2^32``, where ``seq`` is the frame's LE32.
- **Sequence directions:** hub→device (``fffe``) starts ``0x00010000``;
  device→hub (``fffd``) starts ``0x00000001``; each increments by one. Decrypt
  using each frame's own LE32 ``seq``.
- **Frame:** ``LE16(total_len) ‖ LE32(seq) ‖ ciphertext ‖ tag[6]``, where
  ``total_len = plaintext_len + 10``.
- **Session persistence:** the cloud/hub side can cache a session as
  ``key(16) ‖ iv_base(12) ‖ tx_seq_LE32(4)`` and resume a quick reconnect with
  no handshake. A factory-reset and re-add forces a fresh handshake.

KSP message formats
-------------------

Plaintext inside the control channel. Base header:
``LE16(total_plaintext_len - 2) ‖ msgType(1) ‖ requestId(1)`` (``requestId`` is
echoed in the reply). ``attributeId`` and ``value`` use the **same numeric
attribute namespace as the Afero cloud**.

- **SET ``0x0B``:** header ‖ ``attributeId`` (LE16) ‖ ``valueLen`` (LE16) ‖
  ``value``.
- **UPDATE ``0x0D``** (device → app notify): header ‖ ``attributeId`` (LE16) ‖
  ``State`` (1) ‖ ``Reason`` (1) ‖ ``valueLen`` (LE16) ‖ ``value``. ``State``
  and ``Reason`` precede ``valueLen``.
- Other message types seen: ``Linking`` ``0x01``, AUTH-000 key material
  ``0x15`` / ``0x16``, binding ``0x17``, done ``0x18`` / ``0x19``; plus Get,
  AppAck, Heartbeat, Ota\*, SetupMode, Error, SharedSecret, Media\*.

Setup channel (``fe02`` / ``fe01``)
-----------------------------------

Onboarding only.

- ``GET(0xf8)`` → the device returns its setup / QR code and self-identifies.
- A **SecretMessage** is JSON ``{"key": hex, "iv": hex}`` (random). This keys
  **only** the ``fe02`` setup channel (Wi-Fi credential wrapping) — it is **not**
  the control-channel key. Wi-Fi scan results come back as
  ``[{"s": SSID, "b": rssi, "S": secure, "c": _}, …]``.

.. warning::

   **Open question — not characterized here.** How the ``SecretMessage``
   ``{key, iv}`` itself reaches the device was not captured in this
   investigation (the owned device was onboarded without the Wi-Fi flow). If
   that bootstrap key rides anything weaker than the encrypted control channel,
   the Wi-Fi credentials wrapped under it would be exposed to a passive BLE
   sniffer during onboarding. Anyone extending this work should capture the
   ``fe02`` exchange and settle it before trusting BLE Wi-Fi provisioning.


Trust model and identities
===========================

- The **device** authenticates the peer by verifying the AUTH-000 signer chain
  (SIGNER → G → A → E) against baked-in 20-byte Afero signer IDs; an unknown
  signer yields "unsupported signer id". The ``0x17`` binding proves the peer
  holds the ``d3c5ae4f`` signer key — which the **cloud** holds — so the device
  is really authenticating the Afero cloud, with the hub only as transport.
- The **hub** has its own static P-256 identity, generated locally. It is used
  **only** for registration (below) to bind the hub to the account; it is not
  the key that signs any device handshake.


Soft hub registration
======================

The one thing a hub actually signs. A stage-polling state machine over plain
HTTPS to ``api2.afero.net``, implemented and verified end-to-end by
``SoftHubRegistrar``, which reaches ``complete`` with an account-bound device
record.

#. Generate a P-256 static identity.
#. **Anonymous** ``POST /v1/softDeviceAssociations`` — JSON
   ``{"version": 3, "signerId": 23040}``, ``User-Agent: af-softhub/…``, no
   ``Authorization`` → ``{"associationId", "stage": {"type": "pendingScan"}}``.
   Every ``softDeviceAssociations`` sub-call is anonymous and carries
   ``{associationId}`` in the path.
#. **Authenticated, concurrent** ``POST /v1/accounts/{accountId}/devices``
   ``{"associationId": "<id>"}`` (account bearer). A server-side long-poll that
   advances ``pendingScan → serviceAssociationData`` and then blocks for the key
   exchange; it returns the device record (200) or a benign 408. This call is
   required — the anonymous create never leaves ``pendingScan`` on its own.
#. Poll ``GET /v1/softDeviceAssociations/{id}/stage``:

   - ``serviceAssociationData``: ``{"associationData": "<hex>"}`` — the hex
     begins ``415554482D303030`` ("AUTH-000"); the cloud is handing over the
     AUTH-000 cert blob.
   - then ``signatureValid`` → ``complete`` (holds the device record and
     ``conclaveAccessDetails``).
#. On ``serviceAssociationData``, **anonymous**
   ``POST …/{id}/deviceAssociationData`` — ``text/plain`` body = hex-ASCII of
   the hub's 64-byte pubkey ``X‖Y``.
#. Then **anonymous** ``POST …/{id}/deviceKeysSignature`` — ``text/plain`` body
   = hex-ASCII of the 64-byte ECDSA ``r‖s`` over
   ``SHA256(hubPub X‖Y ‖ serverPub X‖Y)``, where ``serverPub`` is the AUTH-000
   leaf ``E`` at blob offset 278.

.. note::

   Naming trap: ``serviceAssociationData`` (from GET ``/stage``) is the
   cloud → hub AUTH-000 blob, while ``deviceAssociationData`` (the hub's POST)
   is the hub's own pubkey.


Security observations
=====================

Recording the BLE control-channel crypto exposed a few weak choices:

- a **6-byte truncated GCM tag** (only ~2^48 forgery resistance), and
- **no AAD** and **no KDF** — the raw ECDH secret is split directly into key and
  IV base (see `Control channel crypto`_).

These are observations about the on-wire protocol, not a usable attack on this
library: the session keys are held **cloud-side**, derived from an ephemeral the
cloud chooses, so a passive BLE sniffer cannot recover them and there is no
local-control foothold to exploit. They are noted because the same Afero stack
is used in physical-access products (e.g. locks), where the weak tag and the
open ``SecretMessage`` delivery question (see the setup-channel section above)
matter more. Any vulnerability in the ``aioafero`` library itself should go
through the disclosure process in the repository's ``SECURITY.md`` (a private
GitHub Security Advisory); weaknesses in Afero's own firmware or protocol are
upstream and out of scope for this repository.


Historical pitfalls (don't re-chase)
====================================

Dead ends from the investigation, kept so nobody re-runs them:

- **There is no TLS on the BLE path.** Early traces showed TLS-1.2 PRF activity
  (master secret, key expansion, 16-byte-tag GCM). That was always the cloud
  Conclave / REST sockets, never BLE. Frida hooks crypto, not GATT, so cloud TLS
  looked like a BLE handshake.
- **The "two 148-byte standalone key-share" model was wrong** — a Frida-hook
  artifact. The ephemerals actually ride *inside* each side's AUTH-000 (the
  ``MIDDLE`` field), with a separate ``0x17`` binding signature.
- **The hub does not sign or derive the control key.** The long-held assumption
  that the hub performs the handshake locally was disproven by the relay
  capture; see :doc:`index`.
- A ``SecretMessage`` is not the control key, and the ``HmacSha256`` primitive
  is for advertisement authentication, not the session key.
