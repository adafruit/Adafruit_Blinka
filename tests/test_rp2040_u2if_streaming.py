# SPDX-FileCopyrightText: 2026 Joe Freeman
#
# SPDX-License-Identifier: MIT

"""u2if SPI and NeoPixel writes over the CDC serial stream, with an inert HID and
serial port."""

import importlib.util
import re
import sys
from collections import deque
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock
import warnings

import pytest

# Pytest supplies the named fixtures.
# pylint: disable=redefined-outer-name,protected-access

SOURCE = (
    Path(__file__).parents[1]
    / "src/adafruit_blinka/microcontroller/rp2040_u2if/rp2040_u2if.py"
)
VID, PID = 0xCAFE, 0x4005
OK, NOK = 0x01, 0x02
SPI0_WRITE, SPI1_WRITE = 0x62, 0x72
SPI0_STREAM, SPI1_STREAM = 0x64, 0x74
I2C0_WRITE = 0x82
WS2812B_WRITE = 0xA2
STREAM_COMMANDS = {0x64, 0x74, 0x84, 0x94, WS2812B_WRITE}
# USB serial numbers as the u2if firmware reports them: "0x" and the chip ID
BOARD_A, BOARD_B = "0xE6616407E353672D", "0xE660D05113227730"


def report(*data):
    """A 64-byte HID input report, as a list of ints like hidapi returns."""
    return list(bytes(data) + bytes(64 - len(data)))


class FakeClock:
    """time.monotonic and time.sleep replacement. Time only moves when a read
    times out or the driver sleeps."""

    def __init__(self):
        self.now = 1000.0
        self.sleeps = []

    def monotonic(self):
        """Current fake time."""
        return self.now

    def sleep(self, seconds):
        """Record the delay and move the clock past it."""
        self.sleeps.append(seconds)
        self.now += seconds


class FakeSerial:
    """Records what the driver sends to the CDC data port."""

    def __init__(self, device="/dev/fake"):
        self.device = device
        self.data = bytearray()
        self.writes = []
        self.events = []
        self.write_error = None
        self._write_timeout = None  # pyserial's default: write() blocks
        self.write_timeouts = []
        self.timeout_sets = []  # each set reconfigures the port in pyserial
        self.stalled = False  # the board stops reading the port
        self.timeout_error = TimeoutError  # replaced by FakePorts.install

    @property
    def write_timeout(self):
        """pyserial's getter returns the stored value without touching the port."""
        return self._write_timeout

    @write_timeout.setter
    def write_timeout(self, timeout):
        """pyserial reconfigures an open port on every set, even to the same
        value; on Windows that costs about 15 ms."""
        self.timeout_sets.append(timeout)
        self._write_timeout = timeout

    def write(self, data):
        """Record bytes; optionally fail like a disconnected or stalled port."""
        self.write_timeouts.append(self.write_timeout)
        if self.write_error is not None:
            raise self.write_error
        if self.stalled:
            assert self.write_timeout is not None, "driver would block forever"
            raise self.timeout_error("Write timeout")
        self.writes.append(bytes(data))
        self.data += bytes(data)
        return len(data)

    def reset_output_buffer(self):
        """Record the call."""
        self.events.append("reset_output_buffer")

    def flush(self):
        """Record the call."""
        self.events.append("flush")

    def close(self):
        """Record the call."""
        self.events.append("close")


class FakeHid:  # pylint: disable=too-many-instance-attributes
    """Answers each command report with | ID | OK | like the u2if firmware.

    After a stream announcement, the completion report becomes readable once
    the announced number of bytes has been written to the serial port.
    """

    def __init__(self, clock, serial_port, serial_number=BOARD_A):
        self.clock = clock
        self.serial = serial_port
        self.serial_number = serial_number
        self.reports = []
        self.sleeps_at = []  # how many sleeps came before each report
        self.read_timeouts = []
        self.queue = deque()
        self.pending = None  # (cmd, bytes expected, serial length at announce)
        self.announce_status = OK
        self.announce_replies = deque()  # (status, error code) for the next ones
        self.command_replies = {}  # command ID: deque of statuses for the next ones
        self.completion_status = OK
        self.silent_ids = set()  # commands that never get their immediate reply
        self.drop_completion = False
        self.completion_delay = 0.0  # seconds from the last byte to the report

    def write(self, data):
        """Record the 64-byte report (after hidapi's leading report-ID byte)."""
        assert len(data) == 65 and data[0] == 0
        cmd = data[1]
        self.reports.append(bytes(data[1:]))
        self.sleeps_at.append(len(self.clock.sleeps))
        if cmd in self.silent_ids:
            return len(data)
        if cmd in STREAM_COMMANDS:
            count = int.from_bytes(data[2:6], "little")
            if self.announce_replies:
                status, error = self.announce_replies.popleft()
            else:
                status, error = self.announce_status, 0
            if status == OK:  # the firmware only waits for data it accepted
                self.pending = (cmd, count, len(self.serial.data))
            self.queue.append(report(cmd, status, error))
        else:
            replies = self.command_replies.get(cmd)
            self.queue.append(report(cmd, replies.popleft() if replies else OK))
        return len(data)

    def read(self, size, timeout_ms=None):
        """Return the next report, or [] on timeout as hidapi does."""
        assert size == 64
        self.read_timeouts.append(timeout_ms)
        if self.queue:
            return self.queue.popleft()
        if self.pending is not None and not self.drop_completion:
            cmd, count, mark = self.pending
            if len(self.serial.data) - mark >= count:
                self.pending = None
                self.clock.now += self.completion_delay
                return report(cmd, self.completion_status)
        assert timeout_ms is not None, "driver would block forever"
        self.clock.now += timeout_ms / 1000
        return []

    def get_serial_number_string(self):
        """The USB serial number of the opened board, as hidapi returns it."""
        return self.serial_number

    def sent(self, cmd):
        """Reports sent with this command ID."""
        return [r for r in self.reports if r[0] == cmd]


