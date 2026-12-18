# SPDX-FileCopyrightText: 2026 Melissa LeBlanc-Williams for Adafruit Industries
#
# SPDX-License-Identifier: MIT

"""Linux USB gadget paths and read-only connection status."""

from pathlib import Path

_GADGET_NAME = "adafruit-blinka"
GADGET_ROOT = f"/sys/kernel/config/usb_gadget/{_GADGET_NAME}"
UDC_ROOT = "/sys/class/udc"


def usb_connected() -> bool:
    """Return whether the host has configured Blinka's USB gadget."""
    try:
        binding = Path(f"{GADGET_ROOT}/UDC")
        controller = binding.read_text(encoding="utf-8").strip()
        if controller in ("", ".", "..") or "/" in controller or "\0" in controller:
            return False
        udc = Path(f"{UDC_ROOT}/{controller}")
        if (udc / "state").read_text(encoding="utf-8").strip() != "configured":
            return False
        try:
            # Some UDCs keep reporting "configured" during bus suspend.
            suspended = (udc / "gadget/suspended").read_text(encoding="utf-8")
        except FileNotFoundError:
            # Older kernels may only expose the controller state.
            suspended = "0"
        if suspended.strip() != "0":
            return False
        # A ConfigFS binding name can be stale after an external driver unbind.
        function = (udc / "function").read_text(encoding="utf-8").strip()
        return function == _GADGET_NAME and (
            binding.read_text(encoding="utf-8").strip() == controller
        )
    except (OSError, UnicodeError):
        return False
