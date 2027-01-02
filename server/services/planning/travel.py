"""Travel times between many places in bounded batches, chosen exactly as a single highway route is.

Each place gets the entry points a single route would give it (up to four per network piece). The highway search then
runs from the side with fewer entry points, at most 32 at a time, and the entry pair with the least total time wins.
Only routes between public district representatives are reusable across studies. Private coordinates and
entry points belong to one network capture and never enter the shared caches.
"""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
import hashlib
import math
import threading
from typing import Any

import numpy as np
import pyproj
from scipy.sparse.csgraph import dijkstra

from scripts.analyze import highway_pair_kernel as kernel
from server.models.phase1 import VehicleType
from server.services.exceptions import DataIntegrityError
from server.services.graph_snapshot import graph_for_request
from server.services.planning.contract import Progress
from server.services.routing_service import ACCESS_SPEED_KMH, MAX_FEEDER_SNAP_KM, VEHICLE_SPEED_FACTORS, route_tier

Point = tuple[float, float]          # latitude, longitude
Ends = tuple[Point, Point]           # origin, destination
Entry = tuple[float, int]            # metres to the node, node ID
Doors = tuple[tuple[Entry, ...], tuple[Entry, ...]]   # where a trip may enter and leave the network
MAX_CACHED = 20_000
FAR_FEEDER_KM = 25.0


@dataclass(frozen=True)
class Route:
    """One pair. Hours are for a light vehicle; ``hours`` scales them for a vehicle class as single routes do."""
    status: str                       # reachable | disconnected | unknown
    reason: str | None = None
    network_hours: float = 0.0
    network_km: float = 0.0
    origin_feeder_m: float = 0.0
    destination_feeder_m: float = 0.0
    bridge_count: int = 0
    max_bridge_m: float = 0.0
    entry: int = -1
    exit: int = -1
    same_place: bool = False

    @property
    def reachable(self) -> bool:
        return self.status == "reachable"

    @property
    def origin_feeder_km(self) -> float:
        return self.origin_feeder_m / 1000.0

    @property
    def destination_feeder_km(self) -> float:
        return self.destination_feeder_m / 1000.0

    @property
    def doors(self) -> Doors:
        """The entry and exit this route used, to ask for the same trip on a changed network."""
        return ((self.origin_feeder_m, self.entry),), ((self.destination_feeder_m, self.exit),)

    @property
    def km(self) -> float | None:
        if not self.reachable:
            return None
        return 0.0 if self.same_place else self.network_km + self.origin_feeder_km + self.destination_feeder_km

    def hours(self, vehicle: VehicleType) -> float | None:
        if not self.reachable:
            return None
        factor = VEHICLE_SPEED_FACTORS[VehicleType(vehicle)]
        feeder = self.origin_feeder_km + self.destination_feeder_km
        return 0.0 if self.same_place else self.network_hours / factor + feeder / (ACCESS_SPEED_KMH * factor)

    @property
    def quality(self) -> str | None:
        if not self.reachable:
            return None
        return route_tier(self.origin_feeder_km, self.destination_feeder_km, self.bridge_count, self.max_bridge_m,
                          no_network_leg=not self.same_place and self.entry == self.exit)

    def caveats(self) -> list[str]:
        """Short reasons to check a route before relying on it."""
        if not self.reachable or self.same_place:
            return []
        out = []
        if self.entry == self.exit:
            out.append("both ends reach the highway at the same point, so this is straight-line access only")
        for end, km in (("origin", self.origin_feeder_km), ("destination", self.destination_feeder_km)):
            if km > FAR_FEEDER_KM:
                out.append(f"the {end} is {km:.0f} km from the highway in a straight line")
        if self.bridge_count:
            out.append(f"crosses {self.bridge_count} assumed junction link(s)")
        return out


@dataclass(frozen=True)
class Network:
    """A captured highway graph and the hash of its contents, which edge IDs and cached times are tied to."""
    graph: Any
    fingerprint: str
    _entries: dict[Point, tuple[Entry, ...]] = field(default_factory=dict, repr=False, compare=False)

    def entries(self, point: Point) -> tuple[Entry, ...]:
        """Where a place can enter this network. A new capture starts with no private points."""
        if point not in self._entries:
            by_piece = kernel.candidates_for_point(projected(point), self.graph, max_distance_m=MAX_FEEDER_SNAP_KM * 1000)
            self._entries[point] = tuple(entry for piece in sorted(by_piece) for entry in by_piece[piece])
        return self._entries[point]


