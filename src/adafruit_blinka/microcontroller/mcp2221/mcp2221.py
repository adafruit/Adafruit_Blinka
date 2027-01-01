# SPDX-FileCopyrightText: 2021 Melissa LeBlanc-Williams for Adafruit Industries
#
# SPDX-License-Identifier: MIT
"""Chip Definition for MCP2221"""

import os
import time
import atexit

import hid

# Here if you need it
MCP2221_HID_DELAY = float(os.environ.get("BLINKA_MCP2221_HID_DELAY", 0))
# Use to set delay between reset and device reopen. if negative, don't reset at all
MCP2221_RESET_DELAY = float(os.environ.get("BLINKA_MCP2221_RESET_DELAY", 0.5))
# Picks the board when more than one MCP2221 is plugged in
SERIAL_NUMBER_VARIABLE = "BLINKA_MCP2221_SERIAL_NUMBER"

# from the C driver
# http://ww1.microchip.com/downloads/en/DeviceDoc/mcp2221_0_1.tar.gz
# others (???) determined during driver developement
RESP_ERR_NOERR = 0x00
RESP_ADDR_NACK = 0x25
RESP_READ_ERR = 0x7F
RESP_READ_COMPL = 0x55
RESP_READ_PARTIAL = 0x54  # ???
RESP_READ_STATES = (0x50, 0x53, RESP_READ_PARTIAL)
RESP_I2C_IDLE = 0x00
RESP_I2C_START_TOUT = 0x12
RESP_I2C_RSTART_TOUT = 0x17
RESP_I2C_WRADDRL_TOUT = 0x23
RESP_I2C_WRADDRL_WSEND = 0x21
RESP_I2C_WRADDRL_NACK = 0x25
RESP_I2C_WRDATA_TOUT = 0x44
RESP_I2C_RDDATA_TOUT = 0x52
RESP_I2C_STOP_TOUT = 0x62

RESP_I2C_MOREDATA = 0x43  # ???
RESP_I2C_PARTIALDATA = 0x41  # ???
RESP_I2C_WRITINGNOSTOP = 0x45  # ???

MCP2221_RETRY_MAX = 50
MCP2221_MAX_I2C_DATA_LEN = 60
MASK_ADDR_NACK = 0x40
_HID_RECOVERY = "Reconnect the MCP2221 and restart the program."


