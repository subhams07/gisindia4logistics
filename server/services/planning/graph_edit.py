"""Scenario copies of the highway graph: close or slow a stretch of road, or add a proposed expressway.

The shared graph is never touched. A road is chosen by *section*: the stretch between two real junctions, named after its
lowest edge and valid only for the graph it was listed from. Closing a section also closes the other carriageway beside it
and every assumed junction link that would let a route slip past, because such links join road ends up to 350 m apart.
Another road that runs beside it stays open and is reported.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import functools
import hashlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pyproj
from scipy.sparse import coo_matrix, csr_matrix
from scipy.sparse.csgraph import connected_components
import shapely
import shapely.ops

from server.models.insight_vocabulary import ToolInputError
from server.models.phase1 import VehicleType
from server.models.planning import RoadSectionsRequest
from server.services.planning import places, travel
from server.services.planning.contract import validated
from server.services.planning.travel import Entry, Network, Point, projected

BESIDE_M = 60.0            # carriageways of one road run closer than this
END_CLEARANCE_M = 75.0     # links this near a section's end belong to the junction there, which stays open
ALONG = 0.8                # |cosine| between two directions that still counts as running alongside
MAX_SECTIONS = 200
INTERCHANGE_LINK_KM = 2.0
LINK_SPEED_KMH = 35.0
AT_NODE_KM = 0.05          # an interchange this near a node of the old road joins it there
Edge = tuple[int, int]     # node IDs, lowest first

_TO_WGS = pyproj.Transformer.from_crs(7755, 4326, always_xy=True)


def edge(u: int, v: int) -> Edge:
    return (int(u), int(v)) if u < v else (int(v), int(u))


# --------------------------------------------------------------------------- #
# Sections: junction-to-junction stretches of real road
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Section:
    nodes: tuple[int, ...]

    @property
    def edges(self) -> list[Edge]:
        return [edge(u, v) for u, v in zip(self.nodes, self.nodes[1:])]

    @property
    def id(self) -> str:
        u, v = min(self.edges)
        return f"{u}-{v}"


def _road_neighbours(graph, node: int) -> list[int]:
    """Nodes joined to this one by a mapped road, leaving out assumed junction links."""
    start, stop = graph.nh_graph.indptr[node:node + 2]
    near = graph.nh_graph.indices[start:stop]
    mask = graph.nh_bridge_mask
    assumed = set(mask.indices[mask.indptr[node]:mask.indptr[node + 1]].tolist())
    return [int(n) for n in near if int(n) not in assumed]


def section_of(graph, u: int, v: int) -> Section:
    """The whole stretch around one road edge, up to the next junction or road end on both sides."""
    def walk(previous: int, current: int) -> list[int]:
        out = [previous, current]
        while current != out[0]:
            onward = [n for n in _road_neighbours(graph, current) if n != previous]
            if len(onward) != 1:
                break
            previous, current = current, onward[0]
            out.append(current)
        return out

    nodes = walk(u, v)
    if nodes[-1] != u:            # otherwise the road is a ring
        nodes = [*reversed(walk(v, u)[1:]), *nodes[1:]]
    return Section(tuple(nodes if nodes[0] <= nodes[-1] else reversed(nodes)))


def parse_section(graph, section_id: str) -> Section:
    try:
        u, v = (int(part) for part in section_id.split("-"))
    except ValueError:
        raise ToolInputError("section_ids: a section ID has the form 123-124; list the sections again and copy one") from None
    n = graph.nh_graph.shape[0]
    if not (0 <= u < v < n) or v not in _road_neighbours(graph, u):
        raise ToolInputError("section_ids: a section ID does not name a mapped road on this network; list the sections again")
    section = section_of(graph, u, v)
    if section.id != section_id:
        raise ToolInputError("section_ids: a section ID does not name the start of a section; list the sections again")
    return section


# --------------------------------------------------------------------------- #
# Listing sections for a person to choose from
# --------------------------------------------------------------------------- #


@functools.lru_cache(maxsize=1)
def _road_names(path: str, mtime_ns: int):
    import geopandas as gpd

    roads = gpd.read_parquet(path, columns=["nh", "name", "gap_fill", "geometry"])
    return shapely.STRtree(roads.geometry.to_numpy()), roads.drop(columns="geometry")


def _road_at(store, longitude: float, latitude: float) -> tuple[str, str, bool] | None:
    """(number such as NH48 or NE4, name, whether it is only a connecting road added for routing) at a point on the network."""
    path = Path(store.data_dir) / "roads" / "india_nh_network.parquet"
    if not path.is_file():
        return None
    tree, roads = _road_names(str(path), path.stat().st_mtime_ns)
    row = roads.iloc[int(tree.nearest(shapely.Point(longitude, latitude)))]
    number, name = (row[c].strip() if isinstance(row[c], str) else "" for c in ("nh", "name"))
    number = number if number.startswith("NE") or not number else f"NH{number}"
    return number, name, bool(row["gap_fill"] == True)  # noqa: E712  (missing is not a connector)


def _road_label(store, longitude: float, latitude: float) -> str | None:
    """The road at a point, for people. A connecting road is never called a National Highway."""
    found = _road_at(store, longitude, latitude)
    if found is None:
        return None
    number, name, connector = found
    if connector:
        return f"{name or 'unnamed road'} (connecting road{f' for {number}' if number else ''})"
    return number or name or "unnamed road"


def _km_of(graph, section: Section) -> float:
    u, v = np.array(section.edges).T
    return float(np.asarray(graph.nh_distance_graph[u, v]).sum())


def describe(store, graph, section: Section) -> dict[str, Any]:
    xy = np.asarray(graph.nh_node_xy)[list(section.nodes)]
    lon, lat = _TO_WGS.transform(xy[:, 0], xy[:, 1])
    line = [[round(float(y), 5), round(float(x), 5)] for x, y in zip(lon, lat)]
    middle = len(line) // 2
    u, v = np.array(section.edges).T
    km = _km_of(graph, section)
    hours = float(np.asarray(graph.nh_graph[u, v]).sum())
    return {"section_id": section.id, "road": _road_label(store, line[middle][1], line[middle][0]), "km": km,
            "speed_kmh": km / hours if hours else None, "start": line[0], "end": line[-1],
            "line": line if len(line) <= 60 else [line[i] for i in np.linspace(0, len(line) - 1, 60).round().astype(int)]}


class _Roads:
    """Every mapped road edge as a straight piece, to find what passes near a point. A node can be 20 km from the middle of a long one."""

    def __init__(self, graph):
        u, v, assumed = _edges(graph)
        self.u, self.v = u[~assumed], v[~assumed]
        xy = np.asarray(graph.nh_node_xy)
        self.start, self.run = xy[self.u], xy[self.v] - xy[self.u]
        self.size = (self.run ** 2).sum(axis=1)

    def near(self, here: np.ndarray, reach_m: float | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(edges, how far along each from 0 to 1, km from there to the point), nearest first: all within reach, or the nearest one."""
        from scripts.clean.graph_builder import geodesic_m

        along = np.clip(((here - self.start) * self.run).sum(axis=1) / np.where(self.size > 0, self.size, 1.0), 0.0, 1.0)
        gap = np.hypot(*(self.start + along[:, None] * self.run - here).T)
        found = np.array([gap.argmin()]) if reach_m is None else np.flatnonzero(gap <= 1.05 * reach_m)      # the projection is up to 2% off
        km = geodesic_m(self.start[found] + along[found, None] * self.run[found], here) / 1000.0
        order = np.argsort(km, kind="stable")
        order = order if reach_m is None else order[km[order] <= reach_m / 1000.0]
        return found[order], along[found[order]], km[order]