def listing(port, serial_number=BOARD_A, usb_id=(VID, PID)):
    """A comports() entry for a fake port."""
    return SimpleNamespace(
        vid=usb_id[0], pid=usb_id[1], device=port.device, serial_number=serial_number
    )


class FakePorts:
    """Stand-in for the pyserial package, injected through sys.modules."""

    def __init__(self, port):
        self.port = port
        self.ports = {port.device: port}
        self.comports_calls = 0
        self.open_calls = 0
        self.open_error = None
        self.listed = [listing(port)]
        # pylint: disable=invalid-name
        self.SerialException = None
        self.SerialTimeoutException = None

    def add(self, port, serial_number, first=False):
        """Plug in another board's serial port, listed first or last."""
        self.ports[port.device] = port
        port.timeout_error = self.SerialTimeoutException
        entry = listing(port, serial_number)
        if first:
            self.listed.insert(0, entry)
        else:
            self.listed.append(entry)

    def install(self, monkeypatch):
        """Put fake serial, serial.tools and serial.tools.list_ports in sys.modules."""
        serial_mod = ModuleType("serial")
        tools = ModuleType("serial.tools")
        list_ports = ModuleType("serial.tools.list_ports")

        class SerialException(OSError):
            """pyserial's exception is an IOError subclass."""

        class SerialTimeoutException(SerialException):
            """Raised by pyserial's write() when write_timeout expires."""

        def comports():
            self.comports_calls += 1
            return list(self.listed)

        def open_port(device):
            self.open_calls += 1
            if self.open_error is not None:
                raise self.open_error
            return self.ports[device]

        serial_mod.Serial = open_port
        serial_mod.SerialException = SerialException
        serial_mod.SerialTimeoutException = SerialTimeoutException
        serial_mod.tools = tools
        tools.list_ports = list_ports
        list_ports.comports = comports
        monkeypatch.setitem(sys.modules, "serial", serial_mod)
        monkeypatch.setitem(sys.modules, "serial.tools", tools)
        monkeypatch.setitem(sys.modules, "serial.tools.list_ports", list_ports)
        self.SerialException = SerialException
        self.SerialTimeoutException = SerialTimeoutException
        for port in self.ports.values():
            port.timeout_error = SerialTimeoutException


@pytest.fixture
def u2if(monkeypatch):
    """The real driver module with fake HID, serial and clock."""
    clock = FakeClock()
    port = FakeSerial()
    device = FakeHid(clock, port)
    ports = FakePorts(port)
    ports.install(monkeypatch)

    hid = ModuleType("hid")
    hid.device = lambda: device
    spec = importlib.util.spec_from_file_location("_test_rp2040_u2if", SOURCE)
    module = importlib.util.module_from_spec(spec)
    with monkeypatch.context() as imports:
        imports.setitem(sys.modules, "hid", hid)
        spec.loader.exec_module(module)
    module.time = SimpleNamespace(monotonic=clock.monotonic, sleep=clock.sleep)

    driver = module.RP2040_u2if()
    driver._vid, driver._pid = VID, PID
    driver._hid = device
    driver._opened = True
    driver.spi_set_port(0)
    return SimpleNamespace(
        driver=driver,
        hid=device,
        port=port,
        ports=ports,
        clock=clock,
    )


def hid_payload(device):
    """The SPI data bytes sent in HID write reports."""
    return b"".join(c[2 : 2 + c[1]] for c in device.sent(SPI0_WRITE))


# 1
def test_192_bytes_stay_on_hid(u2if):
    u2if.driver.spi_write(bytes(range(192)))
    chunks = u2if.hid.sent(SPI0_WRITE)
    assert [c[1] for c in chunks] == [61, 61, 61, 9]
    assert hid_payload(u2if.hid) == bytes(range(192))
    assert not u2if.hid.sent(SPI0_STREAM)
    assert not u2if.port.data
    assert u2if.ports.comports_calls == 0


# 2
def test_193_bytes_stream_over_serial(u2if):
    buf = bytes(i & 0xFF for i in range(193))
    u2if.driver.spi_write(buf)
    announce = u2if.hid.sent(SPI0_STREAM)
    assert len(announce) == 1
    assert announce[0][:5] == bytes([0x64, 0xC1, 0x00, 0x00, 0x00])
    assert u2if.port.data == buf
    assert not u2if.hid.sent(SPI0_WRITE)
    assert u2if.hid.pending is None  # completion was read
    assert u2if.port.events == ["reset_output_buffer"]


