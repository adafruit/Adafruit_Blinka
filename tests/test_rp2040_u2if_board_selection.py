# SPDX-FileCopyrightText: 2026 Joe Freeman
#
# SPDX-License-Identifier: MIT

"""Choosing a u2if board when more than one of its USB ID is plugged in."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

# Pytest supplies the named fixtures.
# pylint: disable=redefined-outer-name,protected-access

SOURCE = (
    Path(__file__).parents[1]
    / "src/adafruit_blinka/microcontroller/rp2040_u2if/rp2040_u2if.py"
)
PICO = (0xCAFE, 0x4005)
VARIABLE = "BLINKA_U2IF_SERIAL_NUMBER"
A, B = "0xE660D05113227730", "0xE6616407E353672D"


def board(path, serial_number, usb_id=PICO, product="U2IF"):
    """An hid.enumerate() entry, also used as a comports() entry."""
    return {
        "path": path,
        "vendor_id": usb_id[0],
        "product_id": usb_id[1],
        "product_string": product,
        "serial_number": serial_number,
    }


class OpenedPort(Exception):
    """Raised by the fake serial.Serial, to stop neopixel_write there."""


class FakeHidDevice:
    """hid.device() stand-in that opens a board the way hidapi does.

    Without a serial number, open() takes the first board listed with the USB
    VID and PID; with one, the board with that exact serial number.
    """

    def __init__(self, opens, plugged_in):
        self.opens = opens
        self.plugged_in = plugged_in
        self.board = None
        self.on_close = None  # runs when the reset closes the device

    def open(self, vid, pid, serial_number=None):
        """Record the call and pick the board it opens."""
        self.opens.append(
            (vid, pid) + (() if serial_number is None else (serial_number,))
        )
        for device in self.plugged_in:
            if (device["vendor_id"], device["product_id"]) == (vid, pid) and (
                serial_number is None or device["serial_number"] == serial_number
            ):
                self.board = device
                return
        raise OSError("open failed")

    def close(self):
        """Close; a test can plug in another board here, during the reset."""
        self.board = None
        if self.on_close is not None:
            self.on_close()

    @staticmethod
    def write(data):
        """Accept a report."""
        return len(data)

    def get_serial_number_string(self):
        """The open board's USB serial number."""
        return self.board["serial_number"]


@pytest.fixture
def u2if(monkeypatch):
    """The real driver module with fake hid and pyserial modules."""
    monkeypatch.delenv(VARIABLE, raising=False)
    opens = []
    plugged_in = []
    device = FakeHidDevice(opens, plugged_in)
    hid = ModuleType("hid")
    hid.device = lambda: device
    hid.enumerate = lambda vid, pid: [
        d for d in plugged_in if (d["vendor_id"], d["product_id"]) == (vid, pid)
    ]
    spec = importlib.util.spec_from_file_location("_test_u2if_board_selection", SOURCE)
    module = importlib.util.module_from_spec(spec)
    with monkeypatch.context() as imports:
        imports.setitem(sys.modules, "hid", hid)
        spec.loader.exec_module(module)
    module.time = SimpleNamespace(monotonic=lambda: 0.0, sleep=lambda s: None)

    def open_port(path):
        raise OpenedPort(path)

    serial = ModuleType("serial")
    serial.Serial = open_port
    serial.SerialException = type("SerialException", (OSError,), {})
    serial.tools = ModuleType("serial.tools")
    serial.tools.list_ports = ModuleType("serial.tools.list_ports")
    serial.tools.list_ports.comports = lambda: [
        SimpleNamespace(
            device=d["path"],
            vid=d["vendor_id"],
            pid=d["product_id"],
            serial_number=d["serial_number"],
        )
        for d in plugged_in
    ]
    monkeypatch.setitem(sys.modules, "serial", serial)
    monkeypatch.setitem(sys.modules, "serial.tools", serial.tools)
    monkeypatch.setitem(sys.modules, "serial.tools.list_ports", serial.tools.list_ports)
    return SimpleNamespace(
        module=module, opens=opens, plugged_in=plugged_in, device=device
    )


