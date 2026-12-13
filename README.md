# ropeway-osm-extract

A generator for a compact, offline, binary extract of ropeway infrastructure (aerialways and
funiculars) from OpenStreetMap — meant for apps or tools that need to look up a cable car line, its
stations and pylons without querying Overpass at runtime.

## What it produces

A `.rtox.gz` file: a compact, versioned, little-endian binary format (see the docstring in
`format.py` for the exact byte layout) plus a `manifest.json` describing it (data date, line count,
file size, SHA-256). No JSON/`Codable` parsing needed on the consuming side — just raw bytes.

Each line carries: its OSM way id(s) (a real line is sometimes split across several OSM ways —
`merge.py` reassembles them, never across a station, see below), name, raw `aerialway`/`railway`
type, `detachable` tag, ordered geometry, and bounding box. Each station/pylon carries: id, position,
name/ref.

## Attribution and licensing

The data comes from [OpenStreetMap](https://www.openstreetmap.org/copyright), available under the
[Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/summary/). The
required attribution (`© OpenStreetMap contributors, ODbL 1.0`) is written both here and **inside**
every generated `.rtox` file (`format.py`'s `attribution` field) — an extract that circulates without
this README still carries its own attribution. See [`LICENSE-DATA.md`](LICENSE-DATA.md) for the
full ODbL summary and what it requires of anyone redistributing a derived extract like this one.

The code in this repository (the generator itself) does not yet have a chosen license — see the
open issue/discussion in this repository for the proposal under consideration.

## Usage

```
# Full extract from OpenStreetMap via Overpass (needs network; paces itself at one request per
# region per minute, see overpass_source.MIN_INTERVAL_S):
python3 generate.py --source overpass --out world.rtox.gz --manifest world-manifest.json

# From already-saved Overpass JSON responses (no network — used for test-extract/):
python3 generate.py --source json --input a.json b.json --out test.rtox.gz --manifest test-manifest.json
```

The full world extract is **not** committed here (it's built and published by the monthly job, see
below) — only a small sample (`test-extract/`, Alps + Pisa, a few KB) is, for trying the format
without network access.

### Why Overpass by region, not a `planet.osm.pbf` extract

See the module docstring in `overpass_source.py`: a full planet file is too large for a standard
CI runner's disk budget; querying Overpass region-by-region (continent-sized bounding boxes, with a
politeness delay between requests) gets the same worldwide coverage for aerialways/funiculars in
about 15 minutes.

### Merging a line split across several OSM ways (`merge.py`)

A real line is sometimes mapped as more than one OSM `way` (a funicular line observed in testing was
split across 5 ways). Three signals, checked in order, merge the ways of one real line together —
see the module docstring in `merge.py` for the full detail:

1. an OSM relation (`type=route`, `route=aerialway`/`funicular`);
2. an OSM node shared exactly at the endpoint of two ways;
3. endpoints within 15 m (no relation, no shared node) — a threshold chosen to stay well under any
   plausible distance between two different, nearby, unrelated lines.

**A merge never crosses a station** (`aerialway=station` node): two lines that happen to share or
nearly share a cabin-change station stay two separate entities, never one. This rule
(`_contact_blocked_by_station` in `merge.py`) is checked before every candidate merge, regardless of
which of the three signals above triggered it.

## Monthly release

`.github/workflows/monthly.yml` regenerates the world extract on the 1st of every month (and on
manual `workflow_dispatch`), runs a few sanity checks before publishing (line count hasn't dropped
more than 10% versus the last published extract; known control lines are still present by OSM id;
the lines known to require per-trunk separation still come back as separate entities, not merged
through a station), and — only if every check passes — publishes `world.rtox.gz` + `manifest.json`
as a dated GitHub release. The latest release is always reachable at a fixed URL
(`releases/latest/download/manifest.json` and `.../world.rtox.gz`), so a consuming app can always
fetch the current data without knowing the release tag in advance.

## Tests

```
python3 -m unittest test_generate -v
```