# 3
@pytest.mark.parametrize(
    "size, kwargs, sent",
    [
        (500, {"start": 10, "end": 490}, (10, 490)),  # 480 bytes: no pad byte
        (500, {"start": 5}, (5, 500)),
        (500, {"end": 501}, (0, 500)),  # past the buffer: announces 500, not 501
        (500, {"end": 0}, (0, 0)),  # nothing, not the whole buffer
        (100, {"end": 101}, (0, 100)),  # the HID path sends the same slice
    ],
)
def test_start_and_end_slice_the_buffer_like_circuitpython(u2if, size, kwargs, sent):
    buf = bytes(i & 0xFF for i in range(size))
    expected = buf[sent[0] : sent[1]]
    streamed = len(expected) > 192
    u2if.driver.spi_write(buf, **kwargs)
    announced = [int.from_bytes(a[1:5], "little") for a in u2if.hid.sent(SPI0_STREAM)]
    assert announced == ([len(expected)] if streamed else [])
    assert u2if.port.data == (expected if streamed else b"")
    assert hid_payload(u2if.hid) == (b"" if streamed else expected)
    assert u2if.hid.pending is None  # completion was read, no timeout


# 4
def test_multiple_of_64_gets_a_pad_byte_but_announces_the_real_size(u2if):
    u2if.driver.spi_write(bytes([0x55]) * 256)
    announce = u2if.hid.sent(SPI0_STREAM)[0]
    assert int.from_bytes(announce[1:5], "little") == 256
    assert u2if.port.writes == [bytes([0x55]) * 256, b"\x00"]


# 5
def test_completion_nok_raises(u2if):
    u2if.hid.completion_status = NOK
    with pytest.raises(RuntimeError, match="SPI write error"):
        u2if.driver.spi_write(bytes(1000))


def test_hid_chunk_nok_raises(u2if):
    u2if.hid.queue.append(report(SPI0_WRITE, NOK))  # answers the first chunk
    with pytest.raises(RuntimeError, match="SPI write error"):
        u2if.driver.spi_write(bytes(100))
    assert len(u2if.hid.sent(SPI0_WRITE)) == 1


def test_announce_nok_raises_before_sending(u2if):
    u2if.hid.announce_status = NOK
    with pytest.raises(RuntimeError, match="announce"):
        u2if.driver.spi_write(bytes(1000))
    assert not u2if.port.data
    assert u2if.hid.pending is None
    u2if.hid.announce_status = OK
    u2if.driver.spi_write(bytes(1000))  # the session is still usable
    assert u2if.port.data == bytes(1000)


# 6
@pytest.mark.parametrize("size", [100, 1000])  # HID path, streamed path
def test_spi1_uses_its_own_commands(u2if, size):
    u2if.driver.spi_set_port(1)
    u2if.driver.spi_write(bytes(size))
    assert {r[0] for r in u2if.hid.reports} == {
        SPI1_WRITE if size == 100 else SPI1_STREAM
    }


# 7
def test_i2c_writes_are_unchanged(u2if):
    u2if.driver.i2c_set_port(0)
    u2if.driver._i2c_write(0x3C, bytes(1025))
    assert {r[0] for r in u2if.hid.reports} == {I2C0_WRITE}
    assert not u2if.port.data
    assert u2if.ports.comports_calls == 0


# 8
FALLBACKS = {
    "no_pyserial": "pyserial is not installed",
    "open_fails": "cannot open /dev/fake: permission denied",
    "no_matching_port": "no serial port with USB serial number " + BOARD_A,
    "hid_serial_empty": "the HID device reports no USB serial number",
    "hid_serial_unreadable": "the HID device reports no USB serial number",
}


@pytest.mark.parametrize("failure", list(FALLBACKS))
def test_falls_back_to_hid_with_one_warning(u2if, monkeypatch, failure):
    other = FakeSerial("/dev/other")
    if failure == "no_pyserial":
        monkeypatch.setitem(sys.modules, "serial", None)
    elif failure == "open_fails":
        u2if.ports.open_error = OSError("permission denied")
    elif failure == "no_matching_port":
        # another board's port, and this serial number under another USB ID
        u2if.ports.ports[other.device] = other
        u2if.ports.listed = [
            listing(other, BOARD_B),
            listing(other, BOARD_A, usb_id=(0x239A, 0x0105)),
        ]
    elif failure == "hid_serial_empty":
        u2if.hid.serial_number = ""
        u2if.ports.listed = [listing(u2if.port, "")]
    else:

        def unreadable():
            raise OSError("read error")

        monkeypatch.setattr(u2if.hid, "get_serial_number_string", unreadable)

    with pytest.warns(UserWarning, match=re.escape(FALLBACKS[failure])):
        u2if.driver.spi_write(bytes(1000))
    assert not u2if.hid.sent(SPI0_STREAM)
    assert not u2if.port.data and not other.data
    assert sum(c[1] for c in u2if.hid.sent(SPI0_WRITE)) == 1000

    calls = (u2if.ports.comports_calls, u2if.ports.open_calls)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        u2if.driver.spi_write(bytes(1000))
    assert (u2if.ports.comports_calls, u2if.ports.open_calls) == calls
    assert sum(c[1] for c in u2if.hid.sent(SPI0_WRITE)) == 2000


# 9
def test_failed_serial_write_raises(u2if):
    u2if.driver.spi_write(bytes(1000))  # opens the port
    u2if.port.write_error = u2if.ports.SerialException("device disconnected")
    with pytest.raises(u2if.ports.SerialException, match="disconnected"):
        u2if.driver.spi_write(bytes(1000))