def sections_near(graph, point: Point, radius_km: float) -> list[tuple[Section, float]]:
    """(section, km away) of every mapped road that passes within a radius, nearest first."""
    roads = _Roads(graph)
    edges, _, away = roads.near(projected(point), radius_km * 1000.0)
    out: list[tuple[Section, float]] = []
    covered: set[Edge] = set()
    for u, v, km in zip(roads.u[edges].tolist(), roads.v[edges].tolist(), away.tolist()):
        if edge(u, v) not in covered:
            section = section_of(graph, u, v)
            covered.update(section.edges)
            out.append((section, km))
    return out


def sections_on_path(graph, nodes: tuple[int, ...]) -> list[Section]:
    """The road sections a route uses, in travel order; assumed junction links are left out."""
    out, covered = [], set()
    for u, v in zip(nodes, nodes[1:]):
        if edge(u, v) in covered or graph.nh_bridge_mask[u, v]:
            continue
        section = section_of(graph, u, v)
        covered.update(section.edges)
        out.append(section)
    return out


# --------------------------------------------------------------------------- #
# Restrictions
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Affected:
    """Every edge a restriction touches, split by why it is included, and the other roads beside it, which it does not touch."""
    chosen: frozenset[Edge]
    beside: frozenset[Edge]
    links: frozenset[Edge]
    apart: frozenset[Edge] = frozenset()

    @property
    def all(self) -> frozenset[Edge]:
        return self.chosen | self.beside | self.links