class MCP2221:
    """MCP2221 Device Class Definition"""

    VID = 0x04D8
    PID = 0x00DD

    GP_GPIO = 0b000
    GP_DEDICATED = 0b001
    GP_ALT0 = 0b010
    GP_ALT1 = 0b011
    GP_ALT2 = 0b100

    def __init__(self):
        self._hid = hid.device()
        self._serial_number = self._choose_board()
        self._open_hid()
        self._hid_in_sync = True
        # whether the I2C engine is known to be ready for the next transfer
        self._i2c_ready = False
        # make sure the device gets closed before exit
        atexit.register(self.close)
        if MCP2221_RESET_DELAY >= 0:
            if self._serial_number is None:
                # The adapter may have appeared between enumeration and open.
                self._serial_number = self._opened_serial_number()
            self._reset()
        self._gp_config = [0x07] * 4  # "don't care" initial value
        for pin in range(4):
            self.gp_set_mode(pin, self.GP_GPIO)  # set to GPIO mode
            self.gpio_set_direction(pin, 1)  # set to INPUT

    @staticmethod
    def _choose_board(wanted=None, reopening=False):
        """Return the USB serial number of the MCP2221 to open.

        At startup, an empty string identifies a listed adapter with no serial
        number. None means no adapter was listed.

        With more than one MCP2221 plugged in, Blinka would open the first one
        it finds, which can change from run to run. BLINKA_MCP2221_SERIAL_NUMBER
        picks the board instead. Without it, this raises. A serial number that
        exactly one board has always picks that board, since hidapi opens it by
        that serial number. Otherwise this also raises when more than one is
        plugged in and any of them reports no serial number, since then Blinka
        can't be sure which board is which.

        With one board, its serial number is kept too, so the reopen after the
        reset stays on it. A board with no serial number can't be told apart
        from another board without one, so its reopen only makes sure it isn't
        a board that has a serial number. Before that reopen, this runs again
        with wanted set to the kept serial number ("" for none) and
        reopening=True, to raise if a board plugged in during the reset makes
        the choice ambiguous. The board itself may not be back yet then, so
        finding no match is fine.
        """

        def serial_number(device):
            return (device.get("serial_number") or "").strip()

        boards = list(
            {
                device["path"]: device
                for device in hid.enumerate(MCP2221.VID, MCP2221.PID)
            }.values()
        )
        if wanted is None:
            wanted = os.environ.get(SERIAL_NUMBER_VARIABLE, "")
        wanted = wanted.strip()
        matches = [
            device
            for device in boards
            if wanted and serial_number(device).upper() == wanted.upper()
        ]
        if len(matches) == 1:
            return matches[0]["serial_number"]
        if reopening and wanted and not matches:
            return None  # the board isn't back yet
        unnumbered = len(boards) > 1 and not all(map(serial_number, boards))
        if not unnumbered:
            if not wanted and len(boards) <= 1:
                if boards and serial_number(boards[0]):
                    return boards[0]["serial_number"]
                return "" if boards else None
            if reopening and not matches:
                return None  # the board isn't back yet
        if unnumbered:
            problem = (
                f"Found {len(boards)} MCP2221 boards, and at least one of them "
                "reports no serial number, so Blinka can't tell them apart. Turn on "
                f"serial number reporting, then set {SERIAL_NUMBER_VARIABLE} to the "
                "serial number of the one to use. Found:"
            )
        elif not wanted:
            problem = (
                f"Found {len(boards)} MCP2221 boards. Set {SERIAL_NUMBER_VARIABLE} "
                "to the serial number of the one to use:"
            )
        elif matches:
            problem = (
                f"{SERIAL_NUMBER_VARIABLE} is {wanted}, but {len(matches)} MCP2221 "
                "boards have that serial number, so Blinka can't tell them apart. Found:"
            )
        else:
            problem = (
                f"{SERIAL_NUMBER_VARIABLE} is {wanted}, but no MCP2221 board has "
                "that serial number. Found:"
            )
        listed = "\n".join(
            f"  MCP2221, serial number {device.get('serial_number') or '(none)'}"
            for device in boards
        )
        if not all(map(serial_number, boards)):
            listed += (
                "\nA board with no serial number needs USB serial number reporting "
                "turned on first: set bit 7 of chip settings byte 0 in its flash, "
                "with Microchip's MCP2221 Utility or by sending the chip's Write "
                "Flash Data command (0xB1) over HID."
            )
        raise RuntimeError(f"{problem}\n{listed}")

    @staticmethod
    def _only_numbered_boards_listed():
        """Whether MCP2221 boards are listed and all report a serial number."""
        boards = hid.enumerate(MCP2221.VID, MCP2221.PID)
        return bool(boards) and all(
            (device.get("serial_number") or "").strip() for device in boards
        )

    def _open_hid(self):
        """Open the chosen board, or the only MCP2221 plugged in."""
        if self._serial_number:
            self._hid.open(MCP2221.VID, MCP2221.PID, self._serial_number)
        else:
            self._hid.open(MCP2221.VID, MCP2221.PID)

    def close(self):
        """Close the hid device. Does nothing if the device is not open."""
        self._hid.close()

    def __del__(self):
        # try to close the device before destroying the instance
        self.close()

    def _hid_xfer(self, report, response=True):
        """Perform HID Transfer"""
        if not self._hid_in_sync:
            raise OSError("MCP2221 HID session is out of sync. " + _HID_RECOVERY)
        if not 1 <= len(report) <= 64:
            raise ValueError("HID command must contain between 1 and 64 bytes")
        if not response and report != b"\x70\xAB\xCD\xEF":
            raise ValueError("Only the MCP2221 reset command has no HID response")
        if response and report[0] == 0x70:
            raise ValueError("MCP2221 reset must not request a HID response")
        # first byte is report ID, which =0 for MCP2221
        # remaining bytes = 64 byte report data
        # https://github.com/libusb/hidapi/blob/083223e77952e1ef57e6b77796536a3359c1b2a3/hidapi/hidapi.h#L185
        frame = b"\0" + report + b"\0" * (64 - len(report))
        # A failed/interrupted transfer may leave an indistinguishable old reply.
        # Do not reuse this session unless the complete exchange is confirmed.
        self._hid_in_sync = False
        written = self._hid.write(frame)
        if not isinstance(written, int) or written != len(frame):
            raise OSError("MCP2221 HID write was incomplete. " + _HID_RECOVERY)
        time.sleep(MCP2221_HID_DELAY)
        if response:
            reply = self._hid.read(64)
            if len(reply) != 64 or reply[0] != frame[1]:
                raise OSError("Invalid MCP2221 HID response. " + _HID_RECOVERY)
            # Command status belongs to the caller, e.g. I2C busy/NACK handling.
            self._hid_in_sync = True
            return reply
        self._hid_in_sync = True
        return None

    # ----------------------------------------------------------------
    # MISC
    # ----------------------------------------------------------------
    def gp_get_mode(self, pin):
        """Get Current Pin Mode"""
        return self._hid_xfer(b"\x61")[22 + pin] & 0x07

    def gp_set_mode(self, pin, mode):
        """Set Current Pin Mode"""
        # already set to that mode?
        mode &= 0x07
        if mode == (self._gp_config[pin] & 0x07) and self._hid_in_sync:
            return
        # Read current references before a GPIO SRAM write reinitializes VRM.
        # MCP2221A datasheet, Section 1.8.1.1 and Tables 3-36/3-39.
        sram = self._hid_xfer(b"\x61")
        if len(sram) != 64 or sram[0] != 0x61 or sram[1] != 0:
            raise OSError("Couldn't get SRAM settings")
        # Explicitly preserve both references, leaving DAC output unchanged.
        report = bytearray(b"\x60" + b"\x00" * 63)
        report[3] = 0x80 | ((sram[6] >> 5) & 0x07)
        report[5] = 0x80 | ((sram[7] >> 2) & 0x07)
        # set the alter GP flag byte
        report[7] = 0xFF
        # add GP setttings
        report[8] = self._gp_config[0]
        report[9] = self._gp_config[1]
        report[10] = self._gp_config[2]
        report[11] = self._gp_config[3]
        report[8 + pin] = mode
        self._hid_xfer(report)
        # Cache only confirmed settings; failed exchanges remain blocked.
        self._gp_config[pin] = mode

    def _pretty_report(self, register):
        report = self._hid_xfer(register)
        print("     0  1  2  3  4  5  6  7  8  9")
        index = 0
        for row in range(7):
            print("{} : ".format(row), end="")
            for _ in range(10):
                print("{:02x} ".format(report[index]), end="")
                index += 1
                if index > 63:
                    break
            print()

    def _status_dump(self):
        self._pretty_report(b"\x10")

    def _sram_dump(self):
        self._pretty_report(b"\x61")

    def _reset(self):
        try:
            self._hid_xfer(b"\x70\xAB\xCD\xEF", response=False)
        except OSError:
            # The chip resets as soon as it receives this command, so the
            # write can report failure: on Windows, hidapi returns -1. The
            # reset has no reply that could be left behind, and the handle is
            # closed and reopened below.
            pass
        self._hid.close()
        time.sleep(MCP2221_RESET_DELAY)
        start = time.monotonic()
        while time.monotonic() - start < 5:
            # a board plugged in during the reset could be reopened instead
            self._choose_board(self._serial_number or "", reopening=True)
            if not self._serial_number and self._only_numbered_boards_listed():
                # This board has no serial number, so a board that has one is
                # another board. Opening by VID and PID now would take it.
                time.sleep(0.1)
                continue
            try:
                self._open_hid()
            except OSError:
                # try again
                time.sleep(0.1)
                continue
            if not self._serial_number and self._opened_serial_number():
                # A board with a serial number appeared after the check above
                # and the open by VID and PID took it. It can't be this board.
                self._hid.close()
                time.sleep(0.1)
                continue
            self._hid_in_sync = True  # a new handle to the reset chip
            self._i2c_ready = False
            return
        raise OSError("open failed")

    def _opened_serial_number(self):
        """Return the open adapter's USB serial, or an empty string if unavailable."""
        try:
            serial_number = self._hid.get_serial_number_string() or ""
        except (OSError, ValueError):
            return ""
        return serial_number if serial_number.strip() else ""

    # ----------------------------------------------------------------
    # GPIO
    # ----------------------------------------------------------------
    def gpio_set_direction(self, pin, mode):
        """Set Current GPIO Pin Direction"""
        config = self._gp_config[pin]
        if mode:
            # set bit 3 for INPUT
            config |= 1 << 3
        else:
            # clear bit 3 for OUTPUT
            config &= ~(1 << 3)
        report = bytearray(b"\x50" + b"\x00" * 63)  # empty set GPIO report
        offset = 4 * (pin + 1)
        report[offset] = 0x01  # set pin direction
        report[offset + 1] = mode  # to this
        self._hid_xfer(report)
        self._gp_config[pin] = config

    def gpio_set_pin(self, pin, value):
        """Set Current GPIO Pin Value"""
        config = self._gp_config[pin]
        if value:
            # set bit 4
            config |= 1 << 4
        else:
            # clear bit 4
            config &= ~(1 << 4)
        report = bytearray(b"\x50" + b"\x00" * 63)  # empty set GPIO report
        offset = 2 + 4 * pin
        report[offset] = 0x01  # set pin value
        report[offset + 1] = value  # to this
        self._hid_xfer(report)
        self._gp_config[pin] = config

    def gpio_get_pin(self, pin):
        """Get Current GPIO Pin Value"""
        resp = self._hid_xfer(b"\x51")
        offset = 2 + 2 * pin
        if resp[offset] == 0xEE:
            raise RuntimeError("Pin is not set for GPIO operation.")
        return resp[offset]

    # ----------------------------------------------------------------
    # I2C
    # ----------------------------------------------------------------
    def _i2c_status(self):
        resp = self._hid_xfer(b"\x10")
        if resp[1] != 0:
            raise OSError("Couldn't get I2C status")
        return resp

    def _i2c_state(self):
        return self._i2c_status()[8]

    def _i2c_cancel(self):
        resp = self._hid_xfer(b"\x10\x00\x10")
        if resp[1] != 0x00:
            raise OSError("Couldn't cancel I2C")
        if resp[2] == 0x10:
            # bus release will need "a few hundred microseconds"
            time.sleep(0.001)

    def _i2c_drain_read(self, status):
        """Finish an interrupted I2C read with 0x40 fetches so the chip can STOP.

        Cancelling while the MCP2221 is paused mid-read can deadlock the bus in
        RESP_I2C_STOP_TOUT (0x62) when the target holds SDA low for a 0 bit.
        """
        requested = status[9] | (status[10] << 8)
        transferred = status[11] | (status[12] << 8)
        remaining = max(0, requested - transferred)
        max_fetches = (
            (remaining + MCP2221_MAX_I2C_DATA_LEN - 1) // MCP2221_MAX_I2C_DATA_LEN
            if remaining > 0
            else 1
        )
        for _ in range(max_fetches):
            for _ in range(MCP2221_RETRY_MAX):
                resp = self._hid_xfer(b"\x40")
                if resp[2] == RESP_ADDR_NACK:
                    return
                if resp[1] == RESP_I2C_PARTIALDATA:
                    time.sleep(0.001)
                    continue
                if resp[1] != 0x00:
                    return
                if resp[3] == RESP_READ_ERR:
                    time.sleep(0.001)
                    continue
                if resp[2] == RESP_READ_COMPL or (resp[3] == 0x00 and resp[2] == 0x00):
                    return
                break
            if self._i2c_state() == RESP_I2C_IDLE:
                return

    def _i2c_release(self, status):
        """Drain a paused read before falling back to cancel."""
        if status[8] in RESP_READ_STATES:
            self._i2c_drain_read(status)
            if self._i2c_state() == RESP_I2C_IDLE:
                return
        self._i2c_cancel()

    def _i2c_prepare(self, ready_states):
        """Cancel whatever the I2C engine is doing unless it's in a ready state."""
        status = self._i2c_status()
        if status[8] not in ready_states:
            self._i2c_release(status)

    # pylint: disable=too-many-arguments,too-many-branches,too-many-statements
    def _i2c_write(self, cmd, address, buffer, start=0, end=None):
        # After a transfer this driver saw finish, the engine is ready and the
        # status check before the write is skipped. Anything that changed the
        # engine since makes the chip refuse the first chunk as busy, which is
        # handled below.
        checked = not self._i2c_ready
        if checked:
            self._i2c_prepare((0x00,))
        self._i2c_ready = False

        end = end if end else len(buffer)
        length = end - start
        retries = 0
        sent = False

        while (end - start) > 0 or not buffer:
            chunk = min(end - start, MCP2221_MAX_I2C_DATA_LEN)
            # write out current chunk
            resp = self._hid_xfer(
                bytes([cmd, length & 0xFF, (length >> 8) & 0xFF, address << 1])
                + buffer[start : (start + chunk)]
            )
            # check for success
            if resp[1] != 0x00:
                if not sent and not checked:
                    # The engine wasn't idle, so the chip didn't start the
                    # command. resp[2] is the state it was left in (such as an
                    # earlier NACK), not a result of this write.
                    checked = True
                    self._i2c_prepare((0x00,))
                    continue
                if resp[2] in (
                    RESP_I2C_START_TOUT,
                    RESP_I2C_WRADDRL_TOUT,
                    RESP_I2C_WRADDRL_NACK,
                    RESP_I2C_WRDATA_TOUT,
                    RESP_I2C_STOP_TOUT,
                ):
                    raise OSError("Unrecoverable I2C state failure")
                retries += 1
                if retries >= MCP2221_RETRY_MAX:
                    raise OSError("I2C write error, max retries reached.")
                time.sleep(0.001)
                continue  # try again
            # yay chunk sent!
            sent = True
            if not buffer:
                break
            start += chunk
            retries = 0
            if end - start > 0:
                # wait for this chunk to go out before sending the next; the
                # loop below waits for the last one
                while self._i2c_state() == RESP_I2C_PARTIALDATA:
                    time.sleep(0.001)

        # check status in another loop; this also waits for the last chunk,
        # within the same retry limit, rather than indefinitely
        for _ in range(MCP2221_RETRY_MAX):
            status = self._i2c_status()
            usb_cmd_status = status[8]
            if usb_cmd_status == RESP_I2C_PARTIALDATA:
                # Still sending. A cancel leaves an earlier NACK flag set, and the
                # chip clears it when it starts this transfer, so it shouldn't be
                # set here; don't treat it as this transfer's NACK while sending.
                time.sleep(0.001)
                continue
            if status[20] & MASK_ADDR_NACK:
                raise OSError("I2C slave address was NACK'd")
            if usb_cmd_status == 0:
                break
            if usb_cmd_status == RESP_I2C_WRITINGNOSTOP and cmd == 0x94:
                break  # this is OK too!
            if usb_cmd_status in (
                RESP_I2C_START_TOUT,
                RESP_I2C_WRADDRL_TOUT,
                RESP_I2C_WRADDRL_NACK,
                RESP_I2C_WRDATA_TOUT,
                RESP_I2C_STOP_TOUT,
            ):
                raise OSError("Unrecoverable I2C state failure")
            time.sleep(0.001)
        else:
            raise OSError("I2C write error: max retries reached.")
        # whew success!
        self._i2c_ready = True

    def _i2c_read_prepare(self, cmd):
        """Check the I2C engine can take this read, and cancel if not."""
        status = self._i2c_status()
        state = status[8]
        if cmd == 0x93:
            # A repeated-start read continues the write before it, which the
            # engine holds in state 0x45. In any other state that write is
            # gone. A read now would run without it, so free the bus and let
            # the caller redo the whole transfer.
            if state == RESP_I2C_WRITINGNOSTOP:
                return
            if state != 0x00:
                self._i2c_release(status)
            raise OSError("I2C write before the read was lost")
        # The chip refuses a plain read (0x91) unless the engine is idle.
        if state != 0x00:
            self._i2c_release(status)

    def _i2c_read(self, cmd, address, buffer, start=0, end=None):
        checked = not self._i2c_ready
        if checked:
            self._i2c_read_prepare(cmd)
        self._i2c_ready = False

        end = end if end else len(buffer)
        length = end - start
        command = bytes(
            [cmd, length & 0xFF, (length >> 8) & 0xFF, (address << 1) | 0x01]
        )

        # tell it we want to read
        resp = self._hid_xfer(command)
        if resp[1] != 0x00 and not checked:
            # the engine wasn't ready, so the chip didn't start the read
            self._i2c_read_prepare(cmd)
            resp = self._hid_xfer(command)

        # check for success
        if resp[1] != 0x00:
            if cmd == 0x93:
                # don't leave the write before it holding the bus
                self._i2c_cancel()
            raise OSError("Unrecoverable I2C read failure")

        # and now the read part
        while (end - start) > 0:
            for _ in range(MCP2221_RETRY_MAX):
                # the actual read
                resp = self._hid_xfer(b"\x40")
                # An absent address answers the fetch with PARTIALDATA plus
                # RESP_ADDR_NACK in resp[2]. Check the NACK before treating
                # the reply as pending data, or the read burns all retries
                # before reporting the NACK.
                if resp[2] == RESP_ADDR_NACK:
                    raise OSError("I2C NACK")
                # check for success
                if resp[1] == RESP_I2C_PARTIALDATA:
                    time.sleep(0.001)
                    continue
                if resp[1] != 0x00:
                    raise OSError("Unrecoverable I2C read failure")
                if resp[3] == 0x00 and resp[2] == 0x00:
                    break
                if resp[3] == RESP_READ_ERR:
                    time.sleep(0.001)
                    continue
                if resp[2] in (RESP_READ_COMPL, RESP_READ_PARTIAL):
                    break
            else:
                raise OSError("I2C read error: max retries reached.")

            # move data into buffer
            chunk = min(end - start, 60)
            for i, k in enumerate(range(start, start + chunk)):
                buffer[k] = resp[4 + i]
            start += chunk
        # a zero-length read never saw the transfer finish
        self._i2c_ready = length > 0

    # pylint: enable=too-many-arguments,too-many-statements

    def _i2c_configure(self, baudrate=100000):
        """Configure I2C"""
        self._hid_xfer(
            bytes(
                [
                    0x10,  # set parameters
                    0x00,  # don't care
                    0x00,  # no effect
                    0x20,  # next byte is clock divider
                    12000000 // baudrate - 3,
                ]
            )
        )

    def i2c_writeto(self, address, buffer, *, start=0, end=None):
        """Write data from the buffer to an address"""
        self._i2c_write(0x90, address, buffer, start, end)

    def i2c_readfrom_into(self, address, buffer, *, start=0, end=None):
        """Read data from an address and into the buffer"""
        self._i2c_read(0x91, address, buffer, start, end)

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
        self._i2c_write(0x94, address, out_buffer, out_start, out_end)
        self._i2c_read(0x93, address, in_buffer, in_start, in_end)

    def i2c_scan(self, *, start=0, end=0x79):
        """Perform an I2C Device Scan"""
        found = []
        for addr in range(start, end + 1):
            # try a write
            try:
                self.i2c_writeto(addr, b"\x00")
            except OSError:  # no reply!
                if not self._hid_in_sync:
                    raise
                # We got a NACK, which could be correct
                continue
            # store if success
            found.append(addr)
        return found

    # ----------------------------------------------------------------
    # ADC
    # ----------------------------------------------------------------
    def adc_configure(self, vref=0):
        """Configure the Analog-to-Digital Converter"""
        report = bytearray(b"\x60" + b"\x00" * 63)
        report[5] = 1 << 7 | (vref & 0b111)
        self._hid_xfer(report)

    def adc_read(self, pin):
        """Read from the Analog-to-Digital Converter"""
        resp = self._hid_xfer(b"\x10")
        return resp[49 + 2 * pin] << 8 | resp[48 + 2 * pin]

    # ----------------------------------------------------------------
    # DAC
    # ----------------------------------------------------------------
    def dac_configure(self, vref=0):
        """Configure the Digital-to-Analog Converter"""
        report = bytearray(b"\x60" + b"\x00" * 63)
        report[3] = 1 << 7 | (vref & 0b111)
        self._hid_xfer(report)

    # pylint: disable=unused-argument
    def dac_write(self, pin, value):
        """Write to the Digital-to-Analog Converter"""
        report = bytearray(b"\x60" + b"\x00" * 63)
        report[4] = 1 << 7 | (value & 0b11111)
        self._hid_xfer(report)

    # pylint: enable=unused-argument


mcp2221 = MCP2221()
