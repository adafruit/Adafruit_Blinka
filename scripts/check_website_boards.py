# SPDX-FileCopyrightText: 2026 Blinka contributors
#
# SPDX-License-Identifier: MIT

"""List supported Blinka boards without a circuitpython.org Blinka page."""

import argparse
import json
from pathlib import Path

# These selectors in board_imports.json correspond to PlatformDetect groups.
GROUPS = {
    "any_raspberry_pi_pico_id": "_RASPBERRY_PI_PICO_IDS",
    "any_raspberry_pi_5_board": "_RASPBERRY_PI_5_IDS",
    "any_raspberry_pi_4_board": "_RASPBERRY_PI_4_IDS",
    "any_raspberry_pi_40_pin": "_RASPBERRY_PI_40_PIN_IDS",
    "any_raspberry_pi_cm": "_RASPBERRY_PI_CM_IDS",
}

# Website slugs that differ from the PlatformDetect constant names.
# One detection ID may represent more than one physical board/page.
ALIASES = {
    "AML_S905X_CC": ("libre_aml-s905x-cc",),
    "AXON": ("vicharak_axon",),
    "BANANA_PI_AI2H": ("banana_pi_bpi_ai2h_ai2n",),
    "BANANA_PI_AI2N": ("banana_pi_bpi_ai2h_ai2n",),
    "BEAGLEBONE_POCKETBEAGLE": ("pocketbeagle",),
    "CLOCKWORK_CPI3": ("clockworkpi",),
    "CORAL_EDGE_TPU_DEV": ("google_coral",),
    "CORAL_EDGE_TPU_DEV_MINI": ("google_coral_mini",),
    "FEATHER_CAN_U2IF": ("adafruit_feather_rp2040_can",),
    "FEATHER_EPD_U2IF": ("adafruit_feather_rp2040_thinkink",),
    "FEATHER_HUZZAH": ("feather_huzzah_esp8266",),
    "FEATHER_RFM_U2IF": (
        "adafruit_feather_rp2040_rfm",
        "adafruit_feather_rp2040_rfm69",
    ),
    "FEATHER_U2IF": ("adafruit_feather_rp2040",),
    "FTDI_FT2232H": ("ft2232h",),
    "FTDI_FT232H": ("ft232h",),
    "FTDI_FT4232H": ("ft4232h",),
    "ITSYBITSY_U2IF": ("adafruit_itsybitsy_rp2040",),
    "JETSON_NX": ("jetson_xavier_nx",),
    "JETSON_THOR": ("jetson_agx_thor",),
    "KB2040_U2IF": ("adafruit_kb2040",),
    "LICHEEPI_4A": ("lichee_pi_4a",),
    "LICHEE_RV": ("lichee_rv_dock_d1",),
    "LUBANCAT4": ("lubancat-4",),
    "LUBANCAT5": ("lubancat-5",),
    "LUBANCAT_IMX6ULL": ("lubancat_i.mx6ull",),
    "LUBANCAT_ZERO": ("lubancat_zero_n", "lubancat_zero_w"),
    "LUBANCAT1": ("lubancat1", "lubancat1n"),
    "LUBANCAT2": ("lubancat2", "lubancat2n"),
    "MACROPAD_U2IF": ("adafruit_macropad_rp2040",),
    "MICROCHIP_MCP2221": ("mcp2221",),
    "MICROCHIP_MCP2222": ("mcp2222",),
    "NANOPI_NEO": ("nanopi_neo_h3",),
    "ODROID_XU4": ("odroid_xu4", "odroid_xu4q"),
    "ODYSSEY_X86J41X5": ("odyssey_x86j4105",),
    "OLIMEX_LIME2": ("olimex_a20_lime2",),
    "ONION_OMEGA2": ("onion_omega2plus",),
    "ORANGE_PI_ZERO_2": ("orange_pi_zero2",),
    "ORANGE_PI_ZERO_PLUS_2H5": ("orange_pi_zero_plus2_h5",),
    "OSD32MP1_BRK": ("octavo_osd32mp1_brk",),
    "OSD32MP1_RED": ("octavo_osd32mp1_red",),
    "PICO_U2IF": ("raspberry_pi_pico",),
    "PINEH64": ("pine_h64",),
    "PYBOARD": ("pyboard_v11",),
    "QT2040_TRINKEY_U2IF": ("adafruit_qt2040_trinkey",),
    "QTPY_U2IF": ("adafruit_qtpy_rp2040",),
    "RADXA_CM3": ("radxa_cm3_io_board",),
    "RADXA_X4_U2IF": ("radxa_x4",),
    "RADXA_ZERO3": ("radxa_zero_3e", "radxa_zero_3w"),
    "RASPBERRY_PI_3A_PLUS": ("raspberry_pi_3aplus",),
    "RASPBERRY_PI_3B_PLUS": ("raspberry_pi_3bplus",),
    "RASPBERRY_PI_A": ("raspberry_pi_1a",),
    "RASPBERRY_PI_A_PLUS": ("raspberry_pi_1aplus",),
    "RASPBERRY_PI_AVNET_IIOT_GW": ("avnet_iiot_gateway",),
    "RASPBERRY_PI_B_PLUS": ("raspberry_pi_1bplus",),
    "RASPBERRY_PI_B_REV1": ("raspberry_pi_1b",),
    "RASPBERRY_PI_B_REV2": ("raspberry_pi_1b",),
    "RASPBERRY_PI_CM3": ("raspberry_pi_cm3", "raspberry_pi_cm3lite"),
    "RASPBERRY_PI_CM3_PLUS": ("raspberry_pi_cm3plus", "raspberry_pi_cm3pluslite"),
    "RASPBERRY_PI_CM4": ("raspberry_pi_cm4io",),
    "RASPBERRY_PI_CM5": ("raspberry_pi_cm5io",),
    "RASPBERRY_PI_CM5_LITE": ("raspberry_pi_cm5io",),
    "RASPBERRY_PI_PICO_2": ("raspberry_pi_pico2",),
    "RASPBERRY_PI_PICO_2_W": ("raspberry_pi_pico2_w",),
    "RASPBERRY_PI_ZERO_W": ("raspberry_pi_zerow",),
    "RDK_X3": ("d-robotics_rdk-x3",),
    "ROCK_3B": ("radxa_rock_3b",),
    "ROCK_PI_3A": ("radxa_rock_3a",),
    "ROCK_PI_3C": ("radxa_rock_3c",),
    "ROCK_PI_4": ("radxa_rock_pi_4c",),
    "ROCK_PI_4_C_PLUS": ("radxa_rock_pi_4c_plus",),
    "ROCK_PI_4_SE": ("radxa_rock_4se",),
    "ROCK_PI_5": ("radxa_rock_5b",),
    "ROCK_PI_5C": ("radxa_rock_5c",),
    "ROCK_PI_E": ("radxa_rock_pi_e",),
    "ROCK_PI_S": ("radxa_rock_pi_s",),
    "ROC_RK3328_CC": ("libre_roc-rk3328-cc",),
    "RP2040_ONE_U2IF": ("waveshare_rp2040_one",),
    "SIEMENS_SIMATIC_IOT2050_ADV": ("siemens_simatic_iot2050_advance",),
    "SIEMENS_SIMATIC_IOT2050_BASIC": ("siemens_simatic_iot2050",),
    "SIFIVE_UNLEASHED": ("hifive_unleashed",),
    "SOPINE": ("sopine_a64",),
    "UDOO_X86": ("udoo_x86_ii_ultra",),
    "VAAMAN": ("vicharak_vaaman",),
    "VISIONFIVE2": ("starfive_visionfive2",),
}
# The generic backends do not identify a particular product.
NON_PRODUCTS = {"GENERIC_LINUX_PC", "OS_AGNOSTIC_BOARD"}


