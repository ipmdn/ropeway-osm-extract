"""Merge the segments of one real installation into a single line (giro 1, punto 1 e 1c-2 della
proposal that led to this tool).

Three merge keys, any of which puts two ways in the same group (union-find):
  1. **Same OSM route relation** (`type=route`, `route=aerialway`/`funicular`) — the authoritative
     signal when present. Verified against a real case (04/12/2026, live Overpass query against
     `overpass.private.coffee`): Pisa's "Pisa Mover" relation (id 7085517) groups 4 of its 5
     `railway=funicular` ways — the group a pure endpoint-adjacency merge also finds (below), so for
     Pisa the relation adds no new grouping; it is kept as the primary key because it is the only
     signal OSM itself vouches for, and a real multi-segment line elsewhere could rely on it alone
     (no shared node at all between two of its ways).
  2. **Exact shared endpoint node id** — two ways whose first/last member node id is literally the
     same node. Zero false-merge risk (no distance tolerance involved): confirmed on the real Pisa
     data that 4 of its 5 ways chain this way (172795794 -> 1029362045 -> 1029362046 -> 388293034,
     each pair sharing one exact node id, from a real Overpass capture).
  3. **Endpoint distance under a small tolerance** — fallback for ways whose segments were drawn
     without a shared node (a real gap in the source mapping). Tolerance: 15 m, chosen so it is
     comfortably above ordinary OSM node-placement noise (sub-metre to a few metres between
     independently-traced parallel segments) and comfortably below any plausible distance between
     two DIFFERENT nearby installations (the app's own `installationMatchDistance`/
     `osmStationAssociationDistance` defaults are 40 m / 100 m — using something in that range here
     would risk merging two distinct, nearby lift lines; 15 m does not, on the one real case
     available: Pisa's unlinked 5th way sits 93 m from its nearest neighbour, i.e. well outside this
     tolerance, and is correctly NOT merged by it — confirmed not to belong to the "Pisa Mover"
     relation either, by a live query, so leaving it as its own one-way group is the accurate
     reading of the source data, not a gap in this tool).

After grouping, the ways in each group are chained into one ordered polyline by a greedy
endpoint-matching walk (exact node id first, then the same 15 m tolerance), reversing a way's point
order when needed so consecutive ways run head-to-tail. A group that cannot be fully chained (a real
branch, or two components neither relation nor endpoint ties together) still keeps every member way's
points, concatenated in the order found — documented as a known limitation, not silently hidden.

**Giro 3 (10/12/2026, difetto trovato sul giro 2's own measurement)**: none of the three merge keys
above may fuse two ways across a **station** — a real place where cabins change is a different
installation, even when an OSM `route` relation lists both sides as one commercial line (confirmed,
04/12/2026: Cablebús Línea 2's two real trunks, member ways 733415474/971830671, and Mexicable Línea
2's three, 965760790/1157861769/1157861772, were wrongly fused into one line each by this file before
this fix — their trunks meet exactly at a cabin-change station, "Xalpa"/"Dr. Jorge Jiménez Cantú").
`_contact_blocked_by_station` below is consulted before every union (relation, exact endpoint, and
distance-tolerance alike): the contact point between the two ways must not be, or sit within
`STATION_ASSOCIATION_DISTANCE_M` of, an `aerialway=station` node. Pisa's own real junctions (no
`node` elements with tags in the committed fixture at all, i.e. no stations known there) are
unaffected — confirmed by the existing `MergeRealPisaTests` staying green.
"""
from __future__ import annotations

import math

from parse import ParsedRegion, RawWay
from format import MergedLine, OSMNode

ENDPOINT_MERGE_TOLERANCE_M = 15.0
# A free station node (not a member of any merged line's ways) still belongs to that line if it
# sits within this distance of one of the line's two true ends. 100 m is a reasonable default for
# matching a station building to the line it serves; a consuming app may use a different value.
STATION_ASSOCIATION_DISTANCE_M = 100.0


def _haversine_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1 = a
    lat2, lon2 = b
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    x = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.asin(math.sqrt(x))


class _UnionFind:
    def __init__(self, items: list[int]):
        self.parent = {item: item for item in items}

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[ra] = rb


