# SPDX-FileCopyrightText: 2026 Blinka contributors
#
# SPDX-License-Identifier: MIT

"""Tests for the website board comparison without hardware or network."""

import importlib.util
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/check_website_boards.py"
SPEC = importlib.util.spec_from_file_location("check_website_boards", SCRIPT)
CHECK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CHECK)


class TestWebsiteBoards(unittest.TestCase):
    def setUp(self):
        self.constants = SimpleNamespace(
            RASPBERRY_PI_ZERO_2_W="RASPBERRY_PI_ZERO_2_W",
            RASPBERRY_PI_5="RASPBERRY_PI_5",
            RASPBERRY_PI_AVNET_IIOT_GW="RASPBERY_PI_AVNET_IIOT_GW",
            _RASPBERRY_PI_40_PIN_IDS=(
                "RASPBERRY_PI_ZERO_2_W",
                "RASPBERRY_PI_5",
                "RASPBERY_PI_AVNET_IIOT_GW",
            ),
            _RASPBERRY_PI_5_IDS=("RASPBERRY_PI_5",),
        )

    def test_groups_expand_and_deduplicate(self):
        routes = {
            "any_raspberry_pi_40_pin": "pi",
            "any_raspberry_pi_5_board": "pi5",
            "RASPBERRY_PI_5": "pi5",
            "GENERIC_LINUX_PC": "generic",
            "OS_AGNOSTIC_BOARD": "generic",
        }
        self.assertEqual(
            CHECK.supported_board_names(routes, self.constants),
            {"RASPBERRY_PI_ZERO_2_W", "RASPBERRY_PI_5", "RASPBERRY_PI_AVNET_IIOT_GW"},
        )

    def test_unknown_selector_fails(self):
        with self.assertRaisesRegex(ValueError, "Unknown board selector"):
            CHECK.supported_board_names({"any_new_group": "module"}, self.constants)

    def test_invalid_imports_fail(self):
        for imports in ({}, [], {"BOARD": None}):
            with self.subTest(imports=imports), self.assertRaises(ValueError):
                CHECK.supported_board_names(imports, self.constants)

    def test_aliases_and_distinct_boards_sharing_module(self):
        routes = {
            "FTDI_FT232H": "ftdi",
            "RADXA_ZERO3": "radxa",
            "BANANA_PI_F3": "module",
            "BANANA_PI_AI2H": "module",
            "BANANA_PI_AI2N": "module",
            "LUCKFOX_PICO": "module",
            "FEATHER_RFM_U2IF": "radio",
            "RASPBERRY_PI_B_REV1": "rev1",
            "RASPBERRY_PI_B_REV2": "rev2",
            "NEW_BOARD_A": "same",
            "NEW_BOARD_B": "same",
        }
        expected = {
            "ft232h",
            "radxa_zero_3e",
            "radxa_zero_3w",
            "banana_pi_bpi_f3",
            "banana_pi_bpi_ai2h_ai2n",
            "luckyfox_pico",
            "adafruit_feather_rp2040_rfm",
            "adafruit_feather_rp2040_rfm69",
            "raspberry_pi_1b",
            "new_board_a",
            "new_board_b",
        }
        self.assertEqual(
            CHECK.expected_pages(CHECK.supported_board_names(routes, self.constants)),
            expected,
        )

    def test_missing_variants_and_existing_pages(self):
        routes = {
            "any_raspberry_pi_40_pin": "pi",
            "RADXA_ZERO3": "radxa",
            "MICROCHIP_MCP2222": "mcp",
        }
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            directory = root / "_blinka"
            directory.mkdir()
            for page in (
                "raspberry_pi_zero_2_w",
                "raspberry_pi_5",
                "avnet_iiot_gateway",
                "radxa_zero_3e",
                "unrelated",
            ):
                (directory / (page + ".md")).touch()
            (directory / "mcp2222.txt").touch()
            self.assertEqual(
                CHECK.missing_pages(routes, self.constants, root),
                ["mcp2222", "radxa_zero_3w"],
            )
            for page in ("mcp2222", "radxa_zero_3w"):
                (directory / (page + ".md")).touch()
            self.assertEqual(CHECK.missing_pages(routes, self.constants, root), [])

    def test_missing_or_empty_checkout_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaisesRegex(ValueError, "Missing website directory"):
                CHECK.missing_pages({}, self.constants, root)
            (root / "_blinka").mkdir()
            with self.assertRaisesRegex(ValueError, "No Blinka pages"):
                CHECK.missing_pages({}, self.constants, root)
