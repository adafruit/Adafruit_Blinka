# SPDX-FileCopyrightText: 2026 Melissa LeBlanc-Williams for Adafruit Industries
#
# SPDX-License-Identifier: MIT

"""MCP2221 I2C exception compatibility with scripted, hardware-free HID reports."""

import atexit
import importlib.util
import sys
from collections import deque
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

# Pytest supplies the named fixtures.
# pylint: disable=redefined-outer-name

SOURCE = (
    Path(__file__).parents[1] / "src/adafruit_blinka/microcontroller/mcp2221/mcp2221.py"
)


def response(*, result=0, state=0, count=0, nack=False, data=b""):
    """Build one MCP2221 response; state/count fields depend on the command."""
    report = bytearray(64)
    report[1] = result
    report[2] = state
    report[3] = count
    report[4 : 4 + len(data)] = data
    report[8] = state
    report[20] = 0x40 if nack else 0
    return report


class ScriptedHID:
    """Inert HID transport which accepts initialization, then enforces a script."""

    def __init__(self):
        self.responses = None
        self.commands = []
        self.opened = False

    def open(self, vendor_id, product_id):
        """Never open a physical device."""
        assert (vendor_id, product_id) == (0x04D8, 0x00DD)
        self.opened = True

    def close(self):
        """No physical resources exist to release."""
        self.opened = False

    def write(self, report):
        """Record the actual HID report produced by the driver."""
        assert self.opened
        assert len(report) == 65
        assert report[0] == 0
        self.commands.append(bytes(report[1:]))
        return len(report)

    def read(self, length):
        """Return the next scripted response or raise a transport error."""
        assert self.opened
        assert length == 64
        if self.responses is None:
            report = response()
            report[0] = self.commands[-1][0]
            return report
        assert self.responses, "driver requested an unexpected response"
        item = self.responses.popleft()
        if isinstance(item, Exception):
            raise item
        item = bytearray(item)
        item[0] = self.commands[-1][0]
        return item

    def script(self, *reports):
        """Start a new transfer scenario without initialization commands."""
        self.commands.clear()
        self.responses = deque(reports)


