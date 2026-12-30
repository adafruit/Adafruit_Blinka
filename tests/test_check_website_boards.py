# SPDX-FileCopyrightText: 2026 Blinka contributors
#
# SPDX-License-Identifier: MIT

"""Tests for the website board comparison without hardware or network."""

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from adafruit_platformdetect.constants import boards

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/check_website_boards.py"
SPEC = importlib.util.spec_from_file_location("check_website_boards", SCRIPT)
CHECK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CHECK)


def board_ids(selector):
    """A fake implementation of the public PlatformDetect interface."""
    families = {
        "any_raspberry_pi_40_pin": ("PI_5", "PI_ZERO"),
        "any_raspberry_pi_5_board": ("PI_5", "CM5"),
    }
    if selector not in families:
        raise ValueError(f"Unknown board selector: {selector}")
    return families[selector]


class TestWebsiteBoards(unittest.TestCase):
    def setUp(self):
        self.constants = SimpleNamespace(
            PI_5="PI_5",
            PI_ZERO="PI_ZERO",
            CM5="CM5",
            BOARD_A="BOARD-A",
            BOARD_ALIAS="BOARD-A",
            BOARD_B="BOARD_B",
            UNSUPPORTED="UNSUPPORTED",
            GENERIC_LINUX_PC="GENERIC_LINUX_PC",
            OS_AGNOSTIC_BOARD="OS_AGNOSTIC_BOARD",
            get_raspberry_pi_board_ids=board_ids,
        )

    def test_groups_expand_and_deduplicate_actual_ids(self):
        routes = {
            "any_raspberry_pi_40_pin": "pi",
            "any_raspberry_pi_5_board": "pi5",
            "PI_5": "pi5",
            "BOARD_A": "shared",
            "BOARD_ALIAS": "shared",
            "BOARD_B": "shared",
            "GENERIC_LINUX_PC": "generic",
            "OS_AGNOSTIC_BOARD": "generic",
        }
        self.assertEqual(
            CHECK.supported_board_ids(routes, self.constants),
            {"pi_5", "pi_zero", "cm5", "board-a", "board_b"},
        )

    def test_actual_board_routes_with_platformdetect(self):
        imports = json.loads(
            (SCRIPT.parents[1] / "src" / "board_imports.json").read_text(
                encoding="utf-8"
            )
        )
        ids = CHECK.supported_board_ids(imports, boards)
        self.assertIn(boards.RASPBERRY_PI_ZERO_2_W.lower(), ids)
        self.assertIn(boards.RASPBERRY_PI_CM5.lower(), ids)
        self.assertIn(boards.BEAGLEBONE_BLACK.lower(), ids)
        self.assertNotIn(boards.GENERIC_LINUX_PC.lower(), ids)

    def test_unknown_selector_or_board_fails(self):
        for name in ("any_new_group", "UNKNOWN", "_PRIVATE"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                CHECK.supported_board_ids({name: "module"}, self.constants)

    def test_private_route_rejected_before_lookup(self):
        class Constants:
            def __getattr__(self, name):
                raise AssertionError(f"Unexpected lookup: {name}")

        with self.assertRaisesRegex(ValueError, "Unknown board constant"):
            CHECK.supported_board_ids({"_PRIVATE": "module"}, Constants())

    def test_invalid_imports_fail(self):
        for imports in ({}, [], {"BOARD_A": None}):
            with self.subTest(imports=imports), self.assertRaises(ValueError):
                CHECK.supported_board_ids(imports, self.constants)

    def test_metadata_not_filename(self):
        routes = {
            "any_raspberry_pi_40_pin": "pi",
            "BOARD_A": "module",
            "BOARD_B": "module",
        }
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            directory = root / "_blinka"
            directory.mkdir()
            for filename, board_id in (
                ("not-the-board-id", "pi_5"),
                ("different-name", "board-a"),
                ("board_b", "not_board_b"),
                ("unrelated", "unsupported"),
            ):
                (directory / (filename + ".md")).write_text(
                    f'---\nboard_id: "{board_id}"\n---\nboard_id: ignored\n',
                    encoding="utf-8",
                )
            (directory / "pi_zero.txt").touch()
            self.assertEqual(
                CHECK.unmatched_board_ids(routes, self.constants, root),
                ["board_b", "pi_zero"],
            )
            (directory / "pi-zero.md").write_text(
                "---\nboard_id: pi_zero\n---\n", encoding="utf-8"
            )
            self.assertEqual(
                CHECK.unmatched_board_ids(routes, self.constants, root), ["board_b"]
            )

    def test_missing_empty_or_invalid_checkout_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaisesRegex(ValueError, "Missing website directory"):
                CHECK.website_board_ids(root)
            directory = root / "_blinka"
            directory.mkdir()
            with self.assertRaisesRegex(ValueError, "No Blinka board IDs"):
                CHECK.website_board_ids(root)
            page = directory / "board.md"
            for contents in ("", "---\ntitle: No ID\n---\n", "---\nboard_id: [bad"):
                with self.subTest(contents=contents), self.assertRaisesRegex(
                    ValueError, "Invalid front matter"
                ):
                    page.write_text(contents, encoding="utf-8")
                    CHECK.website_board_ids(root)
