# SPDX-FileCopyrightText: 2026 Ahad Hossin
#
# SPDX-License-Identifier: MIT
"""Hardware-free tests for keypad.reset(), with simulated pins."""

import importlib
import sys
import threading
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
    # An hour between background scans, so that only the scans in the test run
    if name == "Keys":
        return keypad.Keys(("K0", "K1"), value_when_pressed=False, interval=3600)
    if name == "KeyMatrix":
        return keypad.KeyMatrix(("R0",), ("C0", "C1"), interval=3600)
    return keypad.ShiftRegisterKeys(
        clock="CLOCK",
        data="DATA",
        latch="LATCH",
        key_count=2,
        value_when_pressed=False,
        interval=3600,
    )


@pytest.mark.parametrize("name", ["Keys", "KeyMatrix", "ShiftRegisterKeys"])
def test_reset_reports_held_keys_again(keypad, name):
    pressed = [keypad.Event(0, True), keypad.Event(1, True)]
    with make_scanner(keypad, name) as scanner:
        for _ in range(2):
            scanner.reset()
            # The held keys can be read as soon as reset() returns
            assert [scanner.events.get(), scanner.events.get()] == pressed

            scanner._scanning_function()  # pylint: disable=protected-access
            assert not scanner.events


@pytest.mark.parametrize("name", ["Keys", "KeyMatrix", "ShiftRegisterKeys"])
def test_reset_after_deinit_raises(keypad, name):
    scanner = make_scanner(keypad, name)
    scanner.deinit()
    with pytest.raises(ValueError):
        scanner.reset()


@pytest.mark.parametrize("name", ["Keys", "KeyMatrix", "ShiftRegisterKeys"])
def test_deinit_waits_for_the_scan_in_reset(keypad, monkeypatch, name):
    scanner = make_scanner(keypad, name)
    scanning = threading.Event()
    resume = threading.Event()
    calls = []
    scan = scanner._scanning_function  # pylint: disable=protected-access

    def paused_scan():
        scanning.set()
        resume.wait(10)
        scan()
        calls.append("scan done")

    monkeypatch.setattr(scanner, "_scanning_function", paused_scan)
    monkeypatch.setattr(
        FakeDigitalInOut, "deinit", lambda self: calls.append("pin released")
    )

    resetting = threading.Thread(target=scanner.reset, daemon=True)
    resetting.start()
    assert scanning.wait(10)
    stopping = threading.Thread(target=scanner.deinit, daemon=True)
    stopping.start()
    stopping.join(0.2)
    assert not calls

    resume.set()
    resetting.join(10)
    stopping.join(10)
    assert not resetting.is_alive() and not stopping.is_alive()
    assert calls[0] == "scan done"
    assert set(calls[1:]) == {"pin released"}