# 10
def test_stale_report_with_another_id_is_skipped(u2if):
    u2if.hid.queue.append(report(WS2812B_WRITE, OK))  # e.g. a late NeoPixel reply
    u2if.driver.spi_write(bytes(1000))
    assert u2if.port.data == bytes(1000)
    assert u2if.hid.pending is None  # the completion itself was read


# 11
def test_neopixel_reuses_the_port_opened_for_spi(u2if):
    u2if.driver.spi_write(bytes(1000))
    assert u2if.ports.comports_calls == 1
    pin = SimpleNamespace(_pin=SimpleNamespace(id=12))
    u2if.driver.neopixel_write(pin, bytes(30))
    assert u2if.ports.comports_calls == 1
    assert u2if.ports.open_calls == 1
    assert u2if.port.data.endswith(bytes(30))


# 12
@pytest.mark.parametrize(
    "lost, waits_ms, sent",
    [
        ("announce", [2000], 0),  # before any data is sent
        # 2 s margin + twice the bus time of 1000 bytes at the default 100 kHz
        ("completion", [2000, pytest.approx(2160, abs=1)], 1000),
    ],
)
def test_missing_reply_times_out(u2if, lost, waits_ms, sent):
    if lost == "announce":
        u2if.hid.silent_ids.add(SPI0_STREAM)
    else:
        u2if.hid.drop_completion = True
    with pytest.raises(TimeoutError):
        u2if.driver.spi_write(bytes(1000))
    assert u2if.hid.read_timeouts == waits_ms
    assert len(u2if.port.data) == sent


# Review of eb307a6, case 2: two boards with the same VID and PID
def test_streams_to_the_port_with_the_hid_serial_number(u2if):
    """The other board's port is listed first, and Windows reports serial
    numbers in capitals."""
    other = FakeSerial("/dev/other")
    u2if.ports.add(other, BOARD_B, first=True)
    u2if.ports.listed[1] = listing(u2if.port, BOARD_A.upper())
    u2if.driver.spi_write(bytes(1000))
    assert not other.data
    assert u2if.port.data == bytes(1000)


def test_neopixel_without_a_matching_port_raises(u2if):
    u2if.ports.listed = []
    u2if.ports.add(FakeSerial("/dev/other"), BOARD_B)
    pin = SimpleNamespace(_pin=SimpleNamespace(id=12))
    with pytest.raises(RuntimeError, match="com port"):
        u2if.driver.neopixel_write(pin, bytes(30))


def test_spi_does_not_reuse_a_port_from_another_board(u2if):
    """A port opened earlier must have been paired too, so SPI can reuse it."""
    other = FakeSerial("/dev/other")
    u2if.ports.add(other, BOARD_B, first=True)
    pin = SimpleNamespace(_pin=SimpleNamespace(id=12))
    u2if.driver.neopixel_write(pin, bytes(30))
    u2if.driver.spi_write(bytes(1000))
    assert not other.data
    assert u2if.port.data == bytes(30) + bytes(1000)


# Review of eb307a6, case 3: a stalled serial port
def test_stalled_serial_write_times_out(u2if):
    u2if.driver.spi_write(bytes(1000))  # opens the port
    u2if.port.stalled = True
    with pytest.raises(TimeoutError):
        u2if.driver.spi_write(bytes(1000))
    # 2 s margin + twice the bus time of 1000 bytes at 100 kHz is 2.16 s,
    # rounded up to whole seconds so writes of other sizes reuse it
    assert u2if.port.write_timeouts[-1] == 3


# Review of 1b4a96c, case 1: setting write_timeout reconfigures the port, which
# took about 30 ms per streamed write on Windows (set, then cleared)
def test_write_timeout_is_whole_seconds_and_set_only_when_it_changes(u2if):
    u2if.driver.spi_configure(24_000_000)
    for size in (193, 8000, 193):  # 2.0001 s and 2.005 s both round up to 3
        u2if.driver.spi_write(bytes(size))
    assert u2if.port.timeout_sets == [3]
    u2if.driver.spi_configure(100_000)
    u2if.driver.spi_write(bytes(1000))  # 2.16 s
    u2if.driver.spi_write(bytes(115_200))  # 20.4 s
    u2if.driver.spi_write(bytes(115_200))
    assert u2if.port.timeout_sets == [3, 21]


# NeoPixel writes: no unbounded waits, no fixed 100 ms sleep
WS2812B_INIT, WS2812B_DEINIT = 0xA0, 0xA1
PIXEL_TIME = 24 / 800_000  # seconds per pixel at 800 kHz
LATCH_TIME = 0.0003


def pin_on(gpio):
    """A DigitalInOut-like object for a pin number."""
    return SimpleNamespace(_pin=SimpleNamespace(id=gpio))


FRAME_1000 = 1000 * PIXEL_TIME + LATCH_TIME  # 30.3 ms on the wire


@pytest.mark.parametrize("gap", [0.02, 1])
def test_next_neopixel_write_waits_out_the_rest_of_the_strip_time(u2if, gap):
    u2if.hid.completion_delay = 0.005  # the strip starts when the report is sent
    u2if.driver.neopixel_write(pin_on(12), bytes(4000))
    u2if.clock.now += gap  # time the program spends elsewhere counts
    u2if.driver.neopixel_write(pin_on(12), bytes(4000))
    expected = [FRAME_1000 - gap] if gap < FRAME_1000 else []
    assert u2if.clock.sleeps == pytest.approx(expected)
    # each write clears the output buffer first and never calls flush()
    assert u2if.port.events == ["reset_output_buffer"] * 2