class _StationIndex:
    """Grid-bucketed `aerialway=station` node positions — same bucketing idea `build_lines` already
    uses for `nearby_free_stations`, just a smaller cell (111 m) sized for the local, contact-point
    check here rather than attaching a free station to a finished line's far-apart ends."""

    _CELL_SIZE_DEG = 0.001  # ~111 m — comfortably above STATION_ASSOCIATION_DISTANCE_M (100 m), so
    # the fixed 3x3 neighbourhood below always reaches every station within that distance.

    def __init__(self, nodes_by_id: dict[int, object]):
        self.buckets: dict[tuple[int, int], list[tuple[float, float]]] = {}
        for node in nodes_by_id.values():
            if _node_kind(node.tags) != "station":
                continue
            cell = (int(node.lat / self._CELL_SIZE_DEG), int(node.lon / self._CELL_SIZE_DEG))
            self.buckets.setdefault(cell, []).append((node.lat, node.lon))

    def has_station_within(self, point: tuple[float, float], max_distance_m: float) -> bool:
        cell_lat, cell_lon = int(point[0] / self._CELL_SIZE_DEG), int(point[1] / self._CELL_SIZE_DEG)
        for d_lat in (-1, 0, 1):
            for d_lon in (-1, 0, 1):
                for station_point in self.buckets.get((cell_lat + d_lat, cell_lon + d_lon), []):
                    if _haversine_m(point, station_point) <= max_distance_m:
                        return True
        return False


def _best_contact(way_a: RawWay, way_b: RawWay) -> tuple[int | None, tuple[float, float]] | None:
    """Where `way_a` and `way_b` most plausibly meet: an exact shared endpoint node id if one
    exists, else the closest endpoint pair regardless of distance (deliberately NO
    `ENDPOINT_MERGE_TOLERANCE_M` cutoff here — this only locates the point the station rule below
    checks against, it never decides merge eligibility by itself; a relation can legitimately link
    two ways whose nearest endpoints sit well past the tight 15 m geometric tolerance, e.g.
    Cablebús's two trunks, 20 m apart, their own cabin-change station sitting right between them).
    `None` only if one of the ways has no geometry at all to measure from."""
    a_ends = [(way_a.node_ids[0], way_a.geometry[0]), (way_a.node_ids[-1], way_a.geometry[-1])] \
        if way_a.node_ids and way_a.geometry else []
    b_ends = [(way_b.node_ids[0], way_b.geometry[0]), (way_b.node_ids[-1], way_b.geometry[-1])] \
        if way_b.node_ids and way_b.geometry else []
    if not a_ends or not b_ends:
        return None
    best: tuple[int | None, tuple[float, float]] | None = None
    best_distance = None
    for a_node, a_point in a_ends:
        for b_node, b_point in b_ends:
            if a_node == b_node:
                return (a_node, a_point)
            distance = _haversine_m(a_point, b_point)
            if best_distance is None or distance < best_distance:
                best_distance = distance
                best = (None, a_point)
    return best


def _contact_blocked_by_station(
    way_a: RawWay, way_b: RawWay, nodes_by_id: dict[int, object], station_index: _StationIndex
) -> bool:
    """True if `way_a`/`way_b` touch (or nearly touch) at a station — a cabin-change point, so the
    two ways must stay separate installations even when an OSM `route` relation lists both as one
    commercial line (giro 3, 10/12/2026: this is exactly what went wrong for Cablebús/Mexicable)."""
    contact = _best_contact(way_a, way_b)
    if contact is None:
        return False
    node_id, point = contact
    if node_id is not None:
        node = nodes_by_id.get(node_id)
        if node is not None and _node_kind(node.tags) == "station":
            return True
    return station_index.has_station_within(point, STATION_ASSOCIATION_DISTANCE_M)


