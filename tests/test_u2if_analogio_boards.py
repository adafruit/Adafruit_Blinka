# SPDX-FileCopyrightText: 2026 Joe Freeman
#
# SPDX-License-Identifier: MIT
"""Check which u2if boards analogio routes to an AnalogIn class, without HID access."""

import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

import pytest

SOURCE = Path(__file__).resolve().parents[1] / "src/analogio.py"
BACKEND = "adafruit_blinka.microcontroller.rp2040_u2if.analogio"
BACKEND_SOURCE = (
    Path(__file__).resolve().parents[1]
    / "src/adafruit_blinka/microcontroller/rp2040_u2if/analogio.py"
)
BACKEND_CLASSES = (
    "AnalogIn_Pico",
    "AnalogIn_Feather",
    "AnalogIn_Feather_CAN",
    "AnalogIn_Feather_EPD",
    "AnalogIn_Feather_RFM",
    "AnalogIn_KB2040",
    "AnalogIn_QTPY",
    "AnalogIn_ItsyBitsy",
    "AnalogIn_Radxa_X4",
)


class _OnlyBoard:
    """Detector stand-in: every attribute is False except the named board."""

    def __init__(self, name=None):
        self._name = name

    def __getattr__(self, attr):
        return attr == self._name


def _load_analogio(monkeypatch, board_name):
    backend = ModuleType(BACKEND)
    for cls in BACKEND_CLASSES:
        setattr(backend, cls, type(cls, (), {}))
    agnostic = ModuleType("adafruit_blinka.agnostic")
    agnostic.detector = SimpleNamespace(board=_OnlyBoard(board_name), chip=_OnlyBoard())
    monkeypatch.setitem(sys.modules, BACKEND, backend)
    monkeypatch.setitem(sys.modules, "adafruit_blinka.agnostic", agnostic)
    # analogio.py skips board selection when Sphinx is loaded (docs builds)
    monkeypatch.delitem(sys.modules, "sphinx", raising=False)

    spec = importlib.util.spec_from_file_location("_test_u2if_analogio", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
def test_u2if_board_gets_analogin(monkeypatch, board_name, expected):
    """Every u2if board with A0-A2 broken out gets an AnalogIn class."""
    module = _load_analogio(monkeypatch, board_name)
    assert module.AnalogIn.__name__ == expected


@pytest.mark.parametrize("board_name", ["macropad_u2if", "qt2040_trinkey_u2if"])
def test_u2if_board_without_analog_pins_is_unsupported(monkeypatch, board_name):
    """Boards with no analog pins in their board file still raise."""
    with pytest.raises(NotImplementedError):
        _load_analogio(monkeypatch, board_name)


class _RecordingAdc:
    """Stand-in for the u2if HID connection: records ADC pin setup."""

    def __init__(self):
        self.initialized = []

    def adc_init_pin(self, pin_id):
        self.initialized.append(pin_id)


def _load_backend(monkeypatch):
    """Load the real backend module with the HID connection replaced."""
    adc = _RecordingAdc()
    package_name = "_test_u2if_analogio_backend"
    bridge_name = f"{package_name}.rp2040_u2if"
    package = ModuleType(package_name)
    package.__path__ = []
    bridge = ModuleType(bridge_name)
    bridge.rp2040_u2if = adc
    monkeypatch.setitem(sys.modules, package_name, package)
    monkeypatch.setitem(sys.modules, bridge_name, bridge)
    spec = importlib.util.spec_from_file_location(
        f"{package_name}.analogio", BACKEND_SOURCE
    )
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module, adc


def test_backend_defines_every_routed_class(monkeypatch):
    """analogio.py imports each of these names from the real backend."""
    module, _ = _load_backend(monkeypatch)
    missing = [name for name in BACKEND_CLASSES if not hasattr(module, name)]
    assert not missing


# AnalogIn_Radxa_X4 also accepts GP29, which the firmware rejects; left out here.
@pytest.mark.parametrize(
    "class_name",
    [name for name in BACKEND_CLASSES if name != "AnalogIn_Radxa_X4"],
)
def test_analogin_accepts_only_gp26_to_gp28(monkeypatch, class_name):
    """The u2if firmware reads ADC on GP26-GP28 only."""
    module, adc = _load_backend(monkeypatch)
    analog_in = getattr(module, class_name)
    accepted = []
    for pin_id in range(25, 30):
        try:
            analog_in(SimpleNamespace(id=pin_id))
        except ValueError:
            continue
        accepted.append(pin_id)
    assert accepted == [26, 27, 28]
    assert adc.initialized == [26, 27, 28]