def affected_edges(store, graph, sections: list[Section]) -> Affected:
    """The chosen sections, the other carriageway beside them, and the assumed links that would bypass them."""
    chosen = frozenset(e for s in sections for e in s.edges)
    xy = np.asarray(graph.nh_node_xy)
    u, v, assumed = _edges(graph)
    low, high = np.minimum(xy[u], xy[v]), np.maximum(xy[u], xy[v])
    beside: set[Edge] = set()
    links: set[Edge] = set()
    apart: set[Edge] = set()
    dead: set[int] = set()        # nodes that lie on the closed stretch itself
    for section in sections:
        line = shapely.LineString(xy[list(section.nodes)])
        clear = min(END_CLEARANCE_M, line.length / 4)
        inner = shapely.ops.substring(line, clear, line.length - clear)
        zone = inner.buffer(BESIDE_M, cap_style="flat")
        west, south, east, north = zone.bounds
        near = np.flatnonzero((low[:, 0] <= east) & (high[:, 0] >= west) & (low[:, 1] <= north) & (high[:, 1] >= south))
        pieces = shapely.linestrings(np.stack([xy[u[near]], xy[v[near]]], axis=1))
        shared = shapely.length(shapely.intersection(pieces, zone))
        ends = xy[[section.nodes[0], section.nodes[-1]]]
        dead.update(int(n) for n in section.nodes[1:-1])
        for i, piece, overlap in zip(near.tolist(), pieces, shared.tolist()):
            pair = edge(u[i], v[i])
            if pair in chosen:
                continue
            parallel = overlap >= 0.5 * min(piece.length, inner.length) > 0 and _same_direction(line, piece)
            if assumed[i]:
                a, b = (np.hypot(*(ends - xy[n]).T) <= clear for n in pair)
                if parallel or a[0] and b[1] or a[1] and b[0]:
                    links.add(pair)
            elif parallel and _same_road(store, line, piece):
                beside.add(pair)
                dead.update(n for n in pair if zone.contains(shapely.Point(xy[n])))
            elif parallel:
                apart.add(pair)
    for node in dead:
        start, stop = graph.nh_bridge_mask.indptr[node:node + 2]
        links.update(edge(node, other) for other in graph.nh_bridge_mask.indices[start:stop].tolist())
    return Affected(chosen, frozenset(beside), frozenset(links), frozenset(apart - beside))


def roads_left_open(store, graph, affected: Affected) -> list[dict[str, Any]]:
    """Other roads that run beside a restricted stretch for half of its length or more: trips may simply change to them."""
    xy = np.asarray(graph.nh_node_xy)
    km: defaultdict[str, float] = defaultdict(float)
    for u, v in sorted(affected.apart):
        longitude, latitude = _TO_WGS.transform(*((xy[u] + xy[v]) / 2))
        km[_road_label(store, longitude, latitude) or "unnamed road"] += float(graph.nh_distance_graph[u, v])
    whole = sum(float(graph.nh_distance_graph[u, v]) for u, v in affected.chosen)
    return [{"road": road, "km": length} for road, length in sorted(km.items(), key=lambda item: (-item[1], item[0])) if length >= whole / 2]


