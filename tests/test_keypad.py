# SPDX-FileCopyrightText: 2026 Ahad Hossin
#
# SPDX-License-Identifier: MIT
"""Hardware-free tests for keypad.reset(), with simulated pins."""

import importlib
import sys
import types

import pytest


class FakeDigitalInOut:
    """A pin that reads low, as a pressed key does with a pull-up."""

    def __init__(self, pin):
        self.pin = pin
        self.pull = None
        self.value = False

    def switch_to_input(self, pull=None):
        self.pull = pull
        self.value = False

    def switch_to_output(self, value=False, drive_mode=None):
        # pylint: disable=unused-argument
        self.value = value

    def deinit(self):
        pass


@pytest.fixture(name="keypad")
def fixture_keypad(monkeypatch):
    digitalio = types.ModuleType("digitalio")
    digitalio.DigitalInOut = FakeDigitalInOut
    digitalio.Pull = types.SimpleNamespace(UP="up", DOWN="down")
    digitalio.DriveMode = types.SimpleNamespace(PUSH_PULL="push_pull")
    monkeypatch.setitem(sys.modules, "digitalio", digitalio)
    monkeypatch.delitem(sys.modules, "keypad", raising=False)
    yield importlib.import_module("keypad")
    sys.modules.pop("keypad", None)


def make_scanner(keypad, name):
    if name == "Keys":
        return keypad.Keys(("K0", "K1"), value_when_pressed=False, interval=0.001)
    if name == "KeyMatrix":
        return keypad.KeyMatrix(("R0",), ("C0", "C1"), interval=0.001)
    return keypad.ShiftRegisterKeys(
        clock="CLOCK",
        data="DATA",
        latch="LATCH",
        key_count=2,
        value_when_pressed=False,
        interval=0.001,
    )


@pytest.mark.parametrize("name", ["Keys", "KeyMatrix", "ShiftRegisterKeys"])
def test_reset_reports_held_keys_again(keypad, name):
    scanner = make_scanner(keypad, name)
    # Stop the scanning thread, so that each scan below is a single known one
    scanner.deinit()
    scan = scanner._scanning_function  # pylint: disable=protected-access

    scan()
    scanner.events.clear()
    scan()
    assert not scanner.events

    scanner.reset()
    scan()
    pressed = [scanner.events.get(), scanner.events.get()]
    assert pressed == [keypad.Event(0, True), keypad.Event(1, True)]
    scan()
    assert not scanner.events
