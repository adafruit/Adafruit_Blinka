# SPDX-FileCopyrightText: 2026 Joe Freeman
#
# SPDX-License-Identifier: MIT

"""Choosing which MCP2221 to open when more than one is plugged in."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

# Pytest supplies the named fixtures.
# pylint: disable=redefined-outer-name

SOURCE = (
    Path(__file__).parents[1] / "src/adafruit_blinka/microcontroller/mcp2221/mcp2221.py"
)
MCP2221 = (0x04D8, 0x00DD)
A = "0001234567"
B = "0007654321"


class FakeHID:
    """Record opens and echo each command so initialization succeeds."""

    def __init__(self):
        self.opens = []
        self.last_command = None
        self.on_close = None  # runs when the startup reset closes the device

    def open(self, *args):
        """Record the arguments the driver opened the board with."""
        self.opens.append(args)

    def close(self):
        """There is no native handle; a test can plug in a board here."""
        if self.on_close is not None:
            on_close, self.on_close = self.on_close, None
            on_close()

    def write(self, report):
        """Accept the whole report."""
        self.last_command = report[1]
        return len(report)

    def read(self, length):
        """Reply with the command echo and success."""
        reply = bytearray(length)
        reply[0] = self.last_command
        return reply


def board(serial_number, path=None):
    """One hid.enumerate() entry for an MCP2221."""
    return {
        "path": path or f"/dev/{serial_number}".encode(),
        "vendor_id": MCP2221[0],
        "product_id": MCP2221[1],
        "serial_number": serial_number,
    }


@pytest.fixture
def load(monkeypatch):
    """Import the driver with fake boards plugged in, and return its HID."""

    def load_with(boards, serial_number=None, reset=False, during_reset=None):
        device = FakeHID()
        boards = list(boards)
        if during_reset is not None:

            def plug_in():
                # listed first, so a VID/PID-only open would take it
                boards[0:0] = during_reset

            device.on_close = plug_in
        hid = ModuleType("hid")
        hid.device = lambda: device
        hid.enumerate = lambda vendor_id, product_id: [
            entry
            for entry in boards
            if (entry["vendor_id"], entry["product_id"]) == (vendor_id, product_id)
        ]
        isolated_atexit = ModuleType("atexit")
        isolated_atexit.register = lambda callback: callback
        fake_time = ModuleType("time")
        fake_time.sleep = lambda delay: None
        fake_time.monotonic = lambda: 0
        monkeypatch.setenv("BLINKA_MCP2221_RESET_DELAY", "0" if reset else "-1")
        monkeypatch.setenv("BLINKA_MCP2221_HID_DELAY", "0")
        if serial_number is None:
            monkeypatch.delenv("BLINKA_MCP2221_SERIAL_NUMBER", raising=False)
        else:
            monkeypatch.setenv("BLINKA_MCP2221_SERIAL_NUMBER", serial_number)
        spec = importlib.util.spec_from_file_location(
            "_test_mcp2221_board_selection", SOURCE
        )
        module = importlib.util.module_from_spec(spec)
        with monkeypatch.context() as imports:
            imports.setitem(sys.modules, "hid", hid)
            imports.setitem(sys.modules, "atexit", isolated_atexit)
            imports.setitem(sys.modules, "time", fake_time)
            spec.loader.exec_module(module)
        return device

    return load_with


def failure(load, boards, serial_number=None, **kwargs):
    """Return the error raised when the driver is loaded."""
    with pytest.raises(RuntimeError) as caught:
        load(boards, serial_number, **kwargs)
    return str(caught.value)


@pytest.mark.parametrize(
    "boards",
    [
        [board(A)],
        [board(A), board(A)],  # one board listed twice
        [board(A), dict(board(B), vendor_id=0x239A)],  # another USB device
    ],
    ids=["alone", "listed-twice", "other-device"],
)
def test_one_board_opens_by_its_serial_number(load, boards):
    device = load(boards, reset=True)
    assert device.opens == [MCP2221 + (A,), MCP2221 + (A,)]


@pytest.mark.parametrize(
    "boards", [[], [board("", b"/dev/a")]], ids=["none-listed", "no-serial-number"]
)
def test_one_board_without_serial_number_opens_as_before(load, boards):
    device = load(boards, reset=True)
    assert device.opens == [MCP2221, MCP2221]


def test_board_plugged_in_during_reset_is_not_reopened(load):
    """Review case: one board, variable unset, and a second board listed
    first appears while the startup reset has the first one closed."""
    device = load([board(A)], reset=True, during_reset=[board(B)])
    assert device.opens == [MCP2221 + (A,), MCP2221 + (A,)]


def test_board_with_the_same_serial_number_during_reset_fails(load):
    """Review case: the chosen serial number is no longer unique at reopen."""
    message = failure(
        load,
        [board(A, b"/dev/a1")],
        A,
        reset=True,
        during_reset=[board(A, b"/dev/a2")],
    )
    assert "2 MCP2221 boards have that serial number" in message


def test_board_plugged_in_during_reset_of_one_without_serial_number_fails(load):
    """A sole board with no serial number can't be told from a new board."""
    message = failure(load, [board("", b"/dev/a")], reset=True, during_reset=[board(B)])
    assert "Found 2 MCP2221 boards" in message
    assert "serial number reporting" in message


def test_two_boards_where_one_has_no_serial_number_fail_even_when_named(load):
    """With serial number reporting off on any board, Blinka can't be sure
    which board is which, so it doesn't open one."""
    message = failure(load, [board(A), board("", b"/dev/none")], A)
    assert "reports no serial number" in message
    assert "serial number (none)" in message
    assert "serial number reporting" in message


def test_board_without_serial_number_during_reset_fails(load):
    message = failure(
        load, [board(A)], A, reset=True, during_reset=[board("", b"/dev/none")]
    )
    assert "reports no serial number" in message


def test_two_boards_without_variable_fail(load):
    message = failure(load, [board(A), board(B)])
    assert "Set BLINKA_MCP2221_SERIAL_NUMBER" in message
    assert A in message
    assert B in message
    assert "reporting" not in message


@pytest.mark.parametrize("wanted", [B, f" {B.lower()} "])
def test_two_boards_open_the_one_named(load, wanted):
    device = load([board(A), board(B)], wanted, reset=True)
    assert device.opens == [MCP2221 + (B,), MCP2221 + (B,)]


def test_one_board_with_variable_opens_it(load):
    device = load([board(A)], A, reset=True)
    assert device.opens == [MCP2221 + (A,), MCP2221 + (A,)]


def test_unknown_serial_number_fails(load):
    message = failure(load, [board(A), board(B)], "0000000000")
    assert "no MCP2221 board has that serial number" in message
    assert A in message
    assert B in message
    assert "reporting" not in message


def test_shared_serial_number_fails(load):
    message = failure(load, [board(A, b"/dev/a1"), board(A, b"/dev/a2")], A)
    assert "2 MCP2221 boards have that serial number" in message
    assert message.count(A) == 3  # the variable's value and both boards


def test_boards_without_serial_numbers_fail_with_hint(load):
    message = failure(load, [board("", b"/dev/a"), board("", b"/dev/b")])
    assert "reports no serial number" in message
    assert "set BLINKA_MCP2221_SERIAL_NUMBER" in message
    assert message.count("serial number (none)") == 2
    assert "serial number reporting" in message