_TO_PROJ = pyproj.Transformer.from_crs(4326, 7755, always_xy=True)
_FINGERPRINTS: OrderedDict[int, tuple[Any, str]] = OrderedDict()
_ROUTES: OrderedDict[tuple, Route] = OrderedDict()
_LOCK = threading.Lock()


def _keep(cache: OrderedDict, key: tuple, value: Any, limit: int = MAX_CACHED) -> None:
    """Add to a cache and drop its oldest entries over the limit. The caller holds the lock."""
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > limit:
        cache.popitem(last=False)


def clear_cache() -> None:
    """Forget cached public district times and graph fingerprints."""
    with _LOCK:
        for cache in (_ROUTES, _FINGERPRINTS):
            cache.clear()


def graph_fingerprint(graph) -> str:
    """SHA-256 over nodes, edges, times, distances and bridge marks: equal graphs give equal fingerprints."""
    digest = hashlib.sha256()
    for array in (graph.nh_node_xy, *(getattr(m, part) for m in (graph.nh_graph, graph.nh_distance_graph, graph.nh_bridge_mask)
                                      for part in ("indptr", "indices", "data"))):
        array = np.ascontiguousarray(array)
        digest.update(f"{array.dtype}{array.shape}".encode())
        digest.update(memoryview(array).cast("B") if array.size else b"")
    return digest.hexdigest()


def capture(store) -> Network:
    """The store's current graph; the fingerprint is computed once per loaded graph."""
    graph = graph_for_request(store)
    with _LOCK:
        known = _FINGERPRINTS.get(id(graph))
        if known is not None and known[0] is graph:
            return Network(graph, known[1])
    fingerprint = graph_fingerprint(graph)
    with _LOCK:
        _keep(_FINGERPRINTS, id(graph), (graph, fingerprint), 2)
    return Network(graph, fingerprint)


def loaded_fingerprint(store) -> str | None:
    """The fingerprint of the road graph in memory; None when it has not been loaded yet."""
    return capture(store).fingerprint if getattr(store, "nh_graph", None) is not None else None


def projected(point: Point) -> np.ndarray:
    return np.array(_TO_PROJ.transform(point[1], point[0]))


def routes(network: Network, origins: list[Point], destinations: list[Point], pairs: list[tuple[int, int]] | None = None, *,
           public_districts: bool = False, progress: Progress | None = None, stage: str = "Calculating travel times",
           doors: Callable[[Ends], Doors] | None = None,
           visit: Callable[[Ends, np.ndarray], None] | None = None) -> dict[tuple[int, int], Route]:
    """The fastest route of each (origin index, destination index) pair; all combinations when ``pairs`` is None.

    ``doors`` replaces the usual entry points of a trip and ``visit`` sees the node path of each new route once.
    Both are for scenarios and leave the cache alone.
    """
    progress = progress or Progress()
    if pairs is None:
        pairs = [(i, j) for i in range(len(origins)) for j in range(len(destinations))]
    keyed = public_districts and doors is None and visit is None
    out: dict[tuple[int, int], Route] = {}
    todo: dict[Ends, list[tuple[int, int]]] = {}
    with _LOCK:
        for i, j in pairs:
            ends = (tuple(origins[i]), tuple(destinations[j]))
            hit = _ROUTES.get((network.fingerprint, *ends)) if keyed else None
            if hit is not None:
                out[i, j] = hit
            else:
                todo.setdefault(ends, []).append((i, j))
    total, done = len(pairs), len(out)
    progress.step(stage, done, total)
    if not todo:
        return out
    if doors is None:
        usual = {p: network.entries(p) for p in {p for ends in todo for p in ends}}
        found = {ends: (usual[ends[0]], usual[ends[1]]) for ends in todo}
    else:
        found = {ends: doors(ends) for ends in todo}
    for batch in _batches(found):
        progress.step(stage, done, total)
        solved = _solve(network, batch, found, visit)
        with _LOCK:
            for ends, route in solved.items():
                for pair in todo[ends]:
                    out[pair] = route
                    done += 1
                if keyed and route.status != "unknown":
                    _keep(_ROUTES, (network.fingerprint, *ends), route)
    progress.step(stage, done, total)
    return out


