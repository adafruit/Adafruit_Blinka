# SPDX-FileCopyrightText: 2026 Blinka contributors
#
# SPDX-License-Identifier: MIT

"""Report Blinka board IDs without matching circuitpython.org metadata."""

import argparse
import json
from pathlib import Path

import yaml


def supported_board_ids(imports, constants):
    """Return the board IDs represented by the Blinka import routes."""
    if not isinstance(imports, dict) or not imports:
        raise ValueError("Expected a non-empty board_imports.json object")
    if any(not isinstance(module, str) or not module for module in imports.values()):
        raise ValueError("Board routes must have non-empty module names")

    ids = set()
    for route in imports:
        if route.startswith("any_"):
            ids.update(constants.get_raspberry_pi_board_ids(route))
        else:
            if route.startswith("_") or not route.isupper():
                raise ValueError(f"Unknown board constant: {route}")
            board_id = getattr(constants, route, None)
            if not isinstance(board_id, str):
                raise ValueError(f"Unknown board constant: {route}")
            ids.add(board_id)

    # These generic backends do not identify particular products.
    ids.discard(constants.GENERIC_LINUX_PC)
    ids.discard(constants.OS_AGNOSTIC_BOARD)
    return {board_id.lower() for board_id in ids}


def website_board_ids(website):
    """Read the board_id field from each Blinka page's YAML front matter."""
    directory = website / "_blinka"
    if not directory.is_dir():
        raise ValueError(f"Missing website directory: {directory}")
    ids = set()
    for page in sorted(directory.glob("*.md")):
        if not page.is_file():
            continue
        lines = page.read_text(encoding="utf-8").splitlines()
        try:
            if not lines or lines[0] != "---":
                raise ValueError("Missing opening front matter delimiter")
            end = lines.index("---", 1)
            metadata = yaml.safe_load("\n".join(lines[1:end]))
            board_id = metadata.get("board_id") if isinstance(metadata, dict) else None
            if not isinstance(board_id, str) or not board_id:
                raise ValueError("Missing or invalid board_id")
        except (ValueError, yaml.YAMLError) as exc:
            raise ValueError(f"Invalid front matter in {page}: {exc}") from exc
        ids.add(board_id.lower())
    if not ids:
        raise ValueError(f"No Blinka board IDs found in {directory}")
    return ids


def unmatched_board_ids(imports, constants, website):
    """Return unmatched detection IDs, not presumed website filenames."""
    return sorted(supported_board_ids(imports, constants) - website_board_ids(website))


def main():
    """Print a reviewable report without modifying the website."""
    from adafruit_platformdetect.constants import boards

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("website", type=Path, help="circuitpython-org checkout")
    parser.add_argument("--imports", type=Path, default=Path("src/board_imports.json"))
    args = parser.parse_args()
    imports = json.loads(args.imports.read_text(encoding="utf-8"))
    unmatched = unmatched_board_ids(imports, boards, args.website)
    print("## Blinka board IDs without matching circuitpython.org metadata")
    print()
    if unmatched:
        print("Review these IDs: existing pages may use different board_id values.")
        for board_id in unmatched:
            print(f"- `{board_id}`")
    else:
        print("No unmatched board IDs found.")


if __name__ == "__main__":
    main()