def test_neopixel_write_announces_the_real_size_and_pads_64_multiples(u2if):
    u2if.driver.neopixel_write(pin_on(12), bytes(64))  # 16 pixels
    announce = u2if.hid.sent(WS2812B_WRITE)[0]
    assert int.from_bytes(announce[1:5], "little") == 64
    assert u2if.port.writes == [bytes(64), b"\x00"]


@pytest.mark.parametrize("nbytes", [0, 3])
def test_write_of_less_than_one_pixel_sends_nothing(u2if, nbytes):
    # The firmware would start a transfer that never finishes and refuse every
    # later write on the pin as busy.
    u2if.driver.neopixel_write(pin_on(12), bytes(nbytes))
    assert u2if.hid.reports == []
    assert u2if.port.events == [] and u2if.port.writes == []


def test_busy_reply_is_retried(u2if):
    u2if.hid.announce_replies.append((NOK, 0x02))  # transfer already in progress
    u2if.driver.neopixel_write(pin_on(12), bytes(120))
    assert len(u2if.hid.sent(WS2812B_WRITE)) == 2
    assert u2if.port.data == bytes(120)


# Refused writes get their full reply, so later writes still work
@pytest.mark.parametrize(
    "refuse, match, elapsed, data_sent",
    [
        pytest.param(
            lambda h: h.announce_replies.append((NOK, 0x01)),
            "too many pixel",
            0,
            False,
            id="too-many-pixels",
        ),
        pytest.param(
            lambda h: h.announce_replies.extend([(NOK, 0x02)] * 1000),
            "already in progress",
            0.1,  # busy replies are retried for 100 ms
            False,
            id="stays-busy",
        ),
        pytest.param(
            lambda h: h.announce_replies.append((NOK, 0x07)),
            r"write error\.$",
            0,
            False,
            id="unknown-error",
        ),
        pytest.param(
            lambda h: setattr(h, "completion_status", NOK),
            "flush",
            0,
            True,
            id="completion-nok",
        ),
    ],
)
def test_a_refused_neopixel_write_raises_and_leaves_later_writes_working(
    u2if, refuse, match, elapsed, data_sent
):
    refuse(u2if.hid)
    start = u2if.clock.now
    with pytest.raises(RuntimeError, match=match):
        u2if.driver.neopixel_write(pin_on(12), bytes(120))
    assert u2if.clock.now - start == pytest.approx(elapsed, abs=0.005)
    assert bool(u2if.port.data) == data_sent
    u2if.hid.announce_replies.clear()
    u2if.hid.completion_status = OK
    u2if.driver.neopixel_write(pin_on(12), bytes(120))
    assert u2if.port.data.endswith(bytes(120))


# Writes to another pin move the NeoPixel output
def test_pin_is_set_up_once_and_again_when_it_changes(u2if):
    for gpio in (12, 12, 16, 12):
        u2if.driver.neopixel_write(pin_on(gpio), bytes(120))
    assert [r[1] for r in u2if.hid.sent(WS2812B_INIT)] == [12, 16, 12]
    assert len(u2if.hid.sent(WS2812B_DEINIT)) == 3


def test_pin_change_waits_for_the_strip_first(u2if):
    """Releasing the pin stops the firmware's transfer, so let it finish."""
    u2if.driver.neopixel_write(pin_on(12), bytes(4000))
    sent = len(u2if.hid.reports)
    u2if.driver.neopixel_write(pin_on(16), bytes(120))
    assert u2if.hid.reports[sent][0] == WS2812B_DEINIT
    assert u2if.hid.sleeps_at[sent] == 1  # the wait came before DEINIT
    assert u2if.clock.sleeps == [pytest.approx(FRAME_1000)]


def test_failed_pin_setup_is_retried_on_the_next_write(u2if):
    u2if.hid.command_replies[WS2812B_INIT] = deque([NOK])
    with pytest.raises(RuntimeError, match="init"):
        u2if.driver.neopixel_write(pin_on(12), bytes(120))
    u2if.driver.neopixel_write(pin_on(12), bytes(120))
    # a failed move leaves no pin set up, so the old pin is set up again
    u2if.hid.command_replies[WS2812B_INIT] = deque([NOK])
    with pytest.raises(RuntimeError, match="init"):
        u2if.driver.neopixel_write(pin_on(16), bytes(120))
    u2if.driver.neopixel_write(pin_on(12), bytes(120))
    assert [r[1] for r in u2if.hid.sent(WS2812B_INIT)] == [12, 12, 16, 12]
    assert u2if.port.data == bytes(240)


@pytest.mark.parametrize("silent", [WS2812B_DEINIT, WS2812B_INIT])
def test_missing_pin_setup_reply_times_out(u2if, silent):
    u2if.hid.silent_ids.add(silent)
    start = u2if.clock.now
    with pytest.raises(TimeoutError):
        u2if.driver.neopixel_write(pin_on(12), bytes(120))
    assert u2if.clock.now - start == pytest.approx(2.0, abs=0.01)
    assert not u2if.port.data


