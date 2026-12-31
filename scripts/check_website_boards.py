# SPDX-FileCopyrightText: 2026 Blinka contributors
#
# SPDX-License-Identifier: MIT

"""Generate Blinka website board data and report unmapped detection IDs."""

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


def website_board_matches(website):
    """Index website page IDs and usage labels by PlatformDetect ID."""
    directory = website / "_blinka"
    if not directory.is_dir():
        raise ValueError(f"Missing website directory: {directory}")
    pages = sorted(page for page in directory.glob("*.md") if page.is_file())
    if not pages:
        raise ValueError(f"No Blinka board pages found in {directory}")
    matches = {}
    for page in pages:
        lines = page.read_text(encoding="utf-8").splitlines()
        try:
            if not lines or lines[0] != "---":
                raise ValueError("Missing opening front matter delimiter")
            end = lines.index("---", 1)
            metadata = yaml.safe_load("\n".join(lines[1:end]))
            board_id = metadata.get("board_id") if isinstance(metadata, dict) else None
            if not isinstance(board_id, str) or not board_id:
                raise ValueError("Missing or invalid board_id")
            platformdetect_ids = metadata.get("platformdetect_ids", [board_id])
            board_usage = metadata.get("board_usage", [])
            for key, values in (
                ("platformdetect_ids", platformdetect_ids),
                ("board_usage", board_usage),
            ):
                if not isinstance(values, list) or any(
                    not isinstance(value, str) or not value.strip() for value in values
                ):
                    raise ValueError(f"{key} must be a list of non-empty strings")
        except (ValueError, yaml.YAMLError) as exc:
            raise ValueError(f"Invalid front matter in {page}: {exc}") from exc
        page_info = {"board_id": board_id, "board_usage": board_usage}
        for platformdetect_id in {value.lower() for value in platformdetect_ids}:
            matches.setdefault(platformdetect_id, []).append(page_info)
    return matches


def build_board_data(imports, constants, website):
    """List supported detection IDs with every matching website page."""
    matches = website_board_matches(website)
    return [
        {"id": board_id, "pages": matches.get(board_id, [])}
        for board_id in sorted(supported_board_ids(imports, constants))
    ]


def main():
    """Print the missing board report and optionally write the board data."""
    from adafruit_platformdetect.constants import boards

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("website", type=Path, help="circuitpython-org checkout")
    parser.add_argument("--imports", type=Path, default=Path("src/board_imports.json"))
    parser.add_argument("--output", type=Path, help="path for the generated JSON file")
    args = parser.parse_args()
    imports = json.loads(args.imports.read_text(encoding="utf-8"))
    board_data = build_board_data(imports, boards, args.website)
    if args.output:
        args.output.write_text(
            json.dumps(board_data, indent=2) + "\n", encoding="utf-8"
        )

    unmatched = [board["id"] for board in board_data if not board["pages"]]
    print("## Blinka board IDs without matching circuitpython.org metadata")
    print()
    if unmatched:
        for board_id in unmatched:
            print(f"- `{board_id}`")
    else:
        print("No unmatched board IDs found.")


if __name__ == "__main__":
    main()