def _edges(graph) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Each edge once as (lower node, higher node, whether it is an assumed junction link)."""
    n = graph.nh_graph.shape[0]
    rows = np.repeat(np.arange(n), np.diff(graph.nh_graph.indptr))
    columns = np.asarray(graph.nh_graph.indices)
    once = rows < columns
    u, v = rows[once], columns[once]
    marked = np.repeat(np.arange(n, dtype=np.int64), np.diff(graph.nh_bridge_mask.indptr)) * n + graph.nh_bridge_mask.indices
    return u, v, np.isin(u.astype(np.int64) * n + v, marked)


def _same_direction(line, piece) -> bool:
    """The straight piece runs the way the line does where the two are closest, instead of crossing it."""
    a, b = shapely.get_coordinates(piece)
    at = line.project(shapely.Point((a + b) / 2))
    ahead = shapely.get_coordinates(shapely.line_interpolate_point(line, [max(0.0, at - 25), min(line.length, at + 25)]))
    way, own = ahead[1] - ahead[0], b - a
    size = np.hypot(*way) * np.hypot(*own)
    return bool(size) and abs(float(way @ own)) / size >= ALONG


def _same_road(store, line, piece) -> bool:
    """Both share a road number, or one has neither number nor name: in the data the two carriageways of a road often differ in this,
    such as NH49 and NH49;220. A road with another number or a name of its own is a way round, even where it runs alongside."""
    middle = piece.interpolate(0.5, normalized=True)
    beside = line.interpolate(line.project(middle))
    found = [_road_at(store, *_TO_WGS.transform(p.x, p.y)) for p in (middle, beside)]
    if None in found:
        return True
    (a, name, _), (b, other, _) = found
    if a and b:
        return bool(_numbers(a) & _numbers(b))
    return name == other or not (a or name) or not (b or other)


def _numbers(road: str) -> set[str]:
    """Every number of a road that carries several, such as NH334B;709B."""
    return {part.strip() for part in road.removeprefix("NH").split(";")}


def restricted(network: Network, affected: Affected, factor: float | None) -> Network:
    """A copy without the affected edges (``factor`` None), or with their speed multiplied by ``factor``."""
    graph = network.graph
    pairs = np.array(sorted(affected.all), dtype=np.int64)
    n = graph.nh_graph.shape[0]
    rows = np.repeat(np.arange(n, dtype=np.int64), np.diff(graph.nh_graph.indptr))
    columns = graph.nh_graph.indices.astype(np.int64)
    touched = np.isin(np.minimum(rows, columns) * n + np.maximum(rows, columns), pairs[:, 0] * n + pairs[:, 1])
    bridge_rows = np.repeat(np.arange(n, dtype=np.int64), np.diff(graph.nh_bridge_mask.indptr))
    bridge_columns = graph.nh_bridge_mask.indices.astype(np.int64)
    time, dist = np.array(graph.nh_graph.data), np.array(graph.nh_distance_graph.data)
    if factor is None:
        keep = ~touched
        gone = np.isin(np.minimum(bridge_rows, bridge_columns) * n + np.maximum(bridge_rows, bridge_columns), pairs[:, 0] * n + pairs[:, 1])
        times, distances = (csr_matrix((d[keep], (rows[keep], columns[keep])), shape=(n, n)) for d in (time, dist))
        bridges = csr_matrix((np.array(graph.nh_bridge_mask.data)[~gone], (bridge_rows[~gone], bridge_columns[~gone])), shape=(n, n))
        labels = connected_components(times, directed=False)[1]
    else:
        time[touched] /= factor
        times = csr_matrix((time, graph.nh_graph.indices, graph.nh_graph.indptr), shape=(n, n))
        distances, bridges, labels = graph.nh_distance_graph, graph.nh_bridge_mask, graph.nh_comp_labels
    digest = hashlib.sha256(network.fingerprint.encode() + pairs.tobytes() + repr(factor).encode()).hexdigest()
    return Network(SimpleNamespace(nh_graph=times, nh_distance_graph=distances, nh_bridge_mask=bridges, nh_comp_labels=labels,
                                   nh_node_xy=graph.nh_node_xy, nh_tree=graph.nh_tree), digest)


# --------------------------------------------------------------------------- #
# A proposed expressway
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Proposal:
    """The base network plus one hypothetical road that can be entered at its interchanges only."""
    network: Network
    interchanges: tuple[dict[str, Any], ...]
    link_edges: frozenset[Edge]
    km: float
    base_nodes: int
    _xy: Any = field(repr=False, default=None)

    def entries(self, base: Network, point: Point) -> tuple[Entry, ...]:
        """The place's usual entry points, plus an interchange where one is about as near.

        Nothing is taken away, so a new road can never make a trip slower by moving where it joins the network.
        """
        from scripts.analyze import highway_pair_kernel as kernel
        from scripts.clean.graph_builder import geodesic_m

        usual = base.entries(point)
        metres = geodesic_m(self._xy, projected(point))
        reach = min(kernel.MAX_FEEDER_DISTANCE_M, min([m for m, _ in usual] or [np.inf]) + kernel.CANDIDATE_WINDOW_EXTRA_M)
        if not usual:
            reach = kernel.MAX_FEEDER_DISTANCE_M
        return (*usual, *((float(m), self.base_nodes + i) for i, m in enumerate(metres) if m <= reach))

    def without_road(self) -> Network:
        """The same network with its interchanges, which are also ways onto the old roads, but without the new road between them."""
        return restricted(self.network, Affected(self.link_edges, frozenset(), frozenset()), None)

    def km_on_link(self, nodes: tuple[int, ...]) -> float:
        """Kilometres of a route on the proposed road."""
        return float(sum(self.network.graph.nh_distance_graph[u, v] for u, v in zip(nodes, nodes[1:]) if edge(u, v) in self.link_edges))


def with_expressway(network: Network, alignment: list[Point], interchanges: list[Point], speed_kmh: float) -> Proposal:
    """Add the alignment as edges between interchanges; roads it merely crosses gain no connection."""
    from scripts.clean.graph_builder import GEOD

    graph = network.graph
    longitudes, latitudes = [p[1] for p in alignment], [p[0] for p in alignment]
    legs = np.asarray(GEOD.inv(longitudes[:-1], latitudes[:-1], longitudes[1:], latitudes[1:])[2]) / 1000.0
    if not (legs > 0).any():
        raise ToolInputError("alignment: the points are all the same place")
    line = shapely.LineString([projected(p) for p in alignment])
    xy = np.array([projected(p) for p in interchanges])
    roads = _Roads(graph)
    if not roads.u.size:
        raise ToolInputError("interchanges: the network has no mapped road")
    along, joins = [], []
    for number, here in enumerate(xy, start=1):
        spot = shapely.Point(here)
        if line.distance(spot) > 200.0:
            raise ToolInputError(f"interchanges: interchange {number} is {line.distance(spot) / 1000:.1f} km off the alignment. Place it on the line.")
        found, share, away = roads.near(here)
        gap = float(away[0])
        if gap > INTERCHANGE_LINK_KM:
            raise ToolInputError(f"interchanges: interchange {number} is {gap:.1f} km from the nearest mapped highway; the limit is "
                                 f"{INTERCHANGE_LINK_KM:g} km. Move it to a highway, or it would connect to nothing.")
        along.append(_km_along(line, legs, spot))
        joins.append((int(roads.u[found[0]]), int(roads.v[found[0]]), float(share[0]), max(gap, 0.001)))
    order = np.argsort(along, kind="stable")
    n = graph.nh_graph.shape[0]
    nodes, pieces, spots = _junctions(graph, [join[:3] for join in joins], n + len(xy))
    new_edges, link = list(pieces), set()
    for a, b in zip(order.tolist(), order[1:].tolist()):
        km = along[b] - along[a]
        if km < 0.05:
            raise ToolInputError("interchanges: two interchanges are at the same place on the alignment")
        new_edges.append((n + a, n + b, km, km / speed_kmh))
        link.add(edge(n + a, n + b))
    for i, (node, join) in enumerate(zip(nodes, joins)):
        new_edges.append((node, n + i, join[3], join[3] / LINK_SPEED_KMH))
    size = n + len(xy) + len(spots)
    u, v, km, hours = (np.array(column) for column in zip(*new_edges))

    def extended(matrix, values) -> csr_matrix:
        old = coo_matrix(matrix)
        return csr_matrix((np.concatenate([old.data, values, values]),
                           (np.concatenate([old.row, u, v]), np.concatenate([old.col, v, u]))), shape=(size, size))

    times, distances = extended(graph.nh_graph, hours), extended(graph.nh_distance_graph, km)
    mask = coo_matrix(graph.nh_bridge_mask)
    bridges = csr_matrix((mask.data, (mask.row, mask.col)), shape=(size, size))
    parts = repr((alignment, interchanges, speed_kmh)).encode()
    edited = SimpleNamespace(nh_graph=times, nh_distance_graph=distances, nh_bridge_mask=bridges,
                             nh_comp_labels=connected_components(times, directed=False)[1],
                             nh_node_xy=np.vstack([np.asarray(graph.nh_node_xy), xy, *spots]), nh_tree=graph.nh_tree)
    return Proposal(
        Network(edited, hashlib.sha256(network.fingerprint.encode() + parts).hexdigest()),
        tuple({"number": i + 1, "latitude": interchanges[i][0], "longitude": interchanges[i][1], "km_along": along[i],
               "km_to_highway": joins[i][3]} for i in order.tolist()),
        frozenset(link), float(along[order[-1]] - along[order[0]]), n, xy)


def _junctions(graph, joins: list[tuple[int, int, float]], first: int) -> tuple[list[int], list[tuple[int, int, float, float]], list[np.ndarray]]:
    """The node where each interchange meets the old road, given as (u, v, how far along). Where that is the middle of a long
    stretch, a new node there and the pieces of road to it: (from, to, km, hours). The old stretch stays, and is as long as its pieces."""
    xy = np.asarray(graph.nh_node_xy)
    nodes, spots, cuts = [], [], {}
    for u, v, share in joins:
        km = float(graph.nh_distance_graph[u, v])
        own = cuts.setdefault((u, v), {0.0: u, 1.0: v})
        nearest = min(own, key=lambda at: abs(at - share))
        if abs(nearest - share) * km <= AT_NODE_KM:
            nodes.append(own[nearest])
            continue
        own[share] = first + len(spots)
        nodes.append(own[share])
        spots.append(xy[u] + share * (xy[v] - xy[u]))
    pieces = []
    for (u, v), own in cuts.items():
        km, hours, stops = float(graph.nh_distance_graph[u, v]), float(graph.nh_graph[u, v]), sorted(own)
        if len(stops) > 2:
            pieces += [(own[a], own[b], km * (b - a), hours * (b - a)) for a, b in zip(stops, stops[1:])]
    return nodes, pieces, spots


def _km_along(line, legs: np.ndarray, spot) -> float:
    """Geodesic km from the start of the alignment to the point on it nearest to ``spot``."""
    coordinates = shapely.get_coordinates(line)
    lengths = np.hypot(*np.diff(coordinates, axis=0).T)
    at, before = float(line.project(spot)), 0.0
    for km, metres in zip(legs, lengths):
        if at <= metres or metres == 0 and at == 0:
            return before + (km * at / metres if metres else 0.0)
        at -= metres
        before += float(km)
    return before


# --------------------------------------------------------------------------- #
# Listing road sections to choose from
# --------------------------------------------------------------------------- #

MIN_SECTION_KM = 0.05


def road_sections(request: RoadSectionsRequest | dict[str, Any], store=None) -> dict[str, Any]:
    """Mapped road sections around a place, or along the modelled route between two, with the network they belong to."""
    from server.dependencies import get_data_store

    request, store = validated(RoadSectionsRequest, request), store or get_data_store()
    network = travel.capture(store)
    if request.near is not None:
        place = places.resolve_rows(store, [("near", request.near)])[0]
        near = sections_near(network.graph, (place.latitude, place.longitude), request.radius_km)
        about = {"near": place.canonical_name}
    else:
        a, b = places.resolve_rows(store, [("origin", request.origin), ("destination", request.destination)])
        path: list[np.ndarray] = []
        route = travel.routes(network, [(a.latitude, a.longitude)], [(b.latitude, b.longitude)], visit=lambda _, nodes: path.append(nodes))[0, 0]
        near = [(s, None) for s in sections_on_path(network.graph, tuple(path[0].tolist()))] if path else []
        about = {"origin": a.canonical_name, "destination": b.canonical_name, "route_km": route.km, "route_hours_light_vehicle": route.hours(VehicleType.LMV),
                 "note": route.reason}
    kept = [(s, km) for s, km in near if _km_of(network.graph, s) >= MIN_SECTION_KM]
    shown = [{**describe(store, network.graph, s), **({} if km is None else {"km_away": km})} for s, km in kept[:request.limit]]
    return {**about, "graph_fingerprint": network.fingerprint, "sections": shown, "sections_found": len(kept),
            "note_on_selection": "A closure also covers the other carriageway and the assumed links beside a section. Another road beside it stays open."}