def test_stale_reply_does_not_hide_a_failed_pin_setup(u2if):
    u2if.hid.queue.append(report(SPI0_WRITE, OK))  # a stale reply
    u2if.hid.command_replies[WS2812B_INIT] = deque([NOK])
    with pytest.raises(RuntimeError, match="init"):
        u2if.driver.neopixel_write(pin_on(12), bytes(120))
    assert not u2if.port.data


# Setting up the NeoPixel pin for another use
@pytest.mark.parametrize(
    "set_up",
    [
        pytest.param(lambda driver: driver.gpio_init_pin(12, 1, 0), id="gpio"),
        pytest.param(lambda driver: driver.adc_init_pin(12), id="adc"),
        pytest.param(
            lambda driver: driver.pwm_configure(SimpleNamespace(id=12)), id="pwm"
        ),
    ],
)
def test_setting_up_the_neopixel_pin_waits_then_frees_it(u2if, set_up):
    u2if.driver.neopixel_write(pin_on(12), bytes(4000))
    sent = len(u2if.hid.reports)
    set_up(u2if.driver)
    assert u2if.hid.sleeps_at[sent] == 1  # the strip finished first
    assert u2if.clock.sleeps[0] == pytest.approx(FRAME_1000)
    u2if.driver.neopixel_write(pin_on(12), bytes(120))
    assert [r[1] for r in u2if.hid.sent(WS2812B_INIT)] == [12, 12]


def test_setting_up_another_pin_does_not_wait(u2if):
    u2if.driver.neopixel_write(pin_on(12), bytes(4000))
    u2if.driver.gpio_init_pin(13, 1, 0)
    assert u2if.clock.sleeps == []


def bus(driver, name):
    """The u2if spi or i2c module, calling this driver."""
    package = ModuleType("_test_u2if_bus")
    package.__path__ = []
    bridge = ModuleType("_test_u2if_bus.rp2040_u2if")
    bridge.rp2040_u2if = driver
    spec = importlib.util.spec_from_file_location(
        f"_test_u2if_bus.{name}", SOURCE.with_name(f"{name}.py")
    )
    module = importlib.util.module_from_spec(spec)
    imports = {"_test_u2if_bus": package, "_test_u2if_bus.rp2040_u2if": bridge}
    with mock.patch.dict(sys.modules, imports):
        spec.loader.exec_module(module)
    return module


def pins(*gpios):
    """Pin objects for these pin numbers."""
    return [SimpleNamespace(id=gpio) for gpio in gpios]


def bus_port(name, index, firmware_pins, chosen_by=None):
    """A u2if bus port and the pins the u2if firmware gives it.

    chosen_by: the pins passed to the class, SCK or (SCL, SDA). Taken from
    firmware_pins unless Blinka's u2if driver does not know them (None).
    """
    if chosen_by is None:
        spi = name.startswith("SPI")
        chosen_by = firmware_pins[:1] if spi else firmware_pins[::-1]
    return pytest.param(name, index, chosen_by, firmware_pins, id=f"{name}-{index}")


# Every u2if SPI and I2C port Blinka offers, with the pins the u2if firmware
# gives it in board_config.h: SPI (SCK, MOSI, MISO), I2C (SDA, SCL).
BUS_PORTS = [
    bus_port("SPI_Pico", 0, (18, 19, 16)),
    bus_port("SPI_Pico", 1, (10, 11, 12)),
    bus_port("SPI_Feather", 0, (18, 19, 20)),
    bus_port("SPI_Feather_CAN", 1, (14, 15, 8)),
    bus_port("SPI_Feather_EPD", 0, (22, 23)),  # no MISO
    bus_port("SPI_Feather_EPD", 1, (14, 15, 8)),
    bus_port("SPI_Feather_RFM", 1, (14, 15, 8)),
    bus_port("SPI_QTPY", 0, (6, 3, 4)),
    bus_port("SPI_ItsyBitsy", 0, (18, 19, 20)),
    bus_port("SPI_KB2040", 0, (18, 19, 20)),
    bus_port("SPI_MacroPad", 1, None, (26,)),  # bus pins unknown
    bus_port("SPI_Radxa_X4", 0, None, (6,)),
    bus_port("SPI_Radxa_X4", 1, None, (10,)),
    bus_port("I2C_Pico", 0, (4, 5)),
    bus_port("I2C_Pico", 1, (14, 15)),
    bus_port("I2C_Feather", 1, (2, 3)),
    bus_port("I2C_Feather_CAN", 1, (2, 3)),
    bus_port("I2C_Feather_EPD", 1, (2, 3)),
    bus_port("I2C_Feather_RFM", 1, (2, 3)),
    bus_port("I2C_QTPY", 0, (24, 25)),
    bus_port("I2C_QTPY", 1, (22, 23)),
    bus_port("I2C_ItsyBitsy", 1, (2, 3)),
    bus_port("I2C_QT2040_Trinkey", 0, (16, 17)),
    bus_port("I2C_KB2040", 0, (12, 13)),
    bus_port("I2C_MacroPad", 0, None, (21, 20)),
    bus_port("I2C_Radxa_X4", 0, None, (29, 28)),
    bus_port("I2C_Radxa_X4", 1, None, (19, 18)),
]
BUS_SETUP = {"SPI": (0x60, 0x70), "I2C": (0x80, 0x90)}  # per port
BUS_ERROR = {
    "SPI": "No SPI port on specified pin.",
    "I2C": "I2C not found on specified pins.",
}
NO_BUS_PIN = 9  # no u2if SPI or I2C port in Blinka uses GP9