def supported_board_names(imports, constants):
    """Expand supported routes to PlatformDetect constant names, not pin modules."""
    if not isinstance(imports, dict) or not imports:
        raise ValueError("Expected a non-empty board_imports.json object")
    if any(not isinstance(module, str) or not module for module in imports.values()):
        raise ValueError("Board routes must have non-empty module names")
    names_by_value = {
        value: name
        for name, value in vars(constants).items()
        if name.isupper() and not name.startswith("_") and isinstance(value, str)
    }
    names = set()
    for route in imports:
        if route.startswith("any_"):
            if route not in GROUPS:
                raise ValueError(f"Unknown board selector: {route}")
            for board_id in getattr(constants, GROUPS[route]):
                names.add(names_by_value[board_id])
        else:
            names.add(route)
    return names - NON_PRODUCTS


def expected_pages(board_names):
    """Return deduplicated slugs, including explicitly known variants."""
    pages = set()
    for name in board_names:
        if name in ALIASES:
            pages.update(ALIASES[name])
        elif name.startswith("BANANA_PI_"):
            pages.add("banana_pi_bpi_" + name[len("BANANA_PI_") :].lower())
        elif name.startswith("LUCKFOX_"):
            pages.add("luckyfox_" + name[len("LUCKFOX_") :].lower())
        else:
            pages.add(name.lower())
    return pages


def missing_pages(imports, constants, website):
    """Compare expected pages with the website's tracked Markdown filenames."""
    directory = website / "_blinka"
    if not directory.is_dir():
        raise ValueError(f"Missing website directory: {directory}")
    listed = {page.stem for page in directory.glob("*.md") if page.is_file()}
    if not listed:
        raise ValueError(f"No Blinka pages found in {directory}")
    return sorted(expected_pages(supported_board_names(imports, constants)) - listed)


def main():
    """Print a reviewable report without modifying the website."""
    from adafruit_platformdetect.constants import boards

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("website", type=Path, help="circuitpython-org checkout")
    parser.add_argument("--imports", type=Path, default=Path("src/board_imports.json"))
    args = parser.parse_args()
    imports = json.loads(args.imports.read_text(encoding="utf-8"))
    missing = missing_pages(imports, boards, args.website)
    print("## Blinka boards missing from circuitpython.org")
    print()
    if missing:
        print("Candidate pages (review names, metadata, and images before adding):")
        for page in missing:
            print(f"- `_blinka/{page}.md`")
    else:
        print("No missing pages found.")


if __name__ == "__main__":
    main()
