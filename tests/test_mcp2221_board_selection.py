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
# pylint: disable=redefined-outer-name,invalid-name

SOURCE = (
    Path(__file__).parents[1] / "src/adafruit_blinka/microcontroller/mcp2221/mcp2221.py"
)
MCP2221 = (0x04D8, 0x00DD)
A = "0001234567"
B = "00076543AB"  # letters, so matching without regard to case shows
NONE = b"/dev/none"


class FakeHID:  # pylint: disable=too-many-instance-attributes
    """Record opens and echo each command so initialization succeeds."""

    def __init__(self):
        self.opens = []
        self.last_command = None
        self.on_close = None  # runs when the startup reset closes the device
        self.listed = None  # set by reset_phases: open only a listed board
        self.opened_paths = []
        self.closed_paths = []
        self.opened = None  # the board the open handle is on
        self.slip_in = []  # listed first for the next open only, after any check
        self.serial_error = None  # raised by get_serial_number_string()
        self.reset_write_result = 65

    def open(self, *args):
        """Record the arguments the driver opened the board with.

        With reset_phases, opening works like hidapi: by VID and PID it takes
        the first board listed, by serial number the board that has it, and it
        raises OSError when there is no such board.
        """
        self.opens.append(args)
        if self.listed is None:
            return
        boards, self.slip_in = self.slip_in + self.listed(), []
        if len(args) > 2:
            boards = [entry for entry in boards if entry["serial_number"] == args[2]]
        if not boards:
            raise OSError("open failed")
        self.opened = boards[0]
        self.opened_paths.append(boards[0]["path"])

    def get_serial_number_string(self):
        """The serial number of the board the handle is on, like hidapi."""
        if self.serial_error is not None:
            raise self.serial_error
        return self.opened["serial_number"] if self.opened else ""

    def close(self):
        """There is no native handle; a test can plug in a board here."""
        if self.opened is not None:
            self.closed_paths.append(self.opened["path"])
            self.opened = None
        if self.on_close is not None:
            on_close, self.on_close = self.on_close, None
            on_close()

    def write(self, report):
        """Record the command and return the configured result for reset."""
        self.last_command = report[1]
        if self.last_command == 0x70:
            return self.reset_write_result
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

    def load_with(  # pylint: disable=too-many-locals,too-many-arguments
        boards,
        serial_number=None,
        reset=False,
        during_reset=None,
        reset_phases=None,
        device=None,
        slip_in=None,
    ):
        """reset_phases: what is listed after the reset closes the board, one
        list per retry of the reopen; the last one stays. slip_in: boards that
        appear between the driver's checks and its first reopen."""
        device = device or FakeHID()
        boards = list(boards)
        clock = {"now": 0.0, "phase": 0}
        if during_reset is not None:

            def plug_in():
                # listed first, so a VID/PID-only open would take it
                boards[0:0] = during_reset

            device.on_close = plug_in
        if reset_phases is not None:

            def next_phase():
                if clock["phase"] == 0 and slip_in:
                    device.slip_in = list(slip_in)
                boards[:] = reset_phases[min(clock["phase"], len(reset_phases) - 1)]
                clock["phase"] += 1

            device.on_close = next_phase
            device.listed = lambda: list(boards)

        def sleep(delay):
            clock["now"] += delay
            if reset_phases is not None and delay == 0.1:  # a retry of the reopen
                next_phase()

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
        fake_time.sleep = sleep
        fake_time.monotonic = lambda: clock["now"]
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


def test_one_board_opens_by_its_serial_number(load):
    """Listed twice, as hidapi can: still one board. Its serial number is
    kept, so the reopen after the reset asks for the same board."""
    device = load([board(A), board(A)], reset=True)
    assert device.opens == [MCP2221 + (A,), MCP2221 + (A,)]


@pytest.mark.parametrize(
    "boards", [[], [board("", b"/dev/a")]], ids=["none-listed", "no-serial-number"]
)
def test_one_board_without_serial_number_opens_as_before(load, boards):
    device = load(boards, reset=True)
    assert device.opens == [MCP2221, MCP2221]


@pytest.mark.parametrize(
    "boards,wanted",
    [
        ([board(A), board(B)], f" {B.lower()} "),
        # hidapi opens by exact serial number, so the one without can't be taken
        ([board("", NONE), board(B)], B),
    ],
    ids=["any-case-and-spaces", "beside-no-serial-number"],
)
def test_named_board_opens(load, boards, wanted):
    device = load(boards, wanted, reset=True)
    assert device.opens == [MCP2221 + (B,), MCP2221 + (B,)]


@pytest.mark.parametrize(
    "wanted,newcomer",
    [(None, board(B)), (None, board("", NONE)), (A, board("", NONE))],
    ids=["unset-numbered", "unset-no-serial-number", "named-no-serial-number"],
)
def test_board_plugged_in_during_reset_is_not_reopened(load, wanted, newcomer):
    """A second board, listed first, appears while the startup reset has the
    first one closed. The reopen still asks for the first one."""
    device = load([board(A)], wanted, reset=True, during_reset=[newcomer])
    assert device.opens == [MCP2221 + (A,), MCP2221 + (A,)]