@pytest.fixture
def backend(monkeypatch):
    """Import production code with inert HID and no reset or real sleeps."""
    device = ScriptedHID()
    hid = ModuleType("hid")
    hid.device = lambda: device
    hid.enumerate = lambda vendor_id, product_id: []
    monkeypatch.setitem(sys.modules, "hid", hid)
    monkeypatch.setenv("BLINKA_MCP2221_RESET_DELAY", "-1")
    monkeypatch.setenv("BLINKA_MCP2221_HID_DELAY", "0")
    spec = importlib.util.spec_from_file_location("_test_mcp2221", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.time = SimpleNamespace(sleep=lambda _delay: None)
    module.MCP2221_RETRY_MAX = 3
    try:
        yield module, device
    finally:
        atexit.unregister(module.mcp2221.close)
        module.mcp2221.close()


@pytest.mark.parametrize("operation", ["i2c_writeto", "i2c_readfrom_into"])
def test_status_failure_is_oserror(backend, operation):
    module, device = backend
    device.script(response(result=1))
    with pytest.raises(OSError, match="Couldn't get I2C status"):
        getattr(module.mcp2221, operation)(0x59, bytearray(1))


@pytest.mark.parametrize("operation", ["i2c_writeto", "i2c_readfrom_into"])
def test_cancel_failure_is_oserror(backend, operation):
    module, device = backend
    device.script(response(state=1), response(result=1))
    with pytest.raises(OSError, match="Couldn't cancel I2C"):
        getattr(module.mcp2221, operation)(0x59, bytearray(1))


@pytest.mark.parametrize("state", [0x12, 0x23, 0x25, 0x44, 0x62])
@pytest.mark.parametrize("phase", ["command", "completion"])
def test_write_terminal_state_is_oserror(backend, state, phase):
    module, device = backend
    reports = [response()]
    if phase == "command":
        reports.append(response(result=1, state=state))
    else:
        reports.extend([response(), response(state=state)])
    device.script(*reports)
    with pytest.raises(OSError, match="Unrecoverable I2C state failure"):
        module.mcp2221.i2c_writeto(0x59, b"\x01")


@pytest.mark.parametrize("phase", ["command", "completion"])
def test_write_retry_exhaustion_is_oserror(backend, phase):
    module, device = backend
    if phase == "command":
        reports = [response()] + [response(result=1)] * module.MCP2221_RETRY_MAX
    else:
        reports = [response(), response()] + [
            response(state=1)
        ] * module.MCP2221_RETRY_MAX
    device.script(*reports)
    with pytest.raises(OSError, match="I2C write error[:,] max retries reached"):
        module.mcp2221.i2c_writeto(0x59, b"\x01")


def test_write_address_nack_remains_oserror(backend):
    module, device = backend
    device.script(response(), response(), response(nack=True))
    with pytest.raises(OSError, match="I2C slave address was NACK'd"):
        module.mcp2221.i2c_writeto(0x59, b"\x01")


@pytest.mark.parametrize("phase", ["command", "fetch"])
def test_read_command_failure_is_oserror(backend, phase):
    module, device = backend
    reports = [response()]
    if phase == "fetch":
        reports.append(response())
    reports.append(response(result=1))
    device.script(*reports)
    with pytest.raises(OSError, match="Unrecoverable I2C read failure"):
        module.mcp2221.i2c_readfrom_into(0x59, bytearray(1))


def test_read_address_nack_is_oserror(backend):
    module, device = backend
    device.script(response(), response(), response(state=module.RESP_ADDR_NACK))
    with pytest.raises(OSError, match="I2C NACK"):
        module.mcp2221.i2c_readfrom_into(0x59, bytearray(1))


@pytest.mark.parametrize("pending", ["partial", "read-error"])
def test_read_retry_exhaustion_is_oserror(backend, pending):
    module, device = backend
    report = (
        response(result=module.RESP_I2C_PARTIALDATA)
        if pending == "partial"
        else response(count=module.RESP_READ_ERR)
    )
    device.script(response(), response(), *[report] * module.MCP2221_RETRY_MAX)
    with pytest.raises(OSError, match="I2C read error: max retries reached"):
        module.mcp2221.i2c_readfrom_into(0x59, bytearray(1))


@pytest.mark.parametrize("phase", ["write", "read"])
def test_combined_transfer_propagates_oserror(backend, phase):
    module, device = backend
    if phase == "write":
        reports = [response(), response(result=1, state=module.RESP_ADDR_NACK)]
    else:
        reports = [
            response(),
            response(),
            response(state=module.RESP_I2C_WRITINGNOSTOP),
            response(),
            response(state=module.RESP_ADDR_NACK),
        ]
    device.script(*reports)
    with pytest.raises(OSError):
        module.mcp2221.i2c_writeto_then_readfrom(0x59, b"\x01", bytearray(1))


def test_scan_continues_after_address_nack(backend):
    module, device = backend
    device.script(
        # 8: first transfer, so the status is checked first
        response(),
        response(),
        response(),
        # 9: the engine is ready, so no check; the status reports the NACK
        response(),
        response(nack=True),
        # 10: after the NACK, check, cancel, then write
        response(state=module.RESP_I2C_WRADDRL_NACK, nack=True),
        response(),
        response(),
        response(),
    )
    assert module.mcp2221.i2c_scan(start=8, end=10) == [8, 10]
    assert [report[0] for report in device.commands] == [
        0x10,
        0x90,
        0x10,
        0x90,
        0x10,
        0x10,
        0x10,
        0x90,
        0x10,
    ]
    assert device.commands[6][:3] == b"\x10\x00\x10"  # the cancel
    assert [report[3] for report in device.commands if report[0] == 0x90] == [
        8 << 1,
        9 << 1,
        10 << 1,
    ]


def test_successful_write_preserves_chunking(backend):
    module, device = backend
    device.script(*[response()] * 6)
    data = bytes(range(61))
    assert module.mcp2221.i2c_writeto(0x59, data) is None
    writes = [report for report in device.commands if report[0] == 0x90]
    assert len(writes) == 2
    assert writes[0] == bytes([0x90, 61, 0, 0xB2]) + data[:60]
    assert writes[1][:5] == bytes([0x90, 61, 0, 0xB2, 60])


@pytest.mark.parametrize("combined", [False, True])
def test_successful_read_preserves_data_and_commands(backend, combined):
    module, device = backend
    if combined:
        reports = [
            response(),
            response(),
            response(state=module.RESP_I2C_WRITINGNOSTOP),
        ]
    else:
        reports = [response()]
    reports.extend(
        [response(), response(state=module.RESP_READ_COMPL, count=3, data=b"abc")]
    )
    device.script(*reports)
    buffer = bytearray(3)
    if combined:
        result = module.mcp2221.i2c_writeto_then_readfrom(0x59, b"\x01", buffer)
        expected = [0x10, 0x94, 0x10, 0x93, 0x40]
    else:
        result = module.mcp2221.i2c_readfrom_into(0x59, buffer)
        expected = [0x10, 0x91, 0x40]
    assert result is None
    assert buffer == b"abc"
    assert [report[0] for report in device.commands] == expected


def test_hid_oserror_is_not_replaced(backend):
    module, device = backend
    error = OSError("USB disconnected")
    device.script(error)
    with pytest.raises(OSError) as raised:
        module.mcp2221.i2c_writeto(0x59, b"\x01")
    assert raised.value is error


def test_gpio_configuration_error_remains_runtimeerror(backend):
    module, device = backend
    report = response()
    report[2] = 0xEE
    device.script(report)
    with pytest.raises(RuntimeError, match="Pin is not set for GPIO operation"):
        module.mcp2221.gpio_get_pin(0)


def finish_a_write(module, device):
    """Complete a one-byte write, leaving the driver's engine-ready flag set."""
    device.script(*[response()] * 3)
    module.mcp2221.i2c_writeto(0x59, b"\x01")
    assert module.mcp2221._i2c_ready  # pylint: disable=protected-access


def commands(device):
    """Command bytes the driver sent since the last script()."""
    return [report[0] for report in device.commands]


def test_write_after_a_finished_transfer_skips_the_status_check(backend):
    module, device = backend
    device.script(*[response()] * 5)
    module.mcp2221.i2c_writeto(0x59, b"\x01")
    module.mcp2221.i2c_writeto(0x59, b"\x02")
    assert commands(device) == [0x10, 0x90, 0x10, 0x90, 0x10]


def test_register_read_after_a_finished_transfer_takes_four_round_trips(backend):
    module, device = backend
    nostop = response(state=module.RESP_I2C_WRITINGNOSTOP)
    data = response(state=module.RESP_READ_COMPL, count=1, data=b"x")
    device.script(response(), response(), nostop, response(), data)
    module.mcp2221.i2c_writeto_then_readfrom(0x59, b"\x01", bytearray(1))
    device.script(response(), nostop, response(), data)
    buffer = bytearray(1)
    module.mcp2221.i2c_writeto_then_readfrom(0x59, b"\x01", buffer)
    assert commands(device) == [0x94, 0x10, 0x93, 0x40]
    assert buffer == b"x"


@pytest.mark.parametrize("left", [0x45, 0x25])
def test_write_refused_by_an_engine_left_busy_cancels_and_resends(backend, left):
    """On hardware, a write sent while the engine is still in a write-no-stop
    (0x45) or holds an earlier NACK (0x25) is refused with result 1 and that
    state, and isn't started."""
    module, device = backend
    device.script(*[response()] * 3)
    module.mcp2221.i2c_writeto(0x59, b"\x01")
    device.script(
        response(result=1, state=left),
        response(state=left),
        response(),
        response(),
        response(),
    )
    module.mcp2221.i2c_writeto(0x59, b"\x02")
    assert commands(device) == [0x90, 0x10, 0x10, 0x90, 0x10]
    assert device.commands[2][:3] == b"\x10\x00\x10"  # the cancel
    assert device.commands[3][4] == 0x02


def test_refused_again_after_the_check_is_still_an_error(backend):
    module, device = backend
    device.script(*[response()] * 3)
    module.mcp2221.i2c_writeto(0x59, b"\x01")
    refused = response(result=1, state=module.RESP_I2C_WRADDRL_NACK)
    device.script(refused, response(), refused)
    with pytest.raises(OSError, match="Unrecoverable I2C state failure"):
        module.mcp2221.i2c_writeto(0x59, b"\x02")


def test_transfer_after_a_failure_checks_the_status_first(backend):
    module, device = backend
    device.script(response(), response(), response(nack=True))
    with pytest.raises(OSError, match="NACK"):
        module.mcp2221.i2c_writeto(0x59, b"\x01")
    device.script(*[response()] * 3)
    module.mcp2221.i2c_writeto(0x59, b"\x01")
    assert commands(device) == [0x10, 0x90, 0x10]


def test_nack_flag_from_an_earlier_transfer_is_ignored_while_sending(backend):
    """A cancel leaves an earlier NACK flag set. On hardware the chip clears it
    when the next transfer starts, but it is not trusted while data goes out."""
    module, device = backend
    device.script(
        response(),
        response(),
        response(state=module.RESP_I2C_PARTIALDATA, nack=True),
        response(),
    )
    module.mcp2221.i2c_writeto(0x59, bytes(10))
    assert commands(device) == [0x10, 0x90, 0x10, 0x10]


def test_long_write_still_waits_between_chunks(backend):
    module, device = backend
    device.script(
        response(),
        response(),
        response(state=module.RESP_I2C_PARTIALDATA),
        response(),
        response(),
        response(),
    )
    module.mcp2221.i2c_writeto(0x59, bytes(61))
    assert commands(device) == [0x10, 0x90, 0x10, 0x10, 0x90, 0x10]


def test_read_refused_by_an_engine_left_busy_cancels_and_resends(backend):
    module, device = backend
    device.script(*[response()] * 3)
    module.mcp2221.i2c_writeto(0x59, b"\x01")
    device.script(
        response(result=1),
        response(state=module.RESP_I2C_WRADDRL_NACK),
        response(),
        response(),
        response(state=module.RESP_READ_COMPL, count=1, data=b"y"),
    )
    buffer = bytearray(1)
    module.mcp2221.i2c_readfrom_into(0x59, buffer)
    assert commands(device) == [0x91, 0x10, 0x10, 0x91, 0x40]
    assert buffer == b"y"


def test_read_failure_makes_the_next_transfer_check_first(backend):
    module, device = backend
    finish_a_write(module, device)
    device.script(response(), response(state=module.RESP_ADDR_NACK))
    with pytest.raises(OSError, match="I2C NACK"):
        module.mcp2221.i2c_readfrom_into(0x59, bytearray(1))
    assert commands(device) == [0x91, 0x40]  # the read itself skipped the check
    device.script(*[response()] * 3)
    module.mcp2221.i2c_writeto(0x59, b"\x01")
    assert commands(device) == [0x10, 0x90, 0x10]


def test_plain_read_cancels_a_write_left_without_a_stop(backend):
    """On hardware the chip refuses a plain read (0x91) while a write-no-stop
    is pending; only the repeated-start read (0x93) continues it."""
    module, device = backend
    device.script(
        response(state=module.RESP_I2C_WRITINGNOSTOP),
        response(),
        response(),
        response(state=module.RESP_READ_COMPL, count=1, data=b"z"),
    )
    buffer = bytearray(1)
    module.mcp2221.i2c_readfrom_into(0x59, buffer)
    assert commands(device) == [0x10, 0x10, 0x91, 0x40]
    assert device.commands[1][:3] == b"\x10\x00\x10"  # the cancel
    assert buffer == b"z"


def test_busy_later_chunk_is_retried_without_a_cancel(backend):
    """Only a refusal of the first chunk means the engine was left busy."""
    module, device = backend
    finish_a_write(module, device)
    device.script(
        response(),
        response(),
        response(result=1, state=module.RESP_I2C_PARTIALDATA),
        response(),
        response(),
    )
    module.mcp2221.i2c_writeto(0x59, bytes(61))
    assert commands(device) == [0x90, 0x10, 0x90, 0x90, 0x10]


def test_zero_length_write_probes_the_address(backend):
    module, device = backend
    device.script(*[response()] * 3)
    module.mcp2221.i2c_writeto(0x59, b"")
    assert commands(device) == [0x10, 0x90, 0x10]
    assert device.commands[1][1:3] == b"\x00\x00"


def test_zero_length_write_refused_by_a_busy_engine_is_resent(backend):
    module, device = backend
    finish_a_write(module, device)
    device.script(
        response(result=1, state=module.RESP_I2C_WRADDRL_NACK),
        response(state=module.RESP_I2C_WRADDRL_NACK),
        response(),
        response(),
        response(),
    )
    module.mcp2221.i2c_writeto(0x59, b"")
    assert commands(device) == [0x90, 0x10, 0x10, 0x90, 0x10]


@pytest.mark.parametrize(
    "left, expected",
    [
        # still waiting for the read: continue it without a cancel
        (0x45, [0x10, 0x94, 0x10, 0x93, 0x10, 0x93, 0x40]),
        # anything else: cancel, then resend the read
        (0x25, [0x10, 0x94, 0x10, 0x93, 0x10, 0x10, 0x93, 0x40]),
    ],
)
def test_refused_repeated_start_read(backend, left, expected):
    module, device = backend
    nostop = response(state=module.RESP_I2C_WRITINGNOSTOP)
    after_check = [response(state=left)] + ([] if left == 0x45 else [response()])
    device.script(
        response(),
        response(),
        nostop,
        response(result=1),
        *after_check,
        response(),
        response(state=module.RESP_READ_COMPL, count=1, data=b"x"),
    )
    buffer = bytearray(1)
    module.mcp2221.i2c_writeto_then_readfrom(0x59, b"\x01", buffer)
    assert commands(device) == expected
    assert buffer == b"x"


def test_read_refused_again_after_the_check_is_an_error(backend):
    module, device = backend
    finish_a_write(module, device)
    device.script(
        response(result=1),
        response(state=module.RESP_I2C_WRADDRL_NACK),
        response(),
        response(result=1),
    )
    with pytest.raises(OSError, match="Unrecoverable I2C read failure"):
        module.mcp2221.i2c_readfrom_into(0x59, bytearray(1))
    assert commands(device) == [0x91, 0x10, 0x10, 0x91]
    assert not module.mcp2221._i2c_ready  # pylint: disable=protected-access


def test_long_read_after_a_finished_transfer(backend):
    module, device = backend
    finish_a_write(module, device)
    device.script(
        response(),
        response(state=module.RESP_READ_PARTIAL, count=60, data=bytes(4)),
        response(state=module.RESP_READ_COMPL, count=4, data=b"abcd"),
    )
    buffer = bytearray(64)
    module.mcp2221.i2c_readfrom_into(0x59, buffer)
    assert commands(device) == [0x91, 0x40, 0x40]
    assert buffer[60:] == b"abcd"
    assert module.mcp2221._i2c_ready  # pylint: disable=protected-access


def test_zero_length_read_leaves_the_next_transfer_checking(backend):
    module, device = backend
    finish_a_write(module, device)
    device.script(response())
    module.mcp2221.i2c_readfrom_into(0x59, bytearray(0))
    assert commands(device) == [0x91]
    assert not module.mcp2221._i2c_ready  # pylint: disable=protected-access


def test_last_chunk_wait_is_bounded(backend):
    """Upstream waited on partial data indefinitely; now it shares the retry limit."""
    module, device = backend
    device.script(
        response(),
        response(),
        *[response(state=module.RESP_I2C_PARTIALDATA)] * module.MCP2221_RETRY_MAX,
    )
    with pytest.raises(OSError, match="max retries"):
        module.mcp2221.i2c_writeto(0x59, bytes(10))
