Security sensors
================

.. autoclass:: aioafero.v1.controllers.security_system_sensor.SecuritySystemSensorController
   :members:
   :show-inheritance:
   :inherited-members: get_device, subscribe, items
   :no-index:

``chirpMode``, ``triggerType`` and ``bypassType`` are numbers in the cloud, without a
list of what they mean. A number that aioafero has no name for is shown as, for example,
``Unknown (3)``. It is in ``selects`` only while the sensor has it, and is kept when
another setting changes. Please open an issue if you know what it does.

``tampered`` and ``triggered`` are on for every value except zero, as nobody knows that
another value is safe.

If the state of a sensor cannot be read, only that sensor is unavailable (``available``
is ``False``) until it can be. If only its settings cannot be read, its alerts still
work. Both are logged as an error that names the sensor.
