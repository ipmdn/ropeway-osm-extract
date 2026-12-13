#!/usr/bin/env python3
"""`python3 -m unittest Tools.osm-extract.test_generate` (or run directly: `python3 test_generate.py`).

Per le istruzioni (giro 1, punto "Verifiche"): unione dei tratti di Pisa in una linea; zip line
esclusa; formato riletto uguale a quello scritto.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import format as fmt
import merge
import parse

FIXTURES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "test-fixtures")
PISA_JSON = os.path.join(FIXTURES_DIR, "osm-pisa.json")
ROSSKOPF_JSON = os.path.join(FIXTURES_DIR, "osm-rosskopf.json")
MESSICO_JSON = os.path.join(FIXTURES_DIR, "osm-messico.json")


class MergeRealPisaTests(unittest.TestCase):
    """Real Overpass data (captured 26/10/2026): 5 `railway=funicular`
    ways, no relation in this stored file (the app's own query never fetches relations). 4 of the 5
    share exact OSM node ids end-to-end (verified live, 04/12/2026: way 172795794 ends at node
    1836480399, way 1029362045 also ends there; 1029362045 starts at 4741865713, 1029362046 ends
    there; 1029362046 starts at 4741865697, 388293034 ends there) — the endpoint-adjacency merge key
    alone must fold these 4 into one line. The 5th way (481252753) sits ~93 m from its nearest
    neighbour (no shared node) — confirmed live against Overpass that it is not a member of ANY route
    relation either (`overpass.private.coffee`, 04/12/2026) — it must stay a separate, one-way line,
    not be force-merged by a loose distance tolerance.
    """

    @classmethod
    def setUpClass(cls):
        with open(PISA_JSON) as f:
            cls.payload = json.load(f)

    def test_four_of_five_ways_merge_into_one_line_by_shared_node(self):
        region = parse.parse_overpass_json(self.payload)
        self.assertEqual(len(region.ways), 5, "fixture itself has 5 ways")
        lines = merge.build_lines(region)
        self.assertEqual(len(lines), 2, "expected one merged 4-way line + one separate 1-way line")
        sizes = sorted(len(line.member_way_ids) for line in lines)
        self.assertEqual(sizes, [1, 4])
        merged = next(line for line in lines if len(line.member_way_ids) == 4)
        self.assertEqual(
            merged.member_way_ids,
            sorted([172795794, 1029362045, 1029362046, 388293034]),
        )
        lone = next(line for line in lines if len(line.member_way_ids) == 1)
        self.assertEqual(lone.member_way_ids, [481252753])

    def test_merged_line_geometry_is_continuous(self):
        region = parse.parse_overpass_json(self.payload)
        lines = merge.build_lines(region)
        merged = next(line for line in lines if len(line.member_way_ids) == 4)
        total_points_in_members = sum(
            len(w.geometry) for w in region.ways if w.id in merged.member_way_ids
        )
        # Chaining drops one duplicated shared point per junction (3 junctions for 4 ways).
        self.assertEqual(len(merged.points), total_points_in_members - 3)


class MergeRealMessicoStationBlocksMergeTests(unittest.TestCase):
    """Giro 3 (10/12/2026, difetto trovato sul giro 2's own measurement): Cablebús Línea 2's two
    real trunks (ways 733415474/971830671) and Mexicable Línea 2's (1157861769/1157861772) must
    NEVER merge into one line — their trunks meet exactly at a cabin-change station, not a plain
    geometry junction like Pisa's.

    A real Overpass capture (04/12/2026) has no `tags` at all on its `node`
    elements (the query never requested node tags) and no `relation` elements either — a narrower
    capture than the live Overpass answer that actually built the real bundled extract (which DOES
    carry a `route` relation grouping these trunks, per `merge.py`'s own module docstring: "a
    relation often describes the whole commercial line, not the single physical installation" — the
    real, documented cause of this bug). This test adds that missing but realistic relation, plus
    the real, already-confirmed station tags (giro 2 report,
    Real-world ground truth: node 8932134798 is "Xalpa", one line's
    cabin-change station; node 8934270158 is "Dr. Jorge Jiménez Cantú", Mexicable's — the exact same
    node id both of Mexicable's ways in this fixture already share), onto the loaded payload in
    memory only — the fixture file on disk is never touched.
    """

    @classmethod
    def setUpClass(cls):
        with open(MESSICO_JSON) as f:
            cls.payload = json.load(f)

    def _region(self, *, relation_member_ids=None, with_station_tags: bool) -> parse.ParsedRegion:
        payload = json.loads(json.dumps(self.payload))  # deep copy, fixture file never touched
        if with_station_tags:
            station_tags = {
                8932134798: {"aerialway": "station", "name": "Xalpa"},
                8934270158: {"aerialway": "station", "name": "Dr. Jorge Jiménez Cantú"},
            }
            for element in payload["elements"]:
                if element["type"] == "node" and element["id"] in station_tags:
                    element["tags"] = station_tags[element["id"]]
        if relation_member_ids:
            payload["elements"].append({
                "type": "relation", "id": 999001,
                "tags": {"type": "route", "route": "aerialway", "name": "Cablebús Línea 2"},
                "members": [{"type": "way", "ref": wid, "role": ""} for wid in relation_member_ids],
            })
        return parse.parse_overpass_json(payload)

    def test_mexicable_trunks_stay_separate_installations(self):
        """Exact shared endpoint node (8934270158) — no relation needed to reproduce this one."""
        region = self._region(with_station_tags=True)
        lines = merge.build_lines(region)
        way_to_line = {wid: idx for idx, line in enumerate(lines) for wid in line.member_way_ids}
        self.assertIn(1157861769, way_to_line)
        self.assertIn(1157861772, way_to_line)
        self.assertNotEqual(
            way_to_line[1157861769], way_to_line[1157861772],
            "Mexicable's trunks were merged across their cabin-change station",
        )

    def test_without_the_station_tag_mexicable_merges_wrongly(self):
        """Confirms the test above would have caught the original bug: without the station tag,
        the exact shared node alone still merges Mexicable's two ways (today's actual fixture)."""
        region = self._region(with_station_tags=False)
        lines = merge.build_lines(region)
        way_to_line = {wid: idx for idx, line in enumerate(lines) for wid in line.member_way_ids}
        self.assertEqual(way_to_line[1157861769], way_to_line[1157861772])

    def test_cablebus_trunks_stay_separate_even_inside_one_route_relation(self):
        """The real-world mechanism (module docstring): a `route` relation lists both trunks as one
        commercial line. Must still not merge once the shared contact point is tagged a station."""
        region = self._region(relation_member_ids=[733415474, 971830671], with_station_tags=True)
        lines = merge.build_lines(region)
        way_to_line = {wid: idx for idx, line in enumerate(lines) for wid in line.member_way_ids}
        self.assertIn(733415474, way_to_line)
        self.assertIn(971830671, way_to_line)
        self.assertNotEqual(
            way_to_line[733415474], way_to_line[971830671],
            "Cablebús's two trunks were merged, within one route relation, across their cabin-change station",
        )

    def test_without_the_station_tag_the_same_relation_merges_cablebus_wrongly(self):
        """Confirms the test above would have caught the original bug: the same relation, without
        the station tag, merges the two Cablebús ways — exactly the real, reported defect."""
        region = self._region(relation_member_ids=[733415474, 971830671], with_station_tags=False)
        lines = merge.build_lines(region)
        way_to_line = {wid: idx for idx, line in enumerate(lines) for wid in line.member_way_ids}
        self.assertEqual(way_to_line[733415474], way_to_line[971830671])


class SyntheticStationBlocksMergeTests(unittest.TestCase):
    """Minimal synthetic case for the general rule, independent of any real fixture: two ways that
    share an exact endpoint node must merge UNLESS that shared node is tagged `aerialway=station`."""

    @staticmethod
    def _two_way_payload(shared_node_tags: dict | None) -> dict:
        shared_node = {"type": "node", "id": 100, "lat": 46.0, "lon": 11.0}
        if shared_node_tags:
            shared_node["tags"] = shared_node_tags
        return {
            "elements": [
                shared_node,
                {"type": "way", "id": 1, "tags": {"aerialway": "gondola"}, "nodes": [1, 100],
                 "geometry": [{"lat": 45.99, "lon": 10.99}, {"lat": 46.0, "lon": 11.0}]},
                {"type": "way", "id": 2, "tags": {"aerialway": "gondola"}, "nodes": [100, 2],
                 "geometry": [{"lat": 46.0, "lon": 11.0}, {"lat": 46.01, "lon": 11.01}]},
            ]
        }

    def test_two_ways_sharing_a_plain_junction_node_merge(self):
        region = parse.parse_overpass_json(self._two_way_payload(shared_node_tags=None))
        lines = merge.build_lines(region)
        self.assertEqual(len(lines), 1)
        self.assertEqual(sorted(lines[0].member_way_ids), [1, 2])

    def test_two_ways_sharing_a_station_node_stay_separate(self):
        region = parse.parse_overpass_json(
            self._two_way_payload(shared_node_tags={"aerialway": "station", "name": "Mid Station"})
        )
        lines = merge.build_lines(region)
        self.assertEqual(len(lines), 2, "a shared station node must never merge the two ways")
        sizes = sorted(len(line.member_way_ids) for line in lines)
        self.assertEqual(sizes, [1, 1])

    def test_two_ways_close_but_not_touching_through_a_nearby_station_stay_separate(self):
        """Same rule, the distance-tolerance path: no exact shared node, but the two endpoints are
        within ENDPOINT_MERGE_TOLERANCE_M of each other AND a free-standing station node sits right
        at that junction (within STATION_ASSOCIATION_DISTANCE_M) — must not merge either."""
        payload = {
            "elements": [
                {"type": "node", "id": 200, "lat": 46.0, "lon": 11.0, "tags": {"aerialway": "station", "name": "Junction"}},
                {"type": "way", "id": 1, "tags": {"aerialway": "gondola"}, "nodes": [1, 2],
                 "geometry": [{"lat": 45.99, "lon": 10.99}, {"lat": 46.0, "lon": 11.0}]},
                {"type": "way", "id": 2, "tags": {"aerialway": "gondola"}, "nodes": [3, 4],
                 # ~10 m from way 1's end (inside ENDPOINT_MERGE_TOLERANCE_M), not the exact same node.
                 "geometry": [{"lat": 46.00008, "lon": 11.00008}, {"lat": 46.01, "lon": 11.01}]},
            ]
        }
        region = parse.parse_overpass_json(payload)
        lines = merge.build_lines(region)
        self.assertEqual(len(lines), 2, "a nearby station at the junction must still block the merge")


class ZipLineExcludedTests(unittest.TestCase):
    def test_zip_line_way_is_dropped(self):
        payload = {
            "elements": [
                {"type": "way", "id": 1, "tags": {"aerialway": "zip_line"},
                 "nodes": [10, 11], "geometry": [{"lat": 45.0, "lon": 11.0}, {"lat": 45.001, "lon": 11.001}]},
                {"type": "way", "id": 2, "tags": {"aerialway": "gondola"},
                 "nodes": [20, 21], "geometry": [{"lat": 46.0, "lon": 7.0}, {"lat": 46.01, "lon": 7.01}]},
            ]
        }
        region = parse.parse_overpass_json(payload)
        self.assertEqual([w.id for w in region.ways], [2], "only the gondola way should survive")
        lines = merge.build_lines(region)
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0].type_name, "gondola")


class FormatRoundTripTests(unittest.TestCase):
    def test_write_then_read_back_equal(self):
        lines = [
            fmt.MergedLine(
                member_way_ids=[172795794, 1029362045],
                name="Pisa Mover",
                type_name="funicular",
                detachable=None,
                points=[(43.68, 10.39), (43.681, 10.391), (43.682, 10.392)],
                stations=[fmt.OSMNode(id=1, lat=43.68, lon=10.39, name="Aeroporto", ref=None)],
                pylons=[fmt.OSMNode(id=2, lat=43.681, lon=10.391, name=None, ref="P1")],
            ),
            fmt.MergedLine(
                member_way_ids=[481252753],
                name=None,
                type_name="funicular",
                detachable=False,
                points=[(43.70, 10.40), (43.701, 10.401)],
            ),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "test.rtox.gz")
            fmt.write_gz(path, lines, osm_data_date_unix=1780000000)
            read_back, date_unix = fmt.read_gz(path)

        self.assertEqual(date_unix, 1780000000)
        self.assertEqual(len(read_back), len(lines))
        for original, roundtripped in zip(lines, read_back):
            self.assertEqual(roundtripped.member_way_ids, original.member_way_ids)
            self.assertEqual(roundtripped.name, original.name)
            self.assertEqual(roundtripped.type_name, original.type_name)
            self.assertEqual(roundtripped.detachable, original.detachable)
            self.assertEqual(len(roundtripped.points), len(original.points))
            for (olat, olon), (rlat, rlon) in zip(original.points, roundtripped.points):
                self.assertAlmostEqual(olat, rlat, places=5)
                self.assertAlmostEqual(olon, rlon, places=5)
            self.assertEqual(len(roundtripped.stations), len(original.stations))
            self.assertEqual(len(roundtripped.pylons), len(original.pylons))
            if original.stations:
                self.assertEqual(roundtripped.stations[0].name, original.stations[0].name)
            if original.pylons:
                self.assertEqual(roundtripped.pylons[0].ref, original.pylons[0].ref)


class RosskopfSanityTest(unittest.TestCase):
    """A single-way real installation must pass through untouched (nothing to merge)."""

    def test_single_way_stays_one_line(self):
        with open(ROSSKOPF_JSON) as f:
            payload = json.load(f)
        region = parse.parse_overpass_json(payload)
        lines = merge.build_lines(region)
        self.assertEqual(len(lines), 1)
        self.assertEqual(len(lines[0].member_way_ids), 1)


if __name__ == "__main__":
    unittest.main()
