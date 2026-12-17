# SPDX-FileCopyrightText: 2021 Melissa LeBlanc-Williams for Adafruit Industries
#
# SPDX-License-Identifier: MIT
"""I2C Classes for RP2040s with u2if firmware"""
from .rp2040_u2if import rp2040_u2if


class I2C:
    """I2C Base Class for RP2040 u2if"""

    # For each I2C port Blinka offers on this board, the pins (SDA, SCL) the
    # u2if firmware gives that port, from its board_config.h. List only the
    # ports Blinka offers: a port does not belong here just because
    # board_config.h has it. The SDA and SCL pins pick the port. A board
    # without this table picks its port in _port(), and setting up the port
    # frees any NeoPixel pin, since Blinka's u2if driver does not know the
    # port's pins.
    PORT_PINS = {}

    def __init__(self, scl, sda, *, frequency=100000):
        self._index = self._port(scl, sda)
        rp2040_u2if.i2c_set_port(self._index)
        rp2040_u2if.i2c_configure(frequency, pins=self.PORT_PINS.get(self._index))

    def _port(self, scl, sda):
        """The I2C port on these pins."""
        for index, pins in self.PORT_PINS.items():
            if pins == (sda.id, scl.id):
                return index
        raise ValueError("I2C not found on specified pins.")

    def scan(self):
        """Perform an I2C Device Scan"""
        rp2040_u2if.i2c_set_port(self._index)
        return rp2040_u2if.i2c_scan()

    # pylint: disable=unused-argument
    def writeto(self, address, buffer, *, start=0, end=None, stop=True):
        """Write data from the buffer to an address"""
        rp2040_u2if.i2c_set_port(self._index)
        rp2040_u2if.i2c_writeto(address, buffer, start=start, end=end)

    def readfrom_into(self, address, buffer, *, start=0, end=None, stop=True):
        """Read data from an address and into the buffer"""
        rp2040_u2if.i2c_set_port(self._index)
        rp2040_u2if.i2c_readfrom_into(address, buffer, start=start, end=end)

    def writeto_then_readfrom(
        self,
        address,
        buffer_out,
        buffer_in,
        *,
        out_start=0,
        out_end=None,
        in_start=0,
        in_end=None,
        stop=False,
    ):
        """Write data from buffer_out to an address and then
        read data from an address and into buffer_in
        """
        rp2040_u2if.i2c_set_port(self._index)
        rp2040_u2if.i2c_writeto_then_readfrom(
            address,
            buffer_out,
            buffer_in,
            out_start=out_start,
            out_end=out_end,
            in_start=in_start,
            in_end=in_end,
        )

    # pylint: enable=unused-argument


class I2C_Pico(I2C):
    """I2C Class for Pico u2if"""

    PORT_PINS = {0: (4, 5), 1: (14, 15)}


class I2C_Feather(I2C):
    """I2C Class for Feather u2if"""

    PORT_PINS = {1: (2, 3)}


class I2C_Feather_CAN(I2C):
    """I2C Class for Feather EPD u2if"""

    PORT_PINS = {1: (2, 3)}


class I2C_Feather_EPD(I2C):
    """I2C Class for Feather EPD u2if"""

    PORT_PINS = {1: (2, 3)}


class I2C_Feather_RFM(I2C):
    """I2C Class for Feather EPD u2if"""

    PORT_PINS = {1: (2, 3)}


class I2C_QTPY(I2C):
    """I2C Class for QT Py 2if"""

    PORT_PINS = {0: (24, 25), 1: (22, 23)}


class I2C_ItsyBitsy(I2C):
    """I2C Class for ItsyBitsy u2if"""

    PORT_PINS = {1: (2, 3)}


class I2C_MacroPad(I2C):
    """I2C Class for MacroPad u2if"""

    # Blinka's u2if driver does not know this board's bus pins, so bus setup
    # frees any NeoPixel pin.

    def _port(self, scl, sda):
        if scl.id == 21 and sda.id == 20:
            return 0
        raise ValueError("I2C not found on specified pins.")


class I2C_QT2040_Trinkey(I2C):
    """I2C Class for QT2040 Trinkey u2if"""

    PORT_PINS = {0: (16, 17)}


class I2C_KB2040(I2C):
    """I2C Class for KB2040 u2if"""

    PORT_PINS = {0: (12, 13)}


class I2C_Radxa_X4(I2C):
    """I2C Class for Radxa X4 u2if"""

    # Blinka's u2if driver does not know this board's bus pins, so bus setup
    # frees any NeoPixel pin.

    def _port(self, scl, sda):
        if scl.id == 29 and sda.id == 28:
            return 0
        if scl.id == 19 and sda.id == 18:
            return 1
        raise ValueError("I2C not found on specified pins.")