def test_named_board_back_after_other_boards_appear(load):
    """Other boards are listed before the named board is back from its reset,
    one of them without a serial number; the reopen waits for the named board."""
    none, a, b = board("", NONE), board(A), board(B)
    device = load([a], A, reset=True, reset_phases=[[none], [none, b], [none, b, a]])
    assert device.opened_paths == [a["path"], a["path"]]


def test_board_with_the_same_serial_number_during_reset_fails(load):
    """The chosen serial number is no longer unique at the reopen."""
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
    assert "reports no serial number" in message


@pytest.mark.parametrize("reset_write_result", [65, -1], ids=["complete", "windows"])
def test_numbered_board_appearing_during_initial_open_reopens_by_serial(
    load, reset_write_result
):
    """A board arriving after an empty scan is identified from the open handle."""
    serial_number = f" {A} "
    adapter = board(serial_number)
    device = FakeHID()
    device.slip_in = [adapter]
    device.reset_write_result = reset_write_result

    load([], reset=True, reset_phases=[[board(B), adapter]], device=device)

    assert device.opens == [MCP2221, MCP2221 + (serial_number,)]
    assert device.opened_paths == [adapter["path"], adapter["path"]]


def test_numbered_board_is_not_adopted_after_an_unnumbered_board_is_listed(load):
    """A known unnumbered board remains the expected target of the reset, and
    the reset gives up without reopening the numbered one."""
    adapter = board("", b"/dev/unnumbered")
    numbered = board(B)
    device = FakeHID()
    device.slip_in = [numbered]

    with pytest.raises(OSError, match="open failed"):
        load([adapter], reset=True, reset_phases=[[numbered]], device=device)
    assert device.opened_paths == [numbered["path"]]
    assert device.last_command == 0x70


def test_unnumbered_reset_does_not_reopen_a_numbered_board(load):
    """Only boards with serial numbers are listed while A is still coming back
    from its reset. None of them can be A, so the reopen waits for A."""
    a, b, c = board("", b"/dev/a"), board(B), board(A)
    device = load([a], reset=True, reset_phases=[[b], [b, c], [a]])
    assert device.opened_paths == [a["path"], a["path"]]
    assert device.opens == [MCP2221, MCP2221]


def test_numbered_board_that_slips_in_before_an_unnumbered_reopen_is_closed(load):
    """B appears after the driver's checks but before its open by VID and PID,
    so the open takes B. B has a serial number, so it can't be A: the driver
    closes it and opens A on the next try."""
    a, b = board("", b"/dev/a"), board(B)
    device = load([a], reset=True, reset_phases=[[a]], slip_in=[b])
    assert device.opened_paths == [a["path"], b["path"], a["path"]]
    assert device.closed_paths[-1] == b["path"]


def test_unreadable_serial_number_after_an_unnumbered_reopen_is_accepted(load):
    """If the serial number can't be read, the reopen is kept, as before."""
    a = board("", b"/dev/a")
    device = FakeHID()
    device.serial_error = OSError("not supported")
    device = load([a], reset=True, reset_phases=[[a]], device=device)
    assert device.opened_paths == [a["path"], a["path"]]


def test_two_boards_without_variable_fail(load):
    message = failure(load, [board(A), board(B)])
    assert "Found 2 MCP2221 boards. Set BLINKA_MCP2221_SERIAL_NUMBER" in message
    assert A in message
    assert B in message
    assert "reporting" not in message


@pytest.mark.parametrize("wanted", [None, B], ids=["unset", "unknown"])
def test_board_without_serial_number_beside_another_fails(load, wanted):
    """Whatever the variable says, unless it names exactly one board."""
    message = failure(load, [board(A), board(None, NONE)], wanted)
    assert "Found 2 MCP2221 boards, and at least one of them reports no" in message
    assert "serial number (none)" in message
    assert "Write Flash Data" in message


@pytest.mark.parametrize(
    "boards,hint",
    [([board(A), board(B)], False), ([board("", NONE)], True)],
    ids=["two-numbered", "sole-no-serial-number"],
)
def test_unknown_serial_number_fails(load, boards, hint):
    """The second case is the pull request's example: one board, as shipped."""
    message = failure(load, boards, "NOT-A-SERIAL")
    assert "is NOT-A-SERIAL, but no MCP2221 board has that serial number" in message
    for entry in boards:
        assert f"serial number {entry['serial_number'] or '(none)'}" in message
    assert ("Write Flash Data" in message) == hint


def test_shared_serial_number_fails(load):
    boards = [board(A, b"/dev/a1"), board(A, b"/dev/a2"), board(B)]
    message = failure(load, boards, A)
    assert "2 MCP2221 boards have that serial number" in message
    assert message.count(A) == 3  # the variable's value and both boards
