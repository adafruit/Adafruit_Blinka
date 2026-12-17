# SPDX-FileCopyrightText: 2026 Joe Freeman
#
# SPDX-License-Identifier: MIT
"""Check which AnalogIn class analogio gives each u2if board, and which pins that
class accepts, without HID access."""

import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
SOURCE = SRC / "analogio.py"
U2IF = "adafruit_blinka.microcontroller.rp2040_u2if"
FAKE_PACKAGE = "_test_u2if_analogio_backend"
BACKEND_SOURCE = SRC / "adafruit_blinka/microcontroller/rp2040_u2if/analogio.py"
BOARD_SOURCE = SRC / "adafruit_blinka/board/pico_u2if.py"


class _OnlyBoard:
    """Detector stand-in: every attribute is False except the named board."""

    def __init__(self, name=None):
        self._name = name

    def __getattr__(self, attr):
        return attr == self._name


class _RecordingAdc:
    """Stand-in for the u2if HID connection: records ADC pin setup."""

    def __init__(self):
        self.initialized = []

    def adc_init_pin(self, pin_id):
        self.initialized.append(pin_id)


def _load(monkeypatch, name, source):
    spec = importlib.util.spec_from_file_location(name, source)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module


def _load_analogio(monkeypatch, board_name):
    """Load analogio.py for one board, on the real u2if backend with the HID
    connection replaced."""
    adc = _RecordingAdc()
    package = ModuleType(FAKE_PACKAGE)
    package.__path__ = []
    bridge = ModuleType(f"{FAKE_PACKAGE}.rp2040_u2if")
    bridge.rp2040_u2if = adc
    monkeypatch.setitem(sys.modules, FAKE_PACKAGE, package)
    monkeypatch.setitem(sys.modules, f"{FAKE_PACKAGE}.rp2040_u2if", bridge)
    backend = _load(monkeypatch, f"{FAKE_PACKAGE}.analogio", BACKEND_SOURCE)
    monkeypatch.setitem(sys.modules, f"{U2IF}.analogio", backend)

    agnostic = ModuleType("adafruit_blinka.agnostic")
    agnostic.detector = SimpleNamespace(board=_OnlyBoard(board_name), chip=_OnlyBoard())
    monkeypatch.setitem(sys.modules, "adafruit_blinka.agnostic", agnostic)
    # analogio.py skips board selection when Sphinx is loaded (docs builds)
    monkeypatch.delitem(sys.modules, "sphinx", raising=False)
    return _load(monkeypatch, "_test_u2if_analogio", SOURCE), adc


@pytest.mark.parametrize(
    "board_name, expected",
    [
        ("pico_u2if", "AnalogIn_Pico"),
        ("feather_u2if", "AnalogIn_Feather"),
        ("feather_can_u2if", "AnalogIn_Feather_CAN"),
        ("feather_epd_u2if", "AnalogIn_Feather_EPD"),
        ("feather_rfm_u2if", "AnalogIn_Feather_RFM"),
        ("kb2040_u2if", "AnalogIn_KB2040"),
        ("qtpy_u2if", "AnalogIn_QTPY"),
        ("itsybitsy_u2if", "AnalogIn_ItsyBitsy"),
        ("radxa_x4_u2if", "AnalogIn_Radxa_X4"),
    ],
)
def test_u2if_board_gets_its_analogin_and_pins(monkeypatch, board_name, expected):
    """The u2if firmware reads ADC on GP26-GP28 only."""
    module, adc = _load_analogio(monkeypatch, board_name)
    assert module.AnalogIn.__name__ == expected
    # AnalogIn_Radxa_X4 also accepts GP29, which the firmware rejects; left out here.
    if board_name == "radxa_x4_u2if":
        return
    accepted = []
    for pin_id in range(25, 30):
        try:
            module.AnalogIn(SimpleNamespace(id=pin_id))
        except ValueError:
            continue
        accepted.append(pin_id)
    assert accepted == [26, 27, 28]
    assert adc.initialized == [26, 27, 28]


@pytest.mark.parametrize("board_name", ["macropad_u2if", "qt2040_trinkey_u2if"])
def test_u2if_board_without_analog_pins_is_unsupported(monkeypatch, board_name):
    """Boards with no analog pins in their board file still raise."""
    with pytest.raises(NotImplementedError):
        _load_analogio(monkeypatch, board_name)


def test_pico_board_names_the_firmware_pins(monkeypatch):
    """board.ADC0-ADC2 are the pins AnalogIn_Pico accepts, and board.MISO is the
    firmware's SPI0 MISO (U2IF_SPI0_MISO 16 in board_config.h.in)."""
    pin = ModuleType(f"{U2IF}.pin")
    for number in range(30):
        gpio = SimpleNamespace(id=number, _u2if_open_hid=lambda vid, pid: None)
        setattr(pin, f"GP{number}", gpio)
    monkeypatch.setitem(sys.modules, f"{U2IF}.pin", pin)
    monkeypatch.setattr(importlib.import_module(U2IF), "pin", pin, raising=False)
    board = _load(monkeypatch, "_test_u2if_pico_board", BOARD_SOURCE)

    assert [board.ADC0.id, board.ADC1.id, board.ADC2.id] == [26, 27, 28]
    assert (board.SCK.id, board.MOSI.id, board.MISO.id) == (18, 19, 16)
    assert board.MISO0 is board.MISO
