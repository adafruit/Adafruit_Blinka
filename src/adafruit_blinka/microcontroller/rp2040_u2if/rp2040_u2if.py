# SPDX-FileCopyrightText: 2021 Melissa LeBlanc-Williams for Adafruit Industries
#
# SPDX-License-Identifier: MIT
"""Helper class for use with RP2040 running u2if firmware"""
# https://github.com/execuc/u2if

import math
import os
import time
import warnings
import hid

# Picks the board when more than one with the same USB VID and PID is plugged in
SERIAL_NUMBER_VARIABLE = "BLINKA_U2IF_SERIAL_NUMBER"

# Use to set delay between reset and device reopen. if negative, don't reset at all
RP2040_U2IF_RESET_DELAY = float(os.environ.get("RP2040_U2IF_RESET_DELAY", 1))

_HID_RECOVERY = (
    "Restart the program, which resets the board. If RP2040_U2IF_RESET_DELAY "
    "is negative, unplug the board and plug it back in instead."
)


def _same_serial_number(first, second):
    """Compare USB serial numbers, ignoring case and a leading 0x.

    Windows reports a serial port's serial number from the device instance ID,
    in capitals, so the u2if "0xE661..." can come back as "0XE661...".
    """

    def normalize(serial_number):
        serial_number = (serial_number or "").strip().upper()
        return serial_number[2:] if serial_number.startswith("0X") else serial_number

    return normalize(first) != "" and normalize(first) == normalize(second)


# pylint: disable=import-outside-toplevel,too-many-branches,too-many-statements
# pylint: disable=too-many-arguments,too-many-function-args, too-many-public-methods
# pylint: disable=too-many-instance-attributes