def group_ways(
    ways: list[RawWay], relation_groups: list[list[int]], nodes_by_id: dict[int, object] | None = None
) -> list[list[RawWay]]:
    """Returns ways grouped into one list per merged line (one group = one physical installation).
    `nodes_by_id` is optional only for callers (and tests) that genuinely have no node data at all —
    without it the station rule has nothing to check and never blocks a union, same as before this
    rule existed."""
    by_id = {w.id: w for w in ways}
    uf = _UnionFind(list(by_id.keys()))
    nodes_by_id = nodes_by_id or {}
    station_index = _StationIndex(nodes_by_id)

    def blocked(a_id: int, b_id: int) -> bool:
        return _contact_blocked_by_station(by_id[a_id], by_id[b_id], nodes_by_id, station_index)

    for member_ids in relation_groups:
        present = [i for i in member_ids if i in by_id]
        for a, b in zip(present, present[1:]):
            if not blocked(a, b):
                uf.union(a, b)

    # Exact shared endpoint node id.
    endpoint_node_id: dict[int, list[int]] = {}
    for way in ways:
        if not way.node_ids:
            continue
        for node_id in (way.node_ids[0], way.node_ids[-1]):
            endpoint_node_id.setdefault(node_id, []).append(way.id)
    for sharing in endpoint_node_id.values():
        for a, b in zip(sharing, sharing[1:]):
            if not blocked(a, b):
                uf.union(a, b)

    # Endpoint distance under tolerance, only between ways not already linked another way.
    # A plain O(n^2) all-pairs scan (every endpoint against every other) does not finish in
    # reasonable time at world scale (~15 000 ways, measured 04/12/2026: timed out past 2 minutes) —
    # bucketed by a ~111 m grid cell (0.001 degree) instead, checking only the 3x3 neighbourhood a
    # point could possibly reach within the 15 m tolerance. A real-world cell this dense in distinct
    # *endpoints* (not stations/pylons) would need dozens of lift lines converging in an area the
    # size of a football pitch — never observed in this project's data.
    cell_size_deg = 0.001
    buckets: dict[tuple[int, int], list[tuple[int, bool, tuple[float, float]]]] = {}
    endpoints: list[tuple[int, bool, tuple[float, float]]] = []
    for way in ways:
        if not way.geometry:
            continue
        for is_start, point in ((True, way.geometry[0]), (False, way.geometry[-1])):
            endpoints.append((way.id, is_start, point))
            cell = (int(point[0] / cell_size_deg), int(point[1] / cell_size_deg))
            buckets.setdefault(cell, []).append((way.id, is_start, point))

    for way_id, _is_start, point in endpoints:
        cell_lat, cell_lon = int(point[0] / cell_size_deg), int(point[1] / cell_size_deg)
        for d_lat in (-1, 0, 1):
            for d_lon in (-1, 0, 1):
                for other_id, _other_is_start, other_point in buckets.get((cell_lat + d_lat, cell_lon + d_lon), []):
                    if other_id == way_id or uf.find(way_id) == uf.find(other_id):
                        continue
                    if _haversine_m(point, other_point) <= ENDPOINT_MERGE_TOLERANCE_M and not blocked(way_id, other_id):
                        uf.union(way_id, other_id)

    groups: dict[int, list[RawWay]] = {}
    for way in ways:
        groups.setdefault(uf.find(way.id), []).append(way)
    return list(groups.values())


def _chain(ways: list[RawWay]) -> list[tuple[float, float]]:
    """Greedy endpoint-matching walk; see module docstring for the two-tier match rule."""
    remaining = list(ways)
    chain_points = list(remaining.pop(0).geometry)
    chain_start_node = ways[0].node_ids[0] if ways[0].node_ids else None
    chain_end_node = ways[0].node_ids[-1] if ways[0].node_ids else None

    def ends_match(node_a: int | None, point_a: tuple[float, float], node_b: int | None, point_b: tuple[float, float]) -> bool:
        if node_a is not None and node_a == node_b:
            return True
        return _haversine_m(point_a, point_b) <= ENDPOINT_MERGE_TOLERANCE_M

    progress = True
    while remaining and progress:
        progress = False
        for idx, candidate in enumerate(remaining):
            if not candidate.geometry:
                continue
            c_start_node = candidate.node_ids[0] if candidate.node_ids else None
            c_end_node = candidate.node_ids[-1] if candidate.node_ids else None
            c_start_pt, c_end_pt = candidate.geometry[0], candidate.geometry[-1]

            if ends_match(chain_end_node, chain_points[-1], c_start_node, c_start_pt):
                chain_points.extend(candidate.geometry[1:])
                chain_end_node = c_end_node
            elif ends_match(chain_end_node, chain_points[-1], c_end_node, c_end_pt):
                chain_points.extend(reversed(candidate.geometry[:-1]))
                chain_end_node = c_start_node
            elif ends_match(chain_start_node, chain_points[0], c_end_node, c_end_pt):
                chain_points[:0] = candidate.geometry[:-1]
                chain_start_node = c_start_node
            elif ends_match(chain_start_node, chain_points[0], c_start_node, c_start_pt):
                chain_points[:0] = list(reversed(candidate.geometry[1:]))
                chain_start_node = c_end_node
            else:
                continue
            remaining.pop(idx)
            progress = True
            break

    # Any way that could not be chained in (a real branch) is appended as-is: every point is kept,
    # nothing silently dropped, even though the result is then not one single simple polyline.
    for leftover in remaining:
        chain_points.extend(leftover.geometry)
    return chain_points


