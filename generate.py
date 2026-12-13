#!/usr/bin/env python3
"""Generate a world (or regional) OSM extract of ropeway infrastructure.

Usage:
  python3 generate.py --source overpass --out world.rtox.gz --manifest world-manifest.json
  python3 generate.py --source json --input a.json b.json --out test.rtox.gz --manifest test-manifest.json

`--source json` reads already-fetched Overpass answers (any Overpass `out:json` response with
geometry) instead of querying the network again — used to build the small, repository-committed
test extract in `test-extract/` from real, previously captured Overpass responses.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))

import format as fmt
import merge
import parse
from overpass_source import WORLD_REGIONS, fetch_region


def _dedupe_region(regions: list[parse.ParsedRegion]) -> parse.ParsedRegion:
    ways_by_id: dict[int, parse.RawWay] = {}
    nodes_by_id: dict[int, parse.RawNode] = {}
    relations_by_id: dict[int, parse.RawRelation] = {}
    for region in regions:
        for way in region.ways:
            ways_by_id.setdefault(way.id, way)
        for node_id, node in region.nodes_by_id.items():
            nodes_by_id.setdefault(node_id, node)
        for relation in region.relations:
            relations_by_id.setdefault(relation.id, relation)
    return parse.ParsedRegion(
        ways=list(ways_by_id.values()), nodes_by_id=nodes_by_id, relations=list(relations_by_id.values())
    )


def fetch_world(report: dict) -> tuple[parse.ParsedRegion, str | None]:
    regions: list[parse.ParsedRegion] = []
    total_bytes = 0
    total_elapsed = 0.0
    osm_data_date: str | None = None
    per_region = []
    for index, (name, bbox) in enumerate(WORLD_REGIONS):
        if index > 0:
            time.sleep(60)  # MIN_INTERVAL_S politeness budget (see overpass_source.py)
        payload, elapsed, size = fetch_region(bbox)
        total_bytes += size
        total_elapsed += elapsed
        osm_data_date = payload.get("osm3s", {}).get("timestamp_osm_base") or osm_data_date
        region = parse.parse_overpass_json(payload)
        regions.append(region)
        per_region.append({
            "region": name, "bbox": list(bbox), "seconds": round(elapsed, 1), "bytes": size,
            "ways": len(region.ways), "relations": len(region.relations),
        })
        print(f"[{name}] {len(region.ways)} ways, {len(region.relations)} relations, "
              f"{size} bytes, {elapsed:.1f}s", file=sys.stderr)
    report["fetch_seconds_total"] = round(total_elapsed, 1)
    report["fetch_bytes_total"] = total_bytes
    report["per_region"] = per_region
    return _dedupe_region(regions), osm_data_date


def fetch_from_json_files(paths: list[str], report: dict) -> tuple[parse.ParsedRegion, str | None]:
    regions = []
    osm_data_date = None
    for path in paths:
        with open(path) as f:
            payload = json.load(f)
        osm_data_date = payload.get("osm3s", {}).get("timestamp_osm_base") or osm_data_date
        regions.append(parse.parse_overpass_json(payload))
    report["source_files"] = paths
    return _dedupe_region(regions), osm_data_date


def _osm_date_to_unix(date_text: str | None) -> int:
    if not date_text:
        return 0
    import datetime
    try:
        return int(datetime.datetime.strptime(date_text, "%Y-%m-%dT%H:%M:%SZ")
                   .replace(tzinfo=datetime.timezone.utc).timestamp())
    except ValueError:
        return 0


def generate(
    region: parse.ParsedRegion, osm_data_date: str | None, out_path: str, manifest_path: str,
    report: dict, lines_report_path: str | None = None,
) -> None:
    lines_before = len(region.ways)
    lines = merge.build_lines(region)
    lines_after = len(lines)

    if lines_report_path:
        with open(lines_report_path, "w") as f:
            json.dump(
                [{"memberWayIDs": line.member_way_ids, "name": line.name} for line in lines], f, indent=2
            )
    station_count = sum(len(line.stations) for line in lines)
    pylon_count = sum(len(line.pylons) for line in lines)

    osm_date_unix = _osm_date_to_unix(osm_data_date)
    raw = fmt.write_gz(out_path, lines, osm_date_unix)
    compressed_size = os.path.getsize(out_path)
    sha256 = hashlib.sha256(open(out_path, "rb").read()).hexdigest()

    manifest = {
        "schemaVersion": fmt.SCHEMA_VERSION,
        "osmDataDate": osm_data_date,
        "generatedAtUnix": int(time.time()),
        "waysBeforeMerge": lines_before,
        "linesAfterMerge": lines_after,
        "stationCount": station_count,
        "pylonCount": pylon_count,
        "uncompressedSizeBytes": len(raw),
        "compressedSizeBytes": compressed_size,
        "sha256": sha256,
        "file": os.path.basename(out_path),
    }
    manifest.update(report)
    with open(manifest_path, "w") as f:
        json.dump(manifest, f, indent=2)

    print(json.dumps(manifest, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", choices=["overpass", "json"], required=True)
    parser.add_argument("--input", nargs="*", default=[])
    parser.add_argument("--out", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument(
        "--lines-report", default=None,
        help="Optional path for a JSON dump of every line's member way ids + name, for CI checks.",
    )
    args = parser.parse_args()

    report: dict = {}
    if args.source == "overpass":
        region, osm_data_date = fetch_world(report)
    else:
        if not args.input:
            parser.error("--source json requires --input <file...>")
        region, osm_data_date = fetch_from_json_files(args.input, report)

    generate(region, osm_data_date, args.out, args.manifest, report, args.lines_report)


if __name__ == "__main__":
    main()
