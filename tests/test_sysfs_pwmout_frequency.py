# SPDX-FileCopyrightText: 2026 Rustam751
#
# SPDX-License-Identifier: MIT
"""sysfs PWMOut frequency changes, on a simulated sysfs."""

import errno
import importlib.util
import os
from pathlib import Path
import sys
import types
from unittest import mock

import pytest

MODULE = (
    Path(__file__).resolve().parents[1]
    / "src/adafruit_blinka/microcontroller/generic_linux/sysfs_pwmout.py"
)


@pytest.fixture(name="sysfs_pwmout")
def fixture_sysfs_pwmout(tmp_path):
    """Load sysfs_pwmout against a fake pwmchip0/pwm1 under tmp_path."""
    channel = tmp_path / "pwmchip0" / "pwm1"
    channel.mkdir(parents=True)
    for name in ("period", "duty_cycle", "enable", "polarity"):
        (channel / name).write_text("0\n")
    for name in ("export", "unexport"):
        (tmp_path / "pwmchip0" / name).write_text("")

    pin = types.ModuleType("microcontroller.pin")
    pin.pwmOuts = [((0, 1), "P1")]
    modules = {
        "microcontroller": types.ModuleType("microcontroller"),
        "microcontroller.pin": pin,
    }
    with mock.patch.dict(sys.modules, modules), mock.patch.object(
        os, "register_at_fork", create=True
    ):
        spec = importlib.util.spec_from_file_location("sysfs_pwmout_freq", MODULE)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    module.PWMOut._sysfs_path = str(tmp_path)  # pylint: disable=protected-access

    real_open = open

    def read(name):
        return int((channel / name).read_text())

    class Attribute:
        """A sysfs attribute: the kernel rejects a duty cycle over the period."""

        def __init__(self, path):
            self.path = Path(path)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def write(self, value):
            """Store the value, or fail like the PWM core does."""
            if self.path.parent == channel and self.path.name == "period":
                if int(value) < read("duty_cycle"):
                    raise OSError(errno.EINVAL, "Invalid argument")
            if self.path.parent == channel and self.path.name == "duty_cycle":
                if int(value) > read("period"):
                    raise OSError(errno.EINVAL, "Invalid argument")
            self.path.write_text(value)

    def sysfs_open(path, mode="r", **kwargs):
        if "w" in mode:
            return Attribute(path)
        return real_open(path, mode, **kwargs)

    module.open = sysfs_open
    yield module, read
    module._ACTIVE_PWMOUTS.clear()  # pylint: disable=protected-access


@pytest.mark.parametrize("frequency", [250, 2000])
def test_frequency_change_keeps_duty_cycle(sysfs_pwmout, frequency):
    """Like CircuitPython, a new frequency keeps the 16-bit duty cycle."""
    module, read = sysfs_pwmout
    pwm = module.PWMOut("P1", frequency=500, duty_cycle=32768)
    assert read("duty_cycle") == 1000015

    pwm.frequency = frequency

    assert read("period") == 10**9 // frequency
    assert read("duty_cycle") == 1000015 * 500 // frequency
    assert abs(pwm.duty_cycle - 32768) <= 1


def test_frequency_change_at_full_duty_cycle(sysfs_pwmout):
    """A shorter period than the current duty cycle is not rejected."""
    module, read = sysfs_pwmout
    pwm = module.PWMOut("P1", frequency=500, duty_cycle=65535)

    pwm.frequency = 5000

    assert read("period") == 200000
    assert read("duty_cycle") == 200000
