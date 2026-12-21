# SPDX-FileCopyrightText: 2026 Melissa LeBlanc-Williams for Adafruit Industries
#
# SPDX-License-Identifier: MIT

"""A subset of CircuitPython's `supervisor` module for CPython."""

from sys import modules as _modules
from sys import platform as _platform

__all__ = ["Runtime", "runtime"]


def _primary_display_hooks():
    # Creating a display already loads Displayio. Don't import that optional
    # package or start its refresh thread just to read or clear the selection.
    displayio = _modules.get("displayio")
    get_primary_display = getattr(displayio, "_get_primary_display", None)
    set_primary_display = getattr(displayio, "_set_primary_display", None)
    if callable(get_primary_display) and callable(set_primary_display):
        return get_primary_display, set_primary_display
    return None, None


class Runtime:
    """Runtime status and settings. Use the existing `supervisor.runtime` instance."""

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

    @property
    def display(self):
        """The primary Displayio display or ``None`` if none is selected.

        Set this to an active display from a compatible Adafruit Blinka Displayio
        package. Set it to ``None`` to clear the selection without releasing the
        display. The selection belongs to this Python process.
        """
        get_primary_display, _ = _primary_display_hooks()
        return None if get_primary_display is None else get_primary_display()

    @display.setter
    def display(self, value):  # pylint: disable=no-self-use
        _, set_primary_display = _primary_display_hooks()
        if set_primary_display is not None:
            set_primary_display(value)
        elif value is not None:
            raise TypeError(
                "display requires an active display from a compatible version of "
                "Adafruit-Blinka-Displayio"
            )


#: The sole public instance of `Runtime`.
runtime = object.__new__(Runtime)
