"""The compact, versioned, Swift-readable binary format for the OSM extract.

Content: the minimum needed by a consuming app to show a ropeway line offline — per
line: OSM way id(s), name, raw type, `detachable`, ordered geometry, bbox; per station/pylon: id,
position, name/ref. All-ASCII, fixed-width little-endian fields: no Codable/JSON on the Swift side,
just `Data` + manual parsing (the same style already used for `.rtlm` chunks, see
`TelemetryChunkReader`).

Layout (little-endian, no padding):
  magic            4s   b"RTOX"
  schemaVersion    u16
  osmDataDateUnix  i64  (0 if unknown)
  attributionLen   u16
  attribution      attributionLen bytes (UTF-8, ODbL/OSM notice — ODbL summary,
                                          opendatacommons.org/licenses/odbl/summary)
  lineCount        u32
  lines[lineCount]:
    memberCount      u8
    memberWayIDs     memberCount * i64   (every original OSM way id folded into this line —
                                          an installation linked today to one of them must still
                                          find this line after the merge)
    nameLen          u8
    name             nameLen bytes UTF-8
    typeCode         u8   (0 gondola, 1 chair_lift, 2 cable_car, 3 mixed_lift, 4 funitel,
                            5 funicular — matches OSMTypeMapping.installationType; zip_line and
                            anything else is never written)
    detachableCode   u8   (0 unknown, 1 yes, 2 no)
    pointCount       u32
    points           pointCount * (f32 lat, f32 lon)
    bboxMinLat       f32
    bboxMaxLat       f32
    bboxMinLon       f32
    bboxMaxLon       f32
    stationCount     u16
    stations[stationCount]:
      id       i64
      lat      f32
      lon      f32
      nameLen  u8
      name     nameLen bytes UTF-8
      refLen   u8
      ref      refLen bytes UTF-8
    pylonCount       u16
    pylons[pylonCount]:  (same shape as a station)

The file on disk is this layout gzip-compressed (`.rtox.gz`); the manifest next to it carries the
uncompressed/compressed size and the SHA-256 of the compressed file.
"""
from __future__ import annotations

import gzip
import struct
from dataclasses import dataclass, field

MAGIC = b"RTOX"
SCHEMA_VERSION = 1

TYPE_CODES = ["gondola", "chair_lift", "cable_car", "mixed_lift", "funitel", "funicular"]
TYPE_CODE_BY_NAME = {name: i for i, name in enumerate(TYPE_CODES)}

ODBL_ATTRIBUTION = (
    "(c) OpenStreetMap contributors, odbl.openstreetmap.org -- "
    "data made available under the Open Database License (ODbL) 1.0: "
    "https://opendatacommons.org/licenses/odbl/summary/"
)


@dataclass
class OSMNode:
    id: int
    lat: float
    lon: float
    name: str | None = None
    ref: str | None = None


@dataclass
class MergedLine:
    member_way_ids: list[int]
    name: str | None
    type_name: str  # one of TYPE_CODES
    detachable: bool | None  # None = unknown
    points: list[tuple[float, float]]  # (lat, lon), ordered
    stations: list[OSMNode] = field(default_factory=list)
    pylons: list[OSMNode] = field(default_factory=list)

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        lats = [p[0] for p in self.points]
        lons = [p[1] for p in self.points]
        return (min(lats), max(lats), min(lons), max(lons))


def _pack_str(s: str | None, max_len: int = 255) -> bytes:
    data = (s or "").encode("utf-8")[:max_len]
    return struct.pack("<B", len(data)) + data


def _unpack_str(buf: bytes, offset: int) -> tuple[str, int]:
    (length,) = struct.unpack_from("<B", buf, offset)
    offset += 1
    s = buf[offset : offset + length].decode("utf-8")
    return s, offset + length


def _pack_node(node: OSMNode) -> bytes:
    return (
        struct.pack("<qff", node.id, node.lat, node.lon)
        + _pack_str(node.name)
        + _pack_str(node.ref)
    )


def _unpack_node(buf: bytes, offset: int) -> tuple[OSMNode, int]:
    node_id, lat, lon = struct.unpack_from("<qff", buf, offset)
    offset += struct.calcsize("<qff")
    name, offset = _unpack_str(buf, offset)
    ref, offset = _unpack_str(buf, offset)
    return OSMNode(id=node_id, lat=lat, lon=lon, name=name or None, ref=ref or None), offset