def port_pins(name):
    """The PORT_PINS this class should have: the ports BUS_PORTS lists for
    it with known pins, and no others."""
    rows = (port.values for port in BUS_PORTS)
    return {index: pins for row, index, _, pins in rows if row == name and pins}


@pytest.mark.parametrize("name, index, chosen_by, firmware_pins", BUS_PORTS)
def test_bus_setup_picks_the_port_and_frees_the_neopixel_pin_only_if_it_uses_it(
    u2if, name, index, chosen_by, firmware_pins
):
    kind = name[:3]
    board_class = getattr(bus(u2if.driver, kind.lower()), name)
    assert board_class.PORT_PINS == port_pins(name)  # no extra ports
    # SPI: the next pin up is no SCK; I2C: SDA wrong, then SCL wrong
    scl_or_sck, sda = chosen_by[0], chosen_by[-1]
    wrong = [(scl_or_sck + 1,)] if kind == "SPI" else [(scl_or_sck,) * 2, (sda,) * 2]
    for pin_ids in wrong:
        with pytest.raises(ValueError) as error:
            board_class(*pins(*pin_ids))
        assert str(error.value) == BUS_ERROR[kind]

    def check(neopixel, set_up, *args, hz=100_000, **kwargs):
        u2if.driver.neopixel_write(pin_on(neopixel), bytes(4000))
        sent, slept = len(u2if.hid.reports), len(u2if.clock.sleeps)
        result = set_up(*args, **kwargs)
        assert [r[:6] for r in u2if.hid.reports[sent:]] == [
            bytes([BUS_SETUP[kind][index], 0]) + hz.to_bytes(4, "little")
        ]
        # Unknown pins count as taken: the bus waits for the strip and frees it
        if firmware_pins is None or neopixel in firmware_pins:
            assert u2if.hid.sleeps_at[sent] == slept + 1  # before the bus takes it
            assert u2if.clock.sleeps[slept:] == [pytest.approx(FRAME_1000)]
            assert u2if.driver._neopixel_pin is None
        else:
            assert u2if.clock.sleeps[slept:] == []
            assert u2if.driver._neopixel_pin == neopixel
        return result

    for neopixel in (*(firmware_pins or chosen_by), NO_BUS_PIN):
        device = check(neopixel, board_class, *pins(*chosen_by))
        if kind == "SPI":  # busio.SPI.configure() calls init() for each transaction
            check(neopixel, device.init, baudrate=2_000_000, hz=2_000_000)


# Every wait is bounded, and a lost reply stops later commands
def test_neopixel_writes_share_the_streamed_write_timeout(u2if):
    u2if.driver.spi_write(bytes(1000))
    u2if.driver.neopixel_write(pin_on(12), bytes(30))
    u2if.driver.neopixel_write(pin_on(12), bytes(30))
    assert u2if.port.timeout_sets == [3]
    assert u2if.port.write_timeouts == [3, 3, 3]


def test_stalled_neopixel_serial_write_times_out_and_stops_later_writes(u2if):
    u2if.port.stalled = True
    with pytest.raises(TimeoutError):
        u2if.driver.neopixel_write(pin_on(12), bytes(4000))
    assert u2if.port.write_timeouts[-1] == 3
    u2if.port.stalled = False
    with pytest.raises(OSError, match="timed out"):
        u2if.driver.neopixel_write(pin_on(12), bytes(4000))
    assert not u2if.port.data


def test_missing_neopixel_completion_times_out_and_stops_later_writes(u2if):
    u2if.hid.drop_completion = True
    start = u2if.clock.now
    with pytest.raises(TimeoutError):
        u2if.driver.neopixel_write(pin_on(12), bytes(4000))
    assert u2if.clock.now - start == pytest.approx(2.06, abs=0.01)
    u2if.hid.drop_completion = False
    u2if.hid.queue.append(report(WS2812B_WRITE, OK))  # the late completion
    sent, data = len(u2if.hid.reports), len(u2if.port.data)
    with pytest.raises(OSError, match="timed out"):
        u2if.driver.neopixel_write(pin_on(12), bytes(4000))
    assert len(u2if.hid.reports) == sent
    assert len(u2if.port.data) == data


def test_missing_neopixel_write_reply_times_out_and_stops_later_commands(u2if):
    u2if.hid.silent_ids.add(WS2812B_WRITE)
    with pytest.raises(TimeoutError):
        u2if.driver.neopixel_write(pin_on(12), bytes(120))
    assert not u2if.port.data
    with pytest.raises(OSError, match="Restart the program"):
        u2if.driver.gpio_init_pin(3, 1, 0)


def test_late_spi_completion_does_not_pass_for_the_next_reply(u2if):
    u2if.hid.drop_completion = True
    with pytest.raises(TimeoutError):
        u2if.driver.spi_write(bytes(1000))
    u2if.hid.queue.append(report(SPI0_STREAM, OK))
    with pytest.raises(OSError, match="timed out"):
        u2if.driver.spi_write(bytes(1000))


