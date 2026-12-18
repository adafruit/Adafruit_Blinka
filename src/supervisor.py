# SPDX-FileCopyrightText: 2026 Melissa LeBlanc-Williams for Adafruit Industries
#
# SPDX-License-Identifier: MIT

"""A subset of CircuitPython's `supervisor` module for CPython."""

from sys import platform as _platform

__all__ = ["Runtime", "runtime"]


class Runtime:
    """Current runtime status. Use the existing `supervisor.runtime` instance."""

    __slots__ = ()

    def __new__(cls):
        raise TypeError("Runtime cannot be constructed; use supervisor.runtime")

    @property
    def usb_connected(self) -> bool:
        """Whether Blinka's USB gadget is configured by a host (read-only).

        Returns false unless Linux reports a configured USB device controller
        for Blinka's gadget. When the controller exposes a gadget suspend flag,
        it must also be awake. USB host ports are not checked.
        """
        if _platform != "linux":
            return False
        from adafruit_blinka._usb_gadget import (  # pylint: disable=import-outside-toplevel
            usb_connected,
        )

        return usb_connected()


#: The sole public instance of `Runtime`.
runtime = object.__new__(Runtime)
