"""Fetch the world's aerialway/funicular ways + route relations from Overpass, split into regions.

Why Overpass-by-region and not a planet.osm.pbf + osmium extract: measured 04/12/2026,
`planet-latest.osm.pbf` (`planet.openstreetmap.org`) is **96 205 223 744 bytes (~89.6 GiB)**, HTTP
HEAD, real redirect chain to the official S3 mirror. A standard GitHub Actions Linux runner
guarantees only **14 GB** of free disk and a **6 hour** job limit (`docs.github.com`, "About
GitHub-hosted runners", confirmed 04/12/2026) — the planet file alone does not fit, before even
extracting or filtering it. Overpass, queried in bounded regions with pacing, needs none of that:
the whole filtered result is a few MB.

No single worldwide query without a bbox: Overpass's own fair-use guidance, and prior experience
with repeated 502 "at capacity" answers on the main instance for a single large query, both say a
huge unbounded query is the one most likely to be refused or time out. Splitting by continent-sized
bbox keeps each request's result in the hundreds-to-low-thousands of ways (measured once on two
sample regions: 1680 and 157 ways respectively, for areas much smaller than a continent) —
comfortably inside one request's timeout.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request

# (south, west, north, east) in degrees. Approximate, generous continental boxes — some overlap on
# purpose (a way near a boundary must be found by at least one chunk; Overpass returns a way's FULL
# geometry regardless of which chunk's bbox matched it, so a way appearing in two chunks is an exact
# duplicate by id, deduplicated in `generate.py`, not two different partial ways to stitch back
# together).
WORLD_REGIONS: list[tuple[str, tuple[float, float, float, float]]] = [
    ("europe", (34.5, -11.0, 71.5, 40.0)),
    ("asia_west_to_mid", (-10.0, 40.0, 82.0, 100.0)),
    ("asia_east", (-10.0, 100.0, 82.0, 180.0)),
    ("asia_antimeridian", (-10.0, -180.0, 82.0, -169.0)),
    ("africa", (-35.5, -18.0, 38.0, 52.0)),
    ("north_america", (5.0, -170.0, 72.0, -50.0)),
    ("south_america", (-56.0, -82.0, 13.0, -34.0)),
    ("oceania", (-48.0, 110.0, 9.5, 180.0)),
]

DEFAULT_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]

# Same shape as `OSMService.defaultRetryDelays` (`OSMService.swift`), shortened: this runs once in a
# bounded CI job, not as a background app retry queue — a chunk that still fails after these gives up
# loudly (non-zero exit) rather than stalling the job for hours.
RETRY_DELAYS_S = [5, 15, 30, 60]
BUSY_HTTP_STATUSES = {429, 502, 503, 504}
MIN_INTERVAL_S = 60.0  # Politeness budget: one request per endpoint per this many seconds.

def build_query(bbox: tuple[float, float, float, float], timeout_s: int = 180) -> str:
    """Overpass QL query for aerialway/funicular ways plus their member pylons/stations and the
    `route` relations that reference them (needed to merge segments, see `merge.py`) within `bbox`.
    `zip_line` is dropped from the tag filter. `[bbox:...]` applies to every unqualified element in
    the query."""
    south, west, north, east = bbox
    box = f"{south},{west},{north},{east}"
    return f"""
[out:json][timeout:{timeout_s}][bbox:{box}];
(
  way["aerialway"~"^(gondola|chair_lift|cable_car|mixed_lift|funitel)$"];
  way["railway"="funicular"];
)->.lines;
.lines out body geom;
node(w.lines)["aerialway"~"^(pylon|station)$"]->.n;
.n out body;
node["aerialway"="station"];
out body;
rel(bw.lines)[type=route][route~"^(aerialway|funicular)$"];
out body;
""".strip()


class OverpassError(RuntimeError):
    pass


def fetch_region(
    bbox: tuple[float, float, float, float],
    endpoints: list[str] | None = None,
    timeout_s: int = 180,
    # Overpass's fair-use policy asks for an identifiable user agent and a way to reach the
    # operator — see https://wiki.openstreetmap.org/wiki/Overpass_API#Introduction.
    user_agent: str = "ropeway-osm-extract/1 (+https://github.com/ipmdn/ropeway-osm-extract)",
    sleep: "callable" = time.sleep,
) -> tuple[dict, float, int]:
    """Returns (parsed JSON, wall-clock seconds, response byte size). Raises OverpassError if every
    endpoint and every retry are exhausted."""
    query = build_query(bbox, timeout_s=timeout_s)
    last_error: Exception | None = None
    for endpoint in endpoints or DEFAULT_ENDPOINTS:
        delays = iter(RETRY_DELAYS_S)
        while True:
            start = time.monotonic()
            try:
                request = urllib.request.Request(
                    endpoint,
                    data=f"data={urllib.parse.quote(query)}".encode("ascii"),
                    headers={"User-Agent": user_agent, "Content-Type": "application/x-www-form-urlencoded"},
                )
                with urllib.request.urlopen(request, timeout=timeout_s + 30) as response:
                    body = response.read()
                elapsed = time.monotonic() - start
                return json.loads(body), elapsed, len(body)
            except urllib.error.HTTPError as error:
                last_error = error
                if error.code not in BUSY_HTTP_STATUSES:
                    break  # not a transient "busy" error: no point retrying this endpoint
            except Exception as error:  # network error, timeout, bad JSON
                last_error = error
            delay = next(delays, None)
            if delay is None:
                break
            sleep(delay)
        # Exhausted retries on this endpoint; try the next one (no extra sleep — a different host).
    raise OverpassError(f"region {bbox}: every endpoint failed, last error: {last_error}")