# Interrupted exchanges (Ctrl-C) also leave a reply owed
def interrupt_read(u2if, nth):
    """Raise KeyboardInterrupt on the nth HID read from now, as Ctrl-C would."""
    real_read = u2if.hid.read
    calls = []

    def read(size, timeout_ms=None):
        calls.append(None)
        if len(calls) == nth:
            raise KeyboardInterrupt
        return real_read(size, timeout_ms)

    u2if.hid.read = read


@pytest.mark.parametrize("nth", [1, 2])  # the announcement reply, the completion
def test_interrupted_neopixel_write_stops_later_commands(u2if, nth):
    u2if.driver.neopixel_write(pin_on(12), bytes(120))  # pin set up first
    interrupt_read(u2if, nth)
    with pytest.raises(KeyboardInterrupt):
        u2if.driver.neopixel_write(pin_on(12), bytes(120))
    with pytest.raises(OSError, match="interrupted"):
        u2if.driver.neopixel_write(pin_on(12), bytes(120))


def test_interrupted_plain_command_stops_later_commands(u2if):
    interrupt_read(u2if, 1)
    with pytest.raises(KeyboardInterrupt):
        u2if.driver.gpio_init_pin(3, 1, 0)
    with pytest.raises(OSError, match="interrupted"):
        u2if.driver.gpio_init_pin(3, 1, 0)


# Plain commands (GPIO, ADC, PWM, I2C, SPI over HID) wait 2 s for their reply
PLAIN_COMMANDS = {
    "gpio-init": lambda d: d.gpio_init_pin(3, 1, 0),
    "adc-get": lambda d: d.adc_get_value(26),
    "pwm-init": lambda d: d.pwm_configure(SimpleNamespace(id=3)),
    "i2c-init": lambda d: d.i2c_configure(100_000),
    "i2c-write": lambda d: d.i2c_writeto(0x50, b"\x00"),
    "i2c-read": lambda d: d.i2c_readfrom_into(0x50, bytearray(2)),
    "i2c-write-read": lambda d: d.i2c_writeto_then_readfrom(0x50, b"\0", bytearray(2)),
    "spi-init": lambda d: d.spi_configure(1_000_000),
    "spi-write": lambda d: d.spi_write(bytes(10)),
    "spi-read": lambda d: d.spi_readinto(bytearray(10)),
}


@pytest.mark.parametrize("command", PLAIN_COMMANDS.values(), ids=PLAIN_COMMANDS)
def test_missing_plain_reply_times_out_and_stops_later_commands(u2if, command):
    u2if.driver.i2c_set_port(0)
    command(u2if.driver)
    assert set(u2if.hid.read_timeouts) == {2000}
    u2if.hid.silent_ids.update(range(256))  # the board stops replying
    sent, start = len(u2if.hid.reports), u2if.clock.now
    with pytest.raises(TimeoutError, match="report within 2.0 s"):
        command(u2if.driver)
    assert u2if.clock.now - start == pytest.approx(2.0, abs=0.01)
    assert len(u2if.hid.reports) == sent + 1
    # not taken as firmware without write-then-read; later commands raise
    assert not u2if.driver.FLAG_I2C_NO_WRITE_THEN_READ_AVAILABLE
    u2if.hid.silent_ids.clear()
    u2if.hid.queue.append(report(u2if.hid.reports[-1][0], OK))  # the late reply
    with pytest.raises(OSError, match="timed out"):
        command(u2if.driver)
    assert len(u2if.hid.reports) == sent + 1


def test_stale_report_does_not_pass_for_a_plain_reply(u2if):
    u2if.driver.i2c_set_port(0)
    u2if.hid.queue.append(report(SPI0_STREAM, NOK))  # e.g. a late completion
    u2if.driver.i2c_configure(100_000)
    assert not u2if.hid.queue


# neopixel.py: Blinka's 3 bytes per pixel to the firmware's 4
NEOPIXEL_SOURCE = SOURCE.with_name("neopixel.py")


@pytest.fixture
def to_firmware(monkeypatch):
    """neopixel.neopixel_write, returning what it passes to the driver."""
    package = ModuleType("_u2if_pkg")
    package.__path__ = []
    driver_module = ModuleType("_u2if_pkg.rp2040_u2if")
    sent = []
    driver_module.rp2040_u2if = SimpleNamespace(
        neopixel_write=lambda gpio, buf: sent.append(bytes(buf))
    )
    monkeypatch.setitem(sys.modules, "_u2if_pkg", package)
    monkeypatch.setitem(sys.modules, "_u2if_pkg.rp2040_u2if", driver_module)
    spec = importlib.util.spec_from_file_location("_u2if_pkg.neopixel", NEOPIXEL_SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def convert(buf):
        module.neopixel_write(pin_on(12), buf)
        return sent.pop()

    return convert


@pytest.mark.parametrize(
    "buf, expected",
    [
        pytest.param([1, 2, 3, 4, 5, 6], [0, 3, 2, 1, 0, 6, 5, 4], id="list"),
        pytest.param(b"\x01\x02\x03", [0, 3, 2, 1], id="bytes"),
        pytest.param(b"", [], id="empty"),
    ],
)
def test_pixels_are_padded_and_reversed_for_the_firmware(to_firmware, buf, expected):
    assert to_firmware(buf) == bytes(expected)


def test_partial_pixel_raises_value_error(to_firmware):
    with pytest.raises(ValueError, match="3 bytes per pixel"):
        to_firmware(bytes(16))  # e.g. 4 RGBW pixels
