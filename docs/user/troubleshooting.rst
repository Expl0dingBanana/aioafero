Troubleshooting
===============

Device shows incorrect model
----------------------------

Afero does not always report enough metadata for automatic classification.
Open a PR against ``src/aioafero/device.py`` and update ``AferoDevice.__post_init__``
so the device maps to the correct ``device_class``.

Device is missing or does not update
------------------------------------

Look for ``Unable to load``, ``Unable to update`` or ``Unable to split`` in the log. The
cloud sent a value that aioafero does not expect. Other devices are not affected. If a
device cannot be split, all its parts are unavailable. The error is logged once, until the device is fine again. It is tried again when there is new
data: with the next poll or push, or for a device that was never loaded at the latest with
the next discovery (``discovery_interval``, an hour by default). Please open a bug report
with the log and an anonymized dump of the device.

A device does not do what you ask
---------------------------------

Set the ``aioafero`` logger to ``DEBUG``, use the control once, and look for ``Request
kwargs`` after ``Making request [put]``. ``values`` lists exactly what was sent. Compare
it with the functions in a dump of the device:

* The value is not what you asked for, or nothing was sent: this is a bug in aioafero.
* The value is right, but the device does nothing: change the same setting in the app,
  take another dump, and compare the two. The device may need another value or function.
* ``Invalid update provided`` follows: the cloud refused the request.

Please add the log lines and the dumps to the bug report.

Slow or stale updates
---------------------

The API rate-limits requests. Concurrent clients (phone app, Home Assistant, scripts)
compete for the same quota. Reduce polling frequency with ``polling_interval`` or
limit concurrent integrations.

No log output when debugging
----------------------------

aioafero does not attach logging handlers. In a standalone script, configure the stdlib
logger before raising levels — for example ``logging.basicConfig(level=logging.INFO)`` and
``logging.getLogger("aioafero").setLevel(logging.DEBUG)``. See :doc:`examples`.
Integrations such as Home Assistant configure ``aioafero`` loggers via their own logging
setup.

Authentication failures
-----------------------

* ``InvalidAuth`` — credentials or refresh token rejected. Run a full login again with
  ``v1.AferoAuth.for_login`` and replace the stored ``refresh_token`` (see :doc:`auth`).
* ``OTPRequired`` / ``InvalidOTP`` — during setup, the account emailed a one-time code.
  Collect it from the user and call ``auth.submit_otp`` on the same ``v1.AferoAuth``
  instance (aioafero does not read email; see :doc:`auth`).
* ``ExceededMaximumRetries`` — the API kept answering 429/503/504 and the bridge gave up
  after its automatic retries. Usually transient; try again later or poll less often.

Incorrect split-device state
----------------------------

Split entities share a parent metadevice ID for API updates. Ensure integrations use
each model's ``update_id`` (not ``id``) when debugging state writes. See
:doc:`device_splitting`.