class RP2040_u2if:
    """Helper class for use with RP2040 running u2if firmware"""

    # MISC
    RESP_OK = 0x01
    # Reply status for a command the firmware does not have
    RESP_UNKNOWN_COMMAND = 0xFF
    SYS_RESET = 0x10

    # Writes larger than this many bytes go over the USB serial (CDC) port.
    STREAM_THRESHOLD = 3 * 64
    # Seconds to wait for the immediate reply to a stream announcement.
    STREAM_ANNOUNCE_TIMEOUT = 2.0
    # Seconds to wait for the reply to a NeoPixel pin setup command.
    SETUP_REPLY_TIMEOUT = 2.0
    # Seconds to wait for the reply to any other command. A command moves at
    # most one report of data (62 bytes) on the bus, about 0.5 s at most even
    # at the slowest I2C clock the RP2040 can make, so the rest is left for
    # clock stretching.
    REPLY_TIMEOUT = 2.0
    # Seconds added to twice the expected bus time when waiting for completion.
    STREAM_TIMEOUT_MARGIN = 2.0

    # GPIO
    GPIO_INIT_PIN = 0x20
    GPIO_SET_VALUE = 0x21
    GPIO_GET_VALUE = 0x22

    # ADC
    ADC_INIT_PIN = 0x40
    ADC_GET_VALUE = 0x41

    # I2C
    I2C0_INIT = 0x80
    I2C0_DEINIT = 0x81
    I2C0_WRITE = 0x82
    I2C0_READ = 0x83
    I2C0_WRITE_FROM_UART = 0x84
    I2C0_WRITE_THEN_READ = 0x85
    I2C1_INIT = I2C0_INIT + 0x10
    I2C1_DEINIT = I2C0_DEINIT + 0x10
    I2C1_WRITE = I2C0_WRITE + 0x10
    I2C1_READ = I2C0_READ + 0x10
    I2C1_WRITE_FROM_UART = I2C0_WRITE_FROM_UART + 0x10
    I2C1_WRITE_THEN_READ = I2C0_WRITE_THEN_READ + 0x10

    # SPI
    SPI0_INIT = 0x60
    SPI0_DEINIT = 0x61
    SPI0_WRITE = 0x62
    SPI0_READ = 0x63
    SPI0_WRITE_FROM_UART = 0x64
    SPI1_INIT = SPI0_INIT + 0x10
    SPI1_DEINIT = SPI0_DEINIT + 0x10
    SPI1_WRITE = SPI0_WRITE + 0x10
    SPI1_READ = SPI0_READ + 0x10
    SPI1_WRITE_FROM_UART = SPI0_WRITE_FROM_UART + 0x10

    # WS2812B (LED)
    WS2812B_INIT = 0xA0
    WS2812B_DEINIT = 0xA1
    WS2812B_WRITE = 0xA2
    WS2812B_TOO_MANY_PIXELS = 0x01  # error codes in a refused write's reply
    WS2812B_BUSY = 0x02
    # The firmware sends 24 bits per pixel at 800 kHz. The strip shows the data
    # once the line has been low for at least 280 us (WS2812B datasheet).
    NEOPIXEL_PIXEL_TIME = 24 / 800_000
    NEOPIXEL_LATCH_TIME = 0.0003
    # Seconds to keep retrying a write the firmware refuses as busy.
    NEOPIXEL_BUSY_TIMEOUT = 0.1

    # PWM
    PWM_INIT_PIN = 0x30
    PWM_DEINIT_PIN = 0x31
    PWM_SET_FREQ = 0x32
    PWM_GET_FREQ = 0x33
    PWM_SET_DUTY_U16 = 0x34
    PWM_GET_DUTY_U16 = 0x35
    PWM_SET_DUTY_NS = 0x36
    PWM_GET_DUTY_NS = 0x37

    def __init__(self):
        self._vid = None
        self._pid = None
        self._serial_number = None
        self._hid = None
        self._opened = False
        self._i2c_index = None
        self._spi_index = None
        self._serial = None
        self._serial_unavailable = False
        self._spi_baudrate = None  # sizes the streamed-write completion timeout
        self._neopixel_pin = None  # the pin the firmware drives NeoPixels on
        self._neopixel_ready_at = 0.0  # when the strip has shown the last write
        self._uart_rx_buffer = None
        # False while a reply is owed: after a timeout or an interruption it
        # could still arrive and be taken as the reply to a later command.
        self._hid_in_sync = True

        self.FLAG_I2C_NO_WRITE_THEN_READ_AVAILABLE = False

    def _hid_send(self, report, reply_owed):
        """Write one command report.

        With reply_owed, the session counts as out of sync until the reply is
        read. A command that times out or is interrupted leaves it so, and
        every later command raises, because the late reply would be taken as
        the reply to a later command.
        """
        if not self._hid_in_sync:
            raise OSError(
                "u2if: an earlier command timed out or was interrupted, so the "
                "board's replies can no longer be matched to commands. " + _HID_RECOVERY
            )
        if reply_owed:
            self._hid_in_sync = False
        # first byte is report ID, which =0
        # remaing bytes = 64 byte report data
        # https://github.com/libusb/hidapi/blob/083223e77952e1ef57e6b77796536a3359c1b2a3/hidapi/hidapi.h#L185
        self._hid.write(b"\0" + report + b"\0" * (64 - len(report)))

    def _hid_xfer(self, report, response=True):
        """Perform HID Transfer

        With response, returns the 64-byte reply, or raises TimeoutError if
        none arrives within REPLY_TIMEOUT seconds.
        """
        if response:
            return self._hid_request(report, self.REPLY_TIMEOUT)
        self._hid_send(report, False)
        return None

    def _hid_request(self, report, timeout, completion_follows=False):
        """Send a command and return its reply, matched by ID, within timeout
        seconds.

        A streamed write's announcement reply and its completion report share
        one ID. With completion_follows, an accepted announcement leaves the
        session out of sync until _hid_completion() reads the completion.
        """
        self._hid_send(report, True)
        resp = self._hid_read_until(report[0], timeout)
        self._hid_in_sync = not (completion_follows and resp[1] == self.RESP_OK)
        return resp

    def _hid_completion(self, report_id, timeout):
        """Read a streamed write's completion report within timeout seconds."""
        resp = self._hid_read_until(report_id, timeout)
        self._hid_in_sync = True
        return resp

    def _hid_read_until(self, report_id, timeout):
        """Read HID reports until one with report_id arrives, skipping others.

        timeout is in seconds. Raises TimeoutError when the deadline passes.
        """
        deadline = time.monotonic() + timeout
        while True:
            remaining_ms = int((deadline - time.monotonic()) * 1000)
            if remaining_ms <= 0:
                raise TimeoutError(
                    f"u2if: no 0x{report_id:02X} report within {timeout:.1f} s"
                )
            # hidapi returns an empty list when the timeout expires
            resp = self._hid.read(64, remaining_ms)
            if resp and resp[0] == report_id:
                return resp

    def _stream_port(self):
        """The CDC port for streamed writes, or None to use HID instead.

        A failure is remembered, and warned about once, so later writes go
        straight to HID.
        """
        if self._serial is None and not self._serial_unavailable:
            problem = self._open_serial()
            if problem is not None:
                self._serial_unavailable = True
                warnings.warn(f"u2if: large writes will use HID ({problem}).")
        return self._serial

    def _set_write_timeout(self, timeout):
        """Set the CDC port's write timeout only when it changes.

        pyserial reconfigures an open port on every set, even to the same
        value. On Windows that took about 15 ms each time.
        """
        if self._serial.write_timeout != timeout:
            self._serial.write_timeout = timeout

    def _serial_write(self, buf, timeout):
        """Send stream data over the CDC port, giving up after timeout seconds.

        There is no flush(): it waits for the output to drain with no time
        limit. The firmware's completion report confirms delivery instead.
        """
        import serial

        port = self._serial
        # Whole seconds, so writes of other sizes at the same clock reuse the
        # timeout already set instead of reconfiguring the port.
        timeout = math.ceil(timeout)
        self._set_write_timeout(timeout)
        try:
            port.write(buf)
            if len(buf) % 64 == 0:
                # u2if firmware quirk: a transfer that is a multiple of 64 bytes
                # can be left pending, so add a byte. The firmware discards it.
                port.write(b"\x00")
        except serial.SerialTimeoutException as err:
            # The session stays out of sync: the firmware is left waiting for
            # the rest of the data, and would take the next write's data as
            # part of this one.
            raise TimeoutError(
                f"u2if: serial port took over {timeout} s to accept the data"
            ) from err

    def _stream_write(self, cmd_id, header, payload, timeout):
        """Announce a write over HID, send its data over CDC, wait for completion.

        timeout (seconds) bounds the serial write and, separately, the wait for
        the completion report.
        Returns None if the serial port can't be used (nothing was sent),
        otherwise whether the firmware reported success.
        """
        if self._stream_port() is None:
            return None
        self._serial.reset_output_buffer()
        resp = self._hid_request(
            bytes([cmd_id]) + header,
            self.STREAM_ANNOUNCE_TIMEOUT,
            completion_follows=True,
        )
        if resp[1] != self.RESP_OK:
            raise RuntimeError("u2if stream announce error")
        self._serial_write(payload, timeout)
        return self._hid_completion(cmd_id, timeout)[1] == self.RESP_OK

    def _reset(self):
        self._hid_xfer(bytes([self.SYS_RESET]), False)
        self._hid.close()
        time.sleep(RP2040_U2IF_RESET_DELAY)
        start = time.monotonic()
        while time.monotonic() - start < 5:
            try:
                self._open_hid()
            except OSError:
                time.sleep(0.1)
                continue
            return
        raise OSError("RP2040 u2if open error.")

    # ----------------------------------------------------------------
    # MISC
    # ----------------------------------------------------------------
    @staticmethod
    def _choose_board(vid, pid):
        """Return the USB serial number of the board to open, or None to open
        the only board with this USB VID and PID when it has no serial number.

        With more than one board of this USB ID plugged in, Blinka would open
        the first one it finds, which can change from run to run, and could
        use the serial port of a different board. BLINKA_U2IF_SERIAL_NUMBER
        picks the board instead. Without it, this raises.

        With one board, its serial number is kept too, so the reopen after the
        reset stays on it if another board is plugged in meanwhile.

        Only boards with this USB ID are counted. With boards of other types
        also plugged in, platformdetect chooses which type Blinka opens, so
        the same set of boards can fail on one run and open on the next.
        """
        boards = {device["path"]: device for device in hid.enumerate(vid, pid)}
        wanted = os.environ.get(SERIAL_NUMBER_VARIABLE, "").strip()
        if not wanted and len(boards) <= 1:
            only = next(iter(boards.values()), {})
            return only.get("serial_number") or None
        for device in boards.values():
            if _same_serial_number(device.get("serial_number"), wanted):
                return device["serial_number"]
        usb_id = f"{vid:04x}:{pid:04x}"
        if wanted:
            problem = (
                f"{SERIAL_NUMBER_VARIABLE} is {wanted}, but no u2if board with "
                f"USB ID {usb_id} has that serial number. Found:"
            )
        else:
            problem = (
                f"Found {len(boards)} u2if boards with USB ID {usb_id}. Set "
                f"{SERIAL_NUMBER_VARIABLE} to the serial number of the one to use:"
            )
        listed = "\n".join(
            f"  {device.get('product_string') or 'u2if'}, "
            f"serial number {device.get('serial_number') or '(none)'}"
            for device in boards.values()
        )
        raise RuntimeError(f"{problem}\n{listed}")

    def _open_hid(self):
        """Open the chosen board, or the only one with this USB VID and PID."""
        if self._serial_number:
            self._hid.open(self._vid, self._pid, self._serial_number)
        else:
            self._hid.open(self._vid, self._pid)

    def open(self, vid, pid):
        """Open HID interface for given USB VID and PID."""

        if self._opened:
            return
        self._serial_number = self._choose_board(vid, pid)
        self._vid = vid
        self._pid = pid
        self._hid = hid.device()
        self._open_hid()
        if RP2040_U2IF_RESET_DELAY >= 0:
            self._reset()
        self._opened = True

    # ----------------------------------------------------------------
    # GPIO
    # ----------------------------------------------------------------
    def gpio_init_pin(self, pin_id, direction, pull):
        """Configure GPIO Pin."""
        self._release_neopixel_pin(pin_id)
        self._hid_xfer(
            bytes(
                [
                    self.GPIO_INIT_PIN,
                    pin_id,
                    direction,
                    pull,
                ]
            )
        )

    def gpio_set_pin(self, pin_id, value):
        """Set Current GPIO Pin Value"""
        self._hid_xfer(
            bytes(
                [
                    self.GPIO_SET_VALUE,
                    pin_id,
                    int(value),
                ]
            )
        )

    def gpio_get_pin(self, pin_id):
        """Get Current GPIO Pin Value"""
        resp = self._hid_xfer(
            bytes(
                [
                    self.GPIO_GET_VALUE,
                    pin_id,
                ]
            ),
            True,
        )
        return resp[3] != 0x00

    # ----------------------------------------------------------------
    # ADC
    # ----------------------------------------------------------------
    def adc_init_pin(self, pin_id):
        """Configure ADC Pin."""
        self._release_neopixel_pin(pin_id)
        self._hid_xfer(
            bytes(
                [
                    self.ADC_INIT_PIN,
                    pin_id,
                ]
            )
        )

    def adc_get_value(self, pin_id):
        """Get ADC value for pin."""
        resp = self._hid_xfer(
            bytes(
                [
                    self.ADC_GET_VALUE,
                    pin_id,
                ]
            ),
            True,
        )
        return int.from_bytes(resp[3 : 3 + 2], byteorder="little")

    # ----------------------------------------------------------------
    # I2C
    # ----------------------------------------------------------------
    def i2c_configure(self, baudrate, pullup=False, pins=None):
        """Configure I2C. pins: the pins the firmware gives this port, if known."""
        if self._i2c_index is None:
            raise RuntimeError("I2C bus not initialized.")

        self._release_neopixel_bus_pins(pins)
        resp = self._hid_xfer(
            bytes(
                [
                    self.I2C0_INIT if self._i2c_index == 0 else self.I2C1_INIT,
                    0x00 if not pullup else 0x01,
                ]
            )
            + baudrate.to_bytes(4, byteorder="little"),
            True,
        )
        if resp[1] != self.RESP_OK:
            raise RuntimeError("I2C init error.")

    def i2c_set_port(self, index):
        """Set I2C port."""
        if index not in (0, 1):
            raise ValueError("I2C index must be 0 or 1.")
        self._i2c_index = index

    def _i2c_write(self, address, buffer, start=0, end=None, stop=True):
        """Write data from the buffer to an address"""
        if self._i2c_index is None:
            raise RuntimeError("I2C bus not initialized.")

        end = end if end else len(buffer)

        write_cmd = self.I2C0_WRITE if self._i2c_index == 0 else self.I2C1_WRITE
        stop_flag = 0x01 if stop else 0x00

        while (end - start) > 0:
            remain_bytes = end - start
            chunk = min(remain_bytes, 64 - 7)
            resp = self._hid_xfer(
                bytes([write_cmd, address, stop_flag])
                + remain_bytes.to_bytes(4, byteorder="little")
                + buffer[start : (start + chunk)],
                True,
            )
            if resp[1] != self.RESP_OK:
                raise RuntimeError("I2C write error")
            start += chunk

    def _i2c_read(self, address, buffer, start=0, end=None):
        """Read data from an address and into the buffer"""
        # TODO: support chunkified reads
        if self._i2c_index is None:
            raise RuntimeError("I2C bus not initialized.")

        end = end if end else len(buffer)

        read_cmd = self.I2C0_READ if self._i2c_index == 0 else self.I2C1_READ
        stop_flag = 0x01  # always stop
        read_size = end - start

        resp = self._hid_xfer(bytes([read_cmd, address, stop_flag, read_size]), True)
        if resp[1] != self.RESP_OK:
            raise RuntimeError("I2C write error")
        # move into buffer
        for i in range(read_size):
            buffer[start + i] = resp[i + 2]

    def _i2c_write_then_read(
        self, address, buffer_w, buffer_r, start_w=0, end_w=None, start_r=0, end_r=None
    ):
        """Write data to an address, then read data back and into the buffer,
        as one transaction. Raises NotImplementedError if the firmware does not
        have the command.
        """
        if self._i2c_index is None:
            raise RuntimeError("I2C bus not initialized.")

        end_w = end_w if end_w is not None else len(buffer_w)
        end_r = end_r if end_r is not None else len(buffer_r)

        write_then_read_cmd = (
            self.I2C0_WRITE_THEN_READ
            if self._i2c_index == 0
            else self.I2C1_WRITE_THEN_READ
        )

        stop_flag = 0x01  # always stop

        write_size = end_w - start_w
        read_size = end_r - start_r

        resp = self._hid_xfer(
            bytes([write_then_read_cmd, address, stop_flag, write_size, read_size])
            + bytes(buffer_w[start_w:end_w]),
            True,
        )
        if resp[1] == self.RESP_UNKNOWN_COMMAND:
            raise NotImplementedError("Firmware does not support I2C write_then_read")
        if resp[1] != self.RESP_OK:
            raise RuntimeError("I2C write_then_read error")
        # move into buffer
        for i in range(read_size):
            buffer_r[start_r + i] = resp[i + 2]

    def i2c_writeto(self, address, buffer, *, start=0, end=None):
        """Write data from the buffer to an address"""
        self._i2c_write(address, buffer, start, end)

    def i2c_readfrom_into(self, address, buffer, *, start=0, end=None):
        """Read data from an address and into the buffer"""
        self._i2c_read(address, buffer, start, end)

    def i2c_writeto_then_readfrom(
        self,
        address,
        out_buffer,
        in_buffer,
        *,
        out_start=0,
        out_end=None,
        in_start=0,
        in_end=None,
    ):
        """Write data from buffer_out to an address and then
        read data from an address and into buffer_in
        """
        if self._i2c_index is None:
            raise RuntimeError("I2C bus not initialized.")

        out_end = out_end if out_end is not None else len(out_buffer)
        in_end = in_end if in_end is not None else len(in_buffer)

        # The single command must fit in one 64-byte report: 5 header bytes
        # and up to 59 bytes to write. Its reply has 2 header bytes and up to
        # 62 bytes read. Larger or empty transfers use a separate write and
        # read, as on older firmware.
        fits = 0 < out_end - out_start <= 59 and 0 < in_end - in_start <= 62

        if fits and not self.FLAG_I2C_NO_WRITE_THEN_READ_AVAILABLE:
            try:
                self._i2c_write_then_read(
                    address,
                    out_buffer,
                    in_buffer,
                    start_w=out_start,
                    end_w=out_end,
                    start_r=in_start,
                    end_r=in_end,
                )
                return
            except NotImplementedError:
                # Older firmware does not have the command. Use a separate
                # write and read for this and later calls. Other errors, such
                # as a NACK, are raised: retrying would repeat the write.
                self.FLAG_I2C_NO_WRITE_THEN_READ_AVAILABLE = True
        self._i2c_write(address, out_buffer, out_start, out_end, False)
        self._i2c_read(address, in_buffer, in_start, in_end)

    def i2c_scan(self, *, start=0, end=0x79):
        """Perform an I2C Device Scan"""
        if self._i2c_index is None:
            raise RuntimeError("I2C bus not initialized.")
        found = []
        for addr in range(start, end + 1):
            # try a write
            try:
                self.i2c_writeto(addr, b"\x00\x00\x00")
            except RuntimeError:  # no reply!
                continue
            # store if success
            found.append(addr)
        return found

    # ----------------------------------------------------------------
    # SPI
    # ----------------------------------------------------------------
    def spi_configure(self, baudrate, pins=None):
        """Configure SPI. pins: the pins the firmware gives this port, if known."""
        if self._spi_index is None:
            raise RuntimeError("SPI bus not initialized.")

        self._release_neopixel_bus_pins(pins)
        resp = self._hid_xfer(
            bytes(
                [
                    self.SPI0_INIT if self._spi_index == 0 else self.SPI1_INIT,
                    0x00,  # mode, not yet implemented
                ]
            )
            + baudrate.to_bytes(4, byteorder="little"),
            True,
        )
        if resp[1] != self.RESP_OK:
            raise RuntimeError("SPI init error.")
        self._spi_baudrate = baudrate

    def spi_set_port(self, index):
        """Set SPI port."""
        if index not in (0, 1):
            raise ValueError("SPI index must be 0 or 1.")
        self._spi_index = index

    def spi_write(self, buffer, *, start=0, end=None):
        """SPI write."""
        if self._spi_index is None:
            raise RuntimeError("SPI bus not initialized.")

        # Slice like CircuitPython: end=None means the end of the buffer, end=0
        # sends nothing, and an end past the buffer sends what is there, so the
        # byte counts sent to the firmware come from the data itself.
        data = bytes(buffer[start:end])

        nbytes = len(data)
        if nbytes > self.STREAM_THRESHOLD:
            stream_cmd = (
                self.SPI0_WRITE_FROM_UART
                if self._spi_index == 0
                else self.SPI1_WRITE_FROM_UART
            )
            # Assume Blinka's 100 kHz default if the bus was never configured.
            # Twice the bus time, because the real clock can be below the request.
            baudrate = self._spi_baudrate or 100_000
            timeout = self.STREAM_TIMEOUT_MARGIN + 2 * nbytes * 8 / baudrate
            done = self._stream_write(
                stream_cmd,
                nbytes.to_bytes(4, byteorder="little"),
                data,
                timeout,
            )
            if done is True:
                return
            if done is False:
                raise RuntimeError("SPI write error")
            # done is None: no usable serial port, so send it over HID

        write_cmd = self.SPI0_WRITE if self._spi_index == 0 else self.SPI1_WRITE

        for offset in range(0, nbytes, 64 - 3):
            chunk = data[offset : offset + 64 - 3]
            resp = self._hid_xfer(bytes([write_cmd, len(chunk)]) + chunk, True)
            if resp[1] != self.RESP_OK:
                raise RuntimeError("SPI write error")

    def spi_readinto(self, buffer, *, start=0, end=None, write_value=0):
        """SPI readinto."""
        if self._spi_index is None:
            raise RuntimeError("SPI bus not initialized.")

        end = end if end else len(buffer)
        read_cmd = self.SPI0_READ if self._spi_index == 0 else self.SPI1_READ
        read_size = end - start

        resp = self._hid_xfer(bytes([read_cmd, write_value, read_size]), True)
        if resp[1] != self.RESP_OK:
            raise RuntimeError("SPI write error")
        # move into buffer
        for i in range(read_size):
            buffer[start + i] = resp[i + 2]

    def spi_write_readinto(
        self,
        buffer_out,
        buffer_in,
        *,
        out_start=0,
        out_end=None,
        in_start=0,
        in_end=None,
    ):
        """SPI write and readinto."""
        raise NotImplementedError("SPI write_readinto Not implemented")

    # ----------------------------------------------------------------
    # USB SERIAL PORT
    # ----------------------------------------------------------------
    def _hid_serial_number(self):
        """USB serial number of the open HID device, or None if it has none."""
        try:
            return self._hid.get_serial_number_string() or None
        except (OSError, ValueError):
            return None

    def _open_serial(self):
        """Open the u2if CDC data port on the same board as the HID device.

        With two boards sharing a USB VID and PID, the first matching serial
        port can be on the other board, so the port must also have the HID
        device's USB serial number.
        Returns None once self._serial is open, otherwise why it can't be.
        """
        if self._serial is not None:
            return None
        try:
            import serial
            import serial.tools.list_ports
        except ImportError:
            return "pyserial is not installed"
        serial_number = self._hid_serial_number()
        if serial_number is None:
            return "the HID device reports no USB serial number"
        for port in serial.tools.list_ports.comports():
            if (port.vid, port.pid) == (self._vid, self._pid) and _same_serial_number(
                port.serial_number, serial_number
            ):
                try:
                    self._serial = serial.Serial(port.device)
                except (OSError, serial.SerialException) as err:
                    return f"cannot open {port.device}: {err}"
                return None
        return f"no serial port with USB serial number {serial_number}"

    # ----------------------------------------------------------------
    # NEOPIXEL
    # ----------------------------------------------------------------
    def _wait_for_neopixels(self):
        """Wait until the strip has shown the last write.

        The firmware reports a write complete when it starts sending to the
        strip. It refuses another write until it has finished, and releasing
        the pin would cut the transfer short.
        """
        delay = self._neopixel_ready_at - time.monotonic()
        if delay > 0:
            time.sleep(delay)

    def _neopixel_set_pin(self, pin_id):
        """Make the firmware drive NeoPixels on pin_id.

        The firmware drives one NeoPixel pin at a time, so writing to another
        pin moves it there.
        """
        if self._neopixel_pin == pin_id:
            return
        # deinit any current setup
        self._neopixel_pin = None
        self._hid_request(bytes([self.WS2812B_DEINIT]), self.SETUP_REPLY_TIMEOUT)
        resp = self._hid_request(
            bytes([self.WS2812B_INIT, pin_id]), self.SETUP_REPLY_TIMEOUT
        )
        if resp[1] != self.RESP_OK:
            raise RuntimeError("Neopixel init error")
        self._neopixel_pin = pin_id

    def _release_neopixel_pin(self, pin_id):
        """Let the strip finish before pin_id is set up as something else.

        Setting up the pin takes it away from the firmware's NeoPixel output,
        which would cut short a frame still being sent. The next NeoPixel
        write sets the pin up again.
        """
        if pin_id == self._neopixel_pin:
            self._wait_for_neopixels()
            self._neopixel_pin = None

    def _release_neopixel_bus_pins(self, pins):
        """Let the strip finish before a bus takes the NeoPixel pin.

        The firmware sets each bus up on pins fixed for the board. pins lists
        them. None means Blinka does not know them for this board, so any
        NeoPixel pin counts as taken. A bus on other pins does not wait.
        """
        if self._neopixel_pin is None:
            return
        if pins is None or self._neopixel_pin in pins:
            self._release_neopixel_pin(self._neopixel_pin)

    def _neopixel_announce(self, nbytes):
        """Tell the firmware how many bytes to expect over the serial port.

        Retries for a short time while the firmware says the last write is
        still in progress.
        """
        deadline = time.monotonic() + self.NEOPIXEL_BUSY_TIMEOUT
        while True:
            resp = self._hid_request(
                bytes([self.WS2812B_WRITE]) + nbytes.to_bytes(4, byteorder="little"),
                self.STREAM_ANNOUNCE_TIMEOUT,
                completion_follows=True,
            )
            if resp[1] == self.RESP_OK:
                return
            if resp[2] == self.WS2812B_TOO_MANY_PIXELS:
                raise RuntimeError(
                    "Neopixel write error : too many pixel for the firmware."
                )
            if resp[2] != self.WS2812B_BUSY:
                raise RuntimeError("Neopixel write error.")
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    "Neopixel write error : transfer already in progress."
                )
            time.sleep(0.001)

    def neopixel_write(self, gpio, buf):
        """NeoPixel write. buf holds 4 bytes per pixel, as the firmware takes them.

        The serial write and the waits for the firmware's write replies are
        bounded: a stalled or unplugged board raises TimeoutError instead of
        blocking forever.
        """
        data = bytes(buf)
        nbytes = len(data)
        if nbytes < 4:
            # Less than one pixel. The firmware would accept the write, start a
            # transfer that never finishes, and then refuse every later write
            # on this pin as busy.
            return

        # open serial (data is sent over this), on the same board as HID
        problem = self._open_serial()
        if problem is not None:
            raise RuntimeError(f"Could not find Pico com port ({problem}).")

        self._wait_for_neopixels()
        # pylint: disable=protected-access
        self._neopixel_set_pin(gpio._pin.id)

        strip_time = nbytes // 4 * self.NEOPIXEL_PIXEL_TIME
        timeout = self.STREAM_TIMEOUT_MARGIN + 2 * strip_time

        # command is done over HID, pixel data over serial
        self._serial.reset_output_buffer()
        self._neopixel_announce(nbytes)
        self._serial_write(data, timeout)
        resp = self._hid_completion(self.WS2812B_WRITE, timeout)
        if resp[1] != self.RESP_OK:
            raise RuntimeError("Neopixel write (flush) error.")
        # the firmware has started sending the pixels to the strip
        self._neopixel_ready_at = (
            time.monotonic() + strip_time + self.NEOPIXEL_LATCH_TIME
        )

    # ----------------------------------------------------------------
    # PWM
    # ----------------------------------------------------------------
    # pylint: disable=unused-argument
    def pwm_configure(self, pin, frequency=500, duty_cycle=0, variable_frequency=False):
        """Configure PWM."""
        self._release_neopixel_pin(pin.id)
        self.pwm_deinit(pin)
        resp = self._hid_xfer(bytes([self.PWM_INIT_PIN, pin.id]), True)
        if resp[1] != self.RESP_OK:
            raise RuntimeError("PWM init error.")

        self.pwm_set_frequency(pin, frequency)
        self.pwm_set_duty_cycle(pin, duty_cycle)

    def pwm_deinit(self, pin):
        """Deinit PWM."""
        self._hid_xfer(bytes([self.PWM_DEINIT_PIN, pin.id]))

    def pwm_get_frequency(self, pin):
        """PWM get freq."""
        resp = self._hid_xfer(bytes([self.PWM_GET_FREQ, pin.id]), True)
        if resp[1] != self.RESP_OK:
            raise RuntimeError("PWM get frequency error.")
        return int.from_bytes(resp[3 : 3 + 4], byteorder="little")

    def pwm_set_frequency(self, pin, frequency):
        """PWM set freq."""
        resp = self._hid_xfer(
            bytes([self.PWM_SET_FREQ, pin.id])
            + frequency.to_bytes(4, byteorder="little"),
            True,
        )
        if resp[1] != self.RESP_OK:
            # pylint: disable=no-else-raise
            if resp[3] == 0x01:
                raise RuntimeError("PWM different frequency on same slice.")
            elif resp[3] == 0x02:
                raise RuntimeError("PWM frequency too low.")
            elif resp[3] == 0x03:
                raise RuntimeError("PWM frequency too high.")
            else:
                raise RuntimeError("PWM frequency error.")

    def pwm_get_duty_cycle(self, pin):
        """PWM get duty cycle."""
        resp = self._hid_xfer(bytes([self.PWM_GET_DUTY_U16, pin.id]), True)
        if resp[1] != self.RESP_OK:
            raise RuntimeError("PWM get duty cycle error.")
        return int.from_bytes(resp[3 : 3 + 4], byteorder="little")

    def pwm_set_duty_cycle(self, pin, duty_cycle):
        """PWM set duty cycle."""
        resp = self._hid_xfer(
            bytes([self.PWM_SET_DUTY_U16, pin.id])
            + duty_cycle.to_bytes(2, byteorder="little"),
            True,
        )
        if resp[1] != self.RESP_OK:
            raise RuntimeError("PWM set duty cycle error.")


rp2040_u2if = RP2040_u2if()
