#!/usr/bin/env python3
"""Pre-publish sanity checks for the monthly world extract (see .github/workflows/monthly.yml).

Exits non-zero (and prints why) on the first failing check, so the workflow stops before
publishing a release. Every check is read-only: it never touches the extract itself, only the
manifest and the lines report `generate.py --lines-report` can optionally produce.

Usage:
  python3 check_before_publish.py <new_manifest.json> <previous_manifest.json_or_missing> <new_lines_report.json>
"""
from __future__ import annotations

import json
import sys

# OSM way ids that must always be present, by name, so a broken or incomplete fetch is caught
# before publishing. Each entry: any one of these way ids being a member of some line is enough.
CONTROL_LINES = {
    "Rosskopf": [170_481_021],
    "Pisa": [172_795_794, 1_029_362_045, 1_029_362_046, 388_293_034, 481_252_753],
    "Cablebús Línea 2": [733_415_474, 971_830_671],
    "Mexicable Línea 2": [1_157_861_769, 1_157_861_772],
}

# Lines whose two OSM ways must always end up as two separate merged lines, never merged into one
# through their shared cabin-change station (see merge.py's `_contact_blocked_by_station`).
MUST_STAY_SEPARATE_TRUNKS = [
    ("Cablebús Línea 2", 733_415_474, 971_830_671),
    ("Mexicable Línea 2", 1_157_861_769, 1_157_861_772),
]

MAX_LINE_COUNT_DROP_FRACTION = 0.10


def fail(message: str) -> None:
    print(f"FAIL: {message}", file=sys.stderr)
    sys.exit(1)


def main() -> None:
    if len(sys.argv) != 4:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    new_manifest_path, previous_manifest_path, lines_report_path = sys.argv[1:4]

    with open(new_manifest_path) as f:
        new_manifest = json.load(f)
    with open(lines_report_path) as f:
        lines = json.load(f)

    try:
        with open(previous_manifest_path) as f:
            previous_manifest = json.load(f)
    except FileNotFoundError:
        previous_manifest = {}

    new_count = new_manifest["linesAfterMerge"]
    previous_count = previous_manifest.get("linesAfterMerge")
    if previous_count:
        min_allowed = previous_count * (1 - MAX_LINE_COUNT_DROP_FRACTION)
        if new_count < min_allowed:
            fail(
                f"line count dropped from {previous_count} to {new_count} "
                f"(more than {MAX_LINE_COUNT_DROP_FRACTION:.0%}, minimum allowed {min_allowed:.0f})"
            )
        print(f"OK: line count {previous_count} -> {new_count} (within {MAX_LINE_COUNT_DROP_FRACTION:.0%})")
    else:
        print("OK: no previous manifest to compare against (first publish)")

    way_id_to_line_index: dict[int, int] = {}
    for index, line in enumerate(lines):
        for way_id in line["memberWayIDs"]:
            way_id_to_line_index[way_id] = index

    for control_name, way_ids in CONTROL_LINES.items():
        if not any(way_id in way_id_to_line_index for way_id in way_ids):
            fail(f"control line '{control_name}' (way ids {way_ids}) not found in the new extract")
        print(f"OK: control line '{control_name}' present")

    for trunk_name, way_a, way_b in MUST_STAY_SEPARATE_TRUNKS:
        index_a = way_id_to_line_index.get(way_a)
        index_b = way_id_to_line_index.get(way_b)
        if index_a is None or index_b is None:
            fail(f"'{trunk_name}' trunk way id {way_a if index_a is None else way_b} not found at all")
        if index_a == index_b:
            fail(f"'{trunk_name}' trunks (ways {way_a}, {way_b}) merged into a single line — must stay separate")
        print(f"OK: '{trunk_name}' trunks (ways {way_a}, {way_b}) are two separate lines")

    print("All pre-publish checks passed.")


if __name__ == "__main__":
    main()
