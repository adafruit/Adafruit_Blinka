# SPDX-FileCopyrightText: 2026 Melissa LeBlanc-Williams for Adafruit Industries
#
# SPDX-License-Identifier: MIT

"""Exercise the public runtime API without hardware or real sysfs reads."""

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

# Pytest supplies the named fixture; non-Linux is simulated on the module.
# pylint: disable=redefined-outer-name,protected-access

SOURCE = Path(__file__).parents[1] / "src/supervisor.py"
BINDING = "/sys/kernel/config/usb_gadget/adafruit-blinka/UDC"
STATE = "/sys/class/udc/test-udc/state"
FUNCTION = "/sys/class/udc/test-udc/function"
SUSPENDED = "/sys/class/udc/test-udc/gadget/suspended"


@pytest.fixture
def gadget(monkeypatch):
    """Prevent USB HID initialization and record all sysfs reads in memory."""
    files, reads = {FUNCTION: "adafruit-blinka\n"}, []

    def read_text(path, *, encoding):
        assert encoding == "utf-8"
        name = path.as_posix()
        reads.append(name)
        value = files.get(name, FileNotFoundError(name))
        if isinstance(value, Exception):
            raise value
        return value() if callable(value) else value

    monkeypatch.setattr(Path, "read_text", read_text)
    monkeypatch.setitem(sys.modules, "usb_hid", None)
    spec = importlib.util.spec_from_file_location("_test_supervisor", SOURCE)
    module = importlib.util.module_from_spec(spec)
    with monkeypatch.context() as patch:
        patch.setattr(sys, "platform", "linux")
        spec.loader.exec_module(module)
    assert not reads, "importing supervisor must not inspect sysfs"
    return SimpleNamespace(module=module, files=files, reads=reads)


def test_runtime_is_read_only_singleton(gadget):
    runtime = gadget.module.runtime
    assert isinstance(runtime, gadget.module.Runtime)
    with pytest.raises(TypeError):
        gadget.module.Runtime()
    with pytest.raises(AttributeError):
        runtime.usb_connected = True
    assert gadget.module.runtime is runtime
    assert not gadget.reads


def test_usb_connected_tracks_host_and_binding_changes(gadget):
    runtime = gadget.module.runtime
    # Another gadget's configured state must not be mistaken for ours.
    gadget.files["/sys/class/udc/other-udc/state"] = "configured\n"
    assert runtime.usb_connected is False  # Gadget absent.
    gadget.files[BINDING] = "test-udc\n"
    assert runtime.usb_connected is False  # Controller not available.
    gadget.files[STATE] = "configured\n"
    assert runtime.usb_connected is True
    gadget.files[STATE] = "suspended\n"
    assert runtime.usb_connected is False
    gadget.files[STATE] = "configured\n"
    assert runtime.usb_connected is True
    gadget.files[BINDING] = "\n"
    assert runtime.usb_connected is False  # Old controller still appears configured.


@pytest.mark.parametrize("state", ["not attached", "default", "addressed", "unknown"])
def test_nonconfigured_controller_is_not_connected(gadget, state):
    gadget.files.update({BINDING: "test-udc\n", STATE: f"{state}\n"})
    assert gadget.module.runtime.usb_connected is False


@pytest.mark.parametrize(
    "suspended, connected",
    [("0\n", True), ("1\n", False), ("invalid\n", False), (PermissionError(), False)],
)
def test_configured_controller_checks_separate_suspend_status(
    gadget, suspended, connected
):
    gadget.files.update(
        {BINDING: "test-udc\n", STATE: "configured\n", SUSPENDED: suspended}
    )
    assert gadget.module.runtime.usb_connected is connected


@pytest.mark.parametrize(
    "controller", [".", "..", "../other-udc", "/other-udc", "a\0b"]
)
def test_invalid_binding_never_reads_a_controller(gadget, controller):
    gadget.files[BINDING] = controller
    assert gadget.module.runtime.usb_connected is False
    assert gadget.reads == [BINDING]


@pytest.mark.parametrize("path", [BINDING, STATE, FUNCTION])
@pytest.mark.parametrize("error", [PermissionError(), OSError(), UnicodeError()])
def test_unreadable_sysfs_is_not_connected(gadget, path, error):
    gadget.files.update({BINDING: "test-udc\n", STATE: "configured\n"})
    gadget.files[path] = error
    assert gadget.module.runtime.usb_connected is False


def test_rebinding_during_state_read_is_not_connected(gadget):
    def read_previous_controller():
        gadget.files[BINDING] = "other-udc\n"
        return "configured\n"

    gadget.files.update({BINDING: "test-udc\n", STATE: read_previous_controller})
    assert gadget.module.runtime.usb_connected is False


def test_stale_binding_to_configured_controller_is_not_connected(gadget):
    gadget.files.update(
        {BINDING: "test-udc\n", STATE: "configured\n", FUNCTION: "other-gadget\n"}
    )
    assert gadget.module.runtime.usb_connected is False


def test_non_linux_does_not_read_gadget_status(gadget, monkeypatch):
    monkeypatch.setattr(gadget.module, "_platform", "darwin")
    gadget.files.update({BINDING: "test-udc\n", STATE: "configured\n"})
    assert gadget.module.runtime.usb_connected is False
    assert not gadget.reads
