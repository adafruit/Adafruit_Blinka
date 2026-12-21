.. SPDX-FileCopyrightText: 2026 Limor Fried for Adafruit Industries
..
.. SPDX-License-Identifier: MIT

Implementation notes
====================

Platform dependency rules
-------------------------

To add a CPython backend dependency, edit
``src/adafruit_blinka/platform_dependencies.json``:

1. Add the Python import name to ``packages`` with a pip requirement, for
   example ``"Adafruit_BBIO": {"requirement": "Adafruit_BBIO>=1.2.4"}``.
2. Add that import name to the ``packages`` list of the platform that needs it
   (in this example, the ``AM33XX`` rule).

Blinka uses the first matching rule in ``platforms``. Rules match either a
PlatformDetect board flag or an exact chip ID. Put specific rules before
broader ones. The same requirement is used for startup checks and for install
guidance if the import fails. Unmatched imports keep their original error.

Set ``optional`` for a backend that isn't required at startup. A backend with
a Python version floor can specify ``minimum_python`` and a ``feature``
label. A platform can also declare ``aliases`` for alternate import names
without checking those names at startup.

Hardware backend loading
------------------------

Importing ``digitalio.DigitalInOut`` or Raspberry Pi ``pwmio.PWMOut`` does not
load the corresponding GPIO or native PWM backend. The backend is loaded when
an output object is constructed instead. This lets CircuitPython libraries
import those classes for type annotations without requiring an unused backend.

Creating a GPIO or PWM object still requires its platform dependencies, and
missing or unsupported dependencies retain their installation guidance.
``board`` startup checks only required dependencies. On Raspberry Pi,
importing ``neopixel_write`` checks the selected optional NeoPixel backend
and reports manual setup guidance before any NeoPixel GPIO is opened.

An import is therefore not a GPIO/PWM availability check. Code that chooses a
fallback by catching an error from ``import digitalio`` or Raspberry Pi
``import pwmio`` must also handle errors when constructing ``DigitalInOut`` or
``PWMOut``.

Supervisor
----------

Blinka provides the read-only ``supervisor.runtime.usb_connected`` property on
CPython. It polls the Linux USB device controller bound to Blinka's
``usb_hid`` gadget. It is true only if the controller reports ``configured``,
not merely because a cable is attached. It returns false on non-Linux
systems, when the controller state is unavailable, or when the kernel
reports suspension through the controller's ``gadget/suspended`` attribute.
If that path is absent (including on older kernels with a different sysfs
layout), Blinka falls back to the controller state. Linux may retain
``configured`` after the host clears its configuration. The result is not a
guarantee that the next HID write will succeed.

Importing ``supervisor`` does not configure a gadget or import ``usb_hid``.
Programs using Adafruit CircuitPython HID may now wait for USB enumeration
when constructing a USB HID device. Supply a finite ``timeout`` if the program
must not wait indefinitely. Other CircuitPython supervisor APIs, including
VM reload and terminal management, are not implemented.

With a compatible version of the optional Adafruit Blinka Displayio package,
``supervisor.runtime.display`` selects the primary display in the current Python
process. It starts as ``None``. Assign an active Displayio display to select it,
or assign ``None`` to clear the selection without closing the display. Deinitializing
the selected display clears it automatically. Creating a display does not select
it. Blinka does not route Python's terminal output to the selected display or
preserve it after the process exits.

Reading the property with an older Displayio package, or with no Displayio
loaded, returns ``None``. Accessing the property does not import Displayio.

Blinka's ``supervisor`` is unrelated to the Python process-manager package of
the same name. Use separate virtual environments if both are needed.

MCP2222 USB bridge
------------------

Install Microchip's transport library alongside Blinka::

    pip3 install Adafruit-Blinka "pymcp2222>=1.0.1.7"

Set ``BLINKA_MCP2222=1`` before importing ``board``. MCP2222 support provides
``board.SCL``, ``board.SDA``, and ``board.G0`` through ``board.G5`` for I2C and
digital GPIO with push-pull outputs and input pull-ups. Open-drain outputs and
the other alternate pin functions are not implemented by this backend.

Scans and empty writes probe an address by writing one ``0x00`` byte, as in
MCP2221 scans; MCP2222 does not support address-only writes. Check that attached
devices tolerate this probe. The vendor library and OS must be able to access
the MCP2222 USB interface.

SPI
~~~

Use ``board.SPI()`` or ``busio.SPI(board.SCK, board.MOSI, board.MISO)``.
All four SPI modes are supported with 8-bit, MSB-first transfers. Supported
clock rates are 187.5 kHz, 375 kHz, 750 kHz, 1.5 MHz, 3 MHz, 6 MHz, and 12 MHz.
Requests round down to a supported rate, with a minimum of 187.5 kHz;
``spi.frequency`` reports the actual rate. Each transfer supports up to 65535
bytes, including sliced buffers and full-duplex ``write_readinto``.

The MCP2222 requires a hardware chip select, so SPI reserves **G4/CS0**.
Leave G4 disconnected from peripherals and use another GPIO, such as G0, with
``adafruit_bus_device.spi_device.SPIDevice`` for their chip select. This keeps
the peripheral selected across multiple SPI calls even though the unused
hardware CS toggles for each transfer. G4 cannot be used through ``digitalio``
while SPI is active; ``spi.deinit()`` restores its previous configuration.