@dataclass(frozen=True)
class _Batch:
    ends: list[Ends]
    from_origin: bool                 # whether the search starts at the origins or, on the same undirected graph, at the destinations


def _batches(found: dict[Ends, Doors]) -> list[_Batch]:
    """Group pairs by the place searched from, with at most 32 distinct start nodes in a batch."""
    starts = [len({node for doors in found.values() for _, node in doors[k]}) for k in (0, 1)]
    from_origin = starts[0] <= starts[1]
    side = 0 if from_origin else 1
    grouped: dict[Point, list[Ends]] = {}
    for ends in found:
        grouped.setdefault(ends[side], []).append(ends)
    out, current, nodes = [], [], set()
    for place in sorted(grouped):
        own = {node for ends in grouped[place] for _, node in found[ends][side]}
        if current and len(nodes | own) > kernel.MAX_SOURCE_CHUNK:
            out.append(_Batch(current, from_origin))
            current, nodes = [], set()
        current = [*current, *grouped[place]]
        nodes |= own
    if current:
        out.append(_Batch(current, from_origin))
    return out


def _solve(network: Network, batch: _Batch, found: dict[Ends, Doors], visit: Callable[[Ends, np.ndarray], None] | None) -> dict[Ends, Route]:
    graph, labels = network.graph, network.graph.nh_comp_labels
    best: dict[Ends, tuple] = {}
    options: dict[int, list[tuple]] = {}
    out: dict[Ends, Route] = {}
    for ends in batch.ends:
        entry, leave = found[ends]
        shared = [(om, u, dm, v) for om, u in entry for dm, v in leave if labels[u] == labels[v]]
        if not shared:
            lacking = [name for name, doors in (("origin", entry), ("destination", leave)) if not doors]
            out[ends] = Route("disconnected", f"no mapped highway within {MAX_FEEDER_SNAP_KM:.0f} km of the {' or the '.join(lacking)}"
                              if lacking else "the two ends are on road networks that do not meet")
            continue
        for option in shared:
            options.setdefault(option[1] if batch.from_origin else option[3], []).append((ends, option))
    sources = sorted(options)
    reached: dict[Ends, list[int]] = {}
    for offset in range(0, len(sources), kernel.MAX_SOURCE_CHUNK):
        chunk = sources[offset:offset + kernel.MAX_SOURCE_CHUNK]
        hours, before = dijkstra(graph.nh_graph, directed=False, indices=chunk, return_predecessors=True)
        improved: dict[Ends, tuple[int, int]] = {}
        for row, start in enumerate(chunk):
            for ends, (om, u, dm, v) in options[start]:
                net = float(hours[row, v if batch.from_origin else u])
                if not np.isfinite(net):
                    raise DataIntegrityError("Same-component destination is unreachable on the highway graph")
                key = (net + (om + dm) / (1000.0 * ACCESS_SPEED_KMH), om + dm, u, v, int(labels[u]))
                if ends not in best or key < best[ends][0]:
                    best[ends] = (key, net, om, dm, u, v)
                    improved[ends] = (row, start)
        for ends, (row, start) in improved.items():
            u, v = best[ends][4:]
            try:
                nodes = [u] if u == v else kernel.reconstruct_path(start, v if batch.from_origin else u, before[row])
                reached[ends] = nodes if batch.from_origin else nodes[::-1]
            except DataIntegrityError:
                reached[ends] = []
        del hours, before
    for ends, (_, net, om, dm, u, v) in best.items():
        try:
            if not reached[ends]:
                raise DataIntegrityError("no path")
            km, bridges, _, longest = kernel.analyze_path_edges(reached[ends], graph)
        except DataIntegrityError:
            out[ends] = Route("unknown", "the road data for this pair could not be read")
            continue
        # The batch may search from either end. Sum the chosen edges accurately so replaying
        # a saved plan from the other end cannot change a threshold or a tie by one bit.
        path = np.asarray(reached[ends], dtype=np.int64)
        if len(path) > 1:
            net = math.fsum(np.asarray(graph.nh_graph[path[:-1], path[1:]]).ravel())
        if visit is not None:
            visit(ends, path)
        out[ends] = Route("reachable", None, net, km, om, dm, bridges, longest, u, v, same_place=ends[0] == ends[1])
    return out