def encode(lines: list[MergedLine], osm_data_date_unix: int) -> bytes:
    out = bytearray()
    out += MAGIC
    out += struct.pack("<H", SCHEMA_VERSION)
    out += struct.pack("<q", osm_data_date_unix)
    attribution = ODBL_ATTRIBUTION.encode("utf-8")
    out += struct.pack("<H", len(attribution))
    out += attribution
    out += struct.pack("<I", len(lines))
    for line in lines:
        if len(line.member_way_ids) > 255:
            raise ValueError(f"line with {len(line.member_way_ids)} member ways exceeds u8 count")
        out += struct.pack("<B", len(line.member_way_ids))
        for way_id in line.member_way_ids:
            out += struct.pack("<q", way_id)
        out += _pack_str(line.name)
        out += struct.pack("<B", TYPE_CODE_BY_NAME[line.type_name])
        out += struct.pack("<B", {None: 0, True: 1, False: 2}[line.detachable])
        out += struct.pack("<I", len(line.points))
        for lat, lon in line.points:
            out += struct.pack("<ff", lat, lon)
        min_lat, max_lat, min_lon, max_lon = line.bbox
        out += struct.pack("<ffff", min_lat, max_lat, min_lon, max_lon)
        out += struct.pack("<H", len(line.stations))
        for station in line.stations:
            out += _pack_node(station)
        out += struct.pack("<H", len(line.pylons))
        for pylon in line.pylons:
            out += _pack_node(pylon)
    return bytes(out)


def decode(buf: bytes) -> tuple[list[MergedLine], int]:
    if buf[:4] != MAGIC:
        raise ValueError("not an RTOX file (bad magic)")
    offset = 4
    (schema_version,) = struct.unpack_from("<H", buf, offset)
    offset += 2
    if schema_version != SCHEMA_VERSION:
        raise ValueError(f"unsupported schema version {schema_version}")
    (osm_data_date_unix,) = struct.unpack_from("<q", buf, offset)
    offset += 8
    (attribution_len,) = struct.unpack_from("<H", buf, offset)
    offset += 2
    offset += attribution_len  # attribution text itself not needed back by callers
    (line_count,) = struct.unpack_from("<I", buf, offset)
    offset += 4
    lines: list[MergedLine] = []
    for _ in range(line_count):
        (member_count,) = struct.unpack_from("<B", buf, offset)
        offset += 1
        member_ids = []
        for _ in range(member_count):
            (way_id,) = struct.unpack_from("<q", buf, offset)
            offset += 8
            member_ids.append(way_id)
        name, offset = _unpack_str(buf, offset)
        (type_code,) = struct.unpack_from("<B", buf, offset)
        offset += 1
        (detachable_code,) = struct.unpack_from("<B", buf, offset)
        offset += 1
        (point_count,) = struct.unpack_from("<I", buf, offset)
        offset += 4
        points = []
        for _ in range(point_count):
            lat, lon = struct.unpack_from("<ff", buf, offset)
            offset += 8
            points.append((lat, lon))
        offset += 16  # bbox, recomputed from points on read, not trusted blindly
        (station_count,) = struct.unpack_from("<H", buf, offset)
        offset += 2
        stations = []
        for _ in range(station_count):
            node, offset = _unpack_node(buf, offset)
            stations.append(node)
        (pylon_count,) = struct.unpack_from("<H", buf, offset)
        offset += 2
        pylons = []
        for _ in range(pylon_count):
            node, offset = _unpack_node(buf, offset)
            pylons.append(node)
        lines.append(
            MergedLine(
                member_way_ids=member_ids,
                name=name or None,
                type_name=TYPE_CODES[type_code],
                detachable={0: None, 1: True, 2: False}[detachable_code],
                points=points,
                stations=stations,
                pylons=pylons,
            )
        )
    return lines, osm_data_date_unix


def write_gz(path: str, lines: list[MergedLine], osm_data_date_unix: int) -> bytes:
    raw = encode(lines, osm_data_date_unix)
    with gzip.open(path, "wb", compresslevel=9) as f:
        f.write(raw)
    return raw


def read_gz(path: str) -> tuple[list[MergedLine], int]:
    with gzip.open(path, "rb") as f:
        raw = f.read()
    return decode(raw)
