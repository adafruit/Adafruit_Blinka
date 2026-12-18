# SPDX-FileCopyrightText: 2021 Melissa LeBlanc-Williams for Adafruit Industries
#
# SPDX-License-Identifier: MIT
"""NeoPixel write for Pico u2if."""

from .rp2040_u2if import rp2040_u2if


def neopixel_write(gpio, buf):
    """NeoPixel Writing Function"""
    buf = bytes(buf)
    if len(buf) % 3:
        raise ValueError(
            "u2if NeoPixel data must be 3 bytes per pixel; RGBW isn't supported"
        )
    # The firmware takes 4 bytes per pixel: a zero, then the 3 color bytes in
    # reverse order. It sends each pixel as a 32-bit little-endian word, most
    # significant byte first, so the colors go out in buf's order.
    buffer = bytearray(len(buf) // 3 * 4)
    buffer[1::4] = buf[2::3]
    buffer[2::4] = buf[1::3]
    buffer[3::4] = buf[0::3]

    rp2040_u2if.neopixel_write(gpio, buffer)
