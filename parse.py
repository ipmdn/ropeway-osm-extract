"""Overpass JSON -> raw ways/nodes/relations, before merging (`merge.py`).

Filters the same aerialway/funicular tags a consuming app typically needs (`zip_line` always
dropped) but keeps every way separate and also keeps `relation` elements — `merge.py` needs them to
group a line's segments.
"""
from __future__ import annotations

from dataclasses import dataclass, field

TYPE_BY_AERIALWAY = {
    "gondola": "gondola",
    "chair_lift": "chair_lift",
    "cable_car": "cable_car",
    "mixed_lift": "mixed_lift",
    "funitel": "funitel",
    # "zip_line" deliberately absent: excluded, same as OSMTypeMapping.installationType.
}


def installation_type(tags: dict) -> str | None:
    if tags.get("railway") == "funicular":
        return "funicular"
    return TYPE_BY_AERIALWAY.get(tags.get("aerialway"))


def detachable(tags: dict) -> bool | None:
    value = tags.get("aerialway:detachable")
    if value == "yes":
        return True
    if value == "no":
        return False
    return None


@dataclass
class RawNode:
    id: int
    lat: float
    lon: float
    tags: dict


@dataclass
class RawWay:
    id: int
    tags: dict
    node_ids: list[int]
    geometry: list[tuple[float, float]]  # (lat, lon), from Overpass "geometry" (out geom)
    type_name: str  # already filtered: gondola/chair_lift/cable_car/mixed_lift/funitel/funicular


@dataclass
class RawRelation:
    id: int
    tags: dict
    member_way_ids: list[int] = field(default_factory=list)


@dataclass
class ParsedRegion:
    ways: list[RawWay]
    nodes_by_id: dict[int, RawNode]
    relations: list[RawRelation]


def parse_overpass_json(payload: dict) -> ParsedRegion:
    nodes_by_id: dict[int, RawNode] = {}
    ways: list[RawWay] = []
    relations: list[RawRelation] = []

    for element in payload.get("elements", []):
        kind = element.get("type")
        if kind == "node":
            nodes_by_id[element["id"]] = RawNode(
                id=element["id"], lat=element["lat"], lon=element["lon"],
                tags=element.get("tags", {}),
            )
        elif kind == "way":
            tags = element.get("tags", {})
            type_name = installation_type(tags)
            if type_name is None:
                continue  # zip_line or an unrelated way tag combination
            geometry_field = element.get("geometry")
            if geometry_field:
                geometry = [(p["lat"], p["lon"]) for p in geometry_field if "lat" in p and "lon" in p]
            else:
                geometry = []
            if len(geometry) < 2:
                continue
            ways.append(
                RawWay(
                    id=element["id"], tags=tags, node_ids=element.get("nodes", []),
                    geometry=geometry, type_name=type_name,
                )
            )
        elif kind == "relation":
            tags = element.get("tags", {})
            if tags.get("type") != "route" or tags.get("route") not in ("aerialway", "funicular"):
                continue
            member_way_ids = [
                m["ref"] for m in element.get("members", []) if m.get("type") == "way"
            ]
            relations.append(RawRelation(id=element["id"], tags=tags, member_way_ids=member_way_ids))

    return ParsedRegion(ways=ways, nodes_by_id=nodes_by_id, relations=relations)