def open_pico(u2if):
    """Run open() the way the Pico board module does, with its reset."""
    driver = u2if.module.RP2040_u2if()
    driver.open(*PICO)
    return driver


def two_picos(u2if):
    """Plug in two Picos, listed with B first."""
    u2if.plugged_in.extend([board("/dev/b", B), board("/dev/a", A)])


@pytest.mark.parametrize(
    "others",
    [
        [],
        [board("/dev/a", A)],  # one board listed twice
        [board("/dev/k", "0xDF63C85747231D25", (0x239A, 0x0105), "KB2040 U2IF")],
    ],
)
def test_one_board_of_this_usb_id_opens_by_its_serial_number(u2if, others):
    u2if.plugged_in.extend([board("/dev/a", A)] + others)
    open_pico(u2if)
    assert u2if.opens == [PICO + (A,), PICO + (A,)]


@pytest.mark.parametrize("serial_number", [None, ""])
def test_one_board_without_serial_number_opens_as_before(u2if, serial_number):
    u2if.plugged_in.append(board("/dev/a", serial_number))
    open_pico(u2if)
    assert u2if.opens == [PICO, PICO]


def test_board_plugged_in_after_open_does_not_get_neopixel_data(u2if):
    """Review case: one board at startup, variable unset, and a second board
    with the same USB ID listed first before the first NeoPixel write."""
    u2if.plugged_in.append(board("/dev/a", A))
    driver = open_pico(u2if)
    u2if.plugged_in.insert(0, board("/dev/b", B))
    with pytest.raises(OpenedPort, match="/dev/a"):
        driver.neopixel_write(None, b"\0\0\0")


def test_board_plugged_in_during_reset_does_not_get_reopened(u2if):
    """Review case: a second board listed first appears during the startup
    reset, between closing the HID device and opening it again."""
    u2if.plugged_in.append(board("/dev/a", A))
    u2if.device.on_close = lambda: u2if.plugged_in.insert(0, board("/dev/b", B))
    driver = open_pico(u2if)
    assert u2if.device.get_serial_number_string() == A
    with pytest.raises(OpenedPort, match="/dev/a"):
        driver.neopixel_write(None, b"\0\0\0")


def test_two_boards_without_variable_fail(u2if):
    two_picos(u2if)
    with pytest.raises(RuntimeError) as error:
        open_pico(u2if)
    assert str(error.value) == (
        "Found 2 u2if boards with USB ID cafe:4005. Set "
        "BLINKA_U2IF_SERIAL_NUMBER to the serial number of the one to use:\n"
        f"  U2IF, serial number {B}\n"
        f"  U2IF, serial number {A}"
    )
    assert not u2if.opens


@pytest.mark.parametrize("value", [A, "e660d05113227730"])
def test_two_boards_open_the_one_named(u2if, monkeypatch, value):
    two_picos(u2if)
    monkeypatch.setenv(VARIABLE, value)
    driver = open_pico(u2if)
    assert u2if.opens == [PICO + (A,), PICO + (A,)]  # open, then reopen after reset
    with pytest.raises(OpenedPort, match="/dev/a"):  # its serial port, not B's
        driver.neopixel_write(None, b"\0\0\0")


def test_unknown_serial_number_fails(u2if, monkeypatch):
    two_picos(u2if)
    monkeypatch.setenv(VARIABLE, "0x1234")
    with pytest.raises(RuntimeError) as error:
        open_pico(u2if)
    assert str(error.value) == (
        "BLINKA_U2IF_SERIAL_NUMBER is 0x1234, but no u2if board with "
        "USB ID cafe:4005 has that serial number. Found:\n"
        f"  U2IF, serial number {B}\n"
        f"  U2IF, serial number {A}"
    )
    assert not u2if.opens