def _node_kind(tags: dict) -> str | None:
    value = tags.get("aerialway")
    if value in ("station", "pylon"):
        return value
    return None


def build_lines(region: ParsedRegion) -> list[MergedLine]:
    relation_groups = [r.member_way_ids for r in region.relations]
    groups = group_ways(region.ways, relation_groups, region.nodes_by_id)

    free_stations = [
        OSMNode(id=n.id, lat=n.lat, lon=n.lon, name=n.tags.get("name"), ref=n.tags.get("ref"))
        for n in region.nodes_by_id.values()
        if _node_kind(n.tags) == "station"
    ]
    # Bucketed the same way as `group_ways`'s endpoint index, cell size large enough for the 100 m
    # station-association distance: checking lines against every free station one by one
    # (`len(lines) * len(free_stations)`) measured ~440 million haversine calls at world scale
    # (04/12/2026, ~15 000 lines x ~31 000 free stations) — did not finish in several minutes.
    station_cell_size_deg = 0.01
    station_buckets: dict[tuple[int, int], list[OSMNode]] = {}
    for station in free_stations:
        cell = (int(station.lat / station_cell_size_deg), int(station.lon / station_cell_size_deg))
        station_buckets.setdefault(cell, []).append(station)

    def nearby_free_stations(point: tuple[float, float]) -> list[OSMNode]:
        cell_lat, cell_lon = int(point[0] / station_cell_size_deg), int(point[1] / station_cell_size_deg)
        found = []
        for d_lat in (-1, 0, 1):
            for d_lon in (-1, 0, 1):
                found.extend(station_buckets.get((cell_lat + d_lat, cell_lon + d_lon), []))
        return found

    lines: list[MergedLine] = []
    for group in groups:
        points = _chain(group)
        if len(points) < 2:
            continue

        member_node_ids = {nid for way in group for nid in way.node_ids}
        stations: list[OSMNode] = []
        pylons: list[OSMNode] = []
        seen_station_ids: set[int] = set()
        for nid in member_node_ids:
            node = region.nodes_by_id.get(nid)
            if node is None:
                continue
            kind = _node_kind(node.tags)
            if kind == "station":
                stations.append(
                    OSMNode(id=node.id, lat=node.lat, lon=node.lon, name=node.tags.get("name"), ref=node.tags.get("ref"))
                )
                seen_station_ids.add(node.id)
            elif kind == "pylon":
                pylons.append(
                    OSMNode(id=node.id, lat=node.lat, lon=node.lon, name=node.tags.get("name"), ref=node.tags.get("ref"))
                )

        line_ends = (points[0], points[-1])
        candidates = {s.id: s for end in line_ends for s in nearby_free_stations(end)}
        for station in candidates.values():
            if station.id in seen_station_ids:
                continue
            near_end = any(
                _haversine_m((station.lat, station.lon), end) <= STATION_ASSOCIATION_DISTANCE_M
                for end in line_ends
            )
            if near_end:
                stations.append(station)
                seen_station_ids.add(station.id)

        name = next((w.tags.get("name") or w.tags.get("name:en") for w in group if w.tags.get("name") or w.tags.get("name:en")), None)
        detachable_values = {w.tags.get("aerialway:detachable") for w in group if w.tags.get("aerialway:detachable")}
        detach = None
        if "yes" in detachable_values:
            detach = True
        elif "no" in detachable_values:
            detach = False

        lines.append(
            MergedLine(
                member_way_ids=sorted(w.id for w in group),
                name=name,
                type_name=group[0].type_name,
                detachable=detach,
                points=points,
                stations=stations,
                pylons=pylons,
            )
        )
    return lines
