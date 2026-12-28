"""Pure bounded highway pair calculations over an already captured graph.

The caller supplies a published GraphSnapshot or validated raw nh_* fields and
keeps that capture coherent for the call. No source/config/store/cache loading,
graph publication, vehicle adjustment, feeder time, rounding or producer I/O.
"""
from dataclasses import dataclass
from itertools import pairwise

import numpy as np
from scipy.sparse.csgraph import dijkstra

from scripts.errors import DataIntegrityError

MAX_FEEDER_DISTANCE_M = 150000.0
MAX_SOURCE_CHUNK = 32
CANDIDATE_K = 4
CANDIDATE_MIN_SEP_M = 3000.0
CANDIDATE_WINDOW_EXTRA_M = 15000.0


def candidates_per_component(
    distances,
    indices,
    comp_labels,
    node_xy,
    *,
    k: int = CANDIDATE_K,
    min_sep_m: float = CANDIDATE_MIN_SEP_M,
    window_extra_m: float = CANDIDATE_WINDOW_EXTRA_M,
    max_distance_m: float = MAX_FEEDER_DISTANCE_M,
) -> dict[int, list[tuple[float, int]]]:
    """Return {component: [(metres, node ID), ...]} of up to k spatially separated candidates.

    Always includes the geodesically nearest node per component first, then adds up to
    k-1 additional nodes within min(max_distance_m, nearest_m + window_extra_m) that are
    at least min_sep_m (projected metres) from every already-chosen candidate on that
    component. Deterministic tie-breaking by (distance, node ID).
    """
    n_nodes = len(comp_labels)
    dist_arr = np.asarray(distances, dtype=float)
    raw_idx = np.asarray(indices)
    if dist_arr.size == 0 or raw_idx.size == 0:
        return {}
    m = min(dist_arr.size, raw_idx.size)
    dist_arr = dist_arr[:m]
    raw_idx = raw_idx[:m]
    valid = np.isfinite(dist_arr) & (dist_arr >= 0.0) & (dist_arr <= max_distance_m)
    if not valid.any():
        return {}
    dist_arr = dist_arr[valid]
    raw_idx = raw_idx[valid]
    if raw_idx.dtype == np.bool_ or not np.issubdtype(raw_idx.dtype, np.integer):
        idx_arr = np.array([_node_id(v, n_nodes) for v in raw_idx], dtype=np.int64)
    else:
        idx_arr = raw_idx.astype(np.int64, copy=False)
        if idx_arr.min() < 0 or idx_arr.max() >= n_nodes:
            raise DataIntegrityError("Invalid highway node index")

    labels = comp_labels[idx_arr]
    order = np.lexsort((idx_arr, dist_arr, labels))
    idx_arr = idx_arr[order]
    dist_arr = dist_arr[order]
    labels = labels[order]

    starts = np.flatnonzero(np.r_[True, labels[1:] != labels[:-1]])
    ends = np.r_[starts[1:], len(labels)]
    selected: dict[int, list[tuple[float, int]]] = {}
    min_sep_sq = float(min_sep_m) ** 2
    for s, e in zip(starts, ends):
        comp = int(labels[s])
        n0 = int(idx_arr[s])
        d0 = float(dist_arr[s])
        chosen = [(d0, n0)]
        if k > 1 and e - s > 1:
            limit_m = min(max_distance_m, d0 + window_extra_m)
            hi = s + int(np.searchsorted(dist_arr[s:e], limit_m, side="right"))
            chosen_xy = [node_xy[n0]]
            for pos in range(s + 1, hi):
                nid = int(idx_arr[pos])
                pt = node_xy[nid]
                if all(float((pt[0] - c[0]) ** 2 + (pt[1] - c[1]) ** 2) >= min_sep_sq for c in chosen_xy):
                    chosen.append((float(dist_arr[pos]), nid))
                    chosen_xy.append(pt)
                    if len(chosen) >= k:
                        break
        selected[comp] = chosen
    return selected


def candidates_for_point(
    point,
    graph,
    *,
    k: int = CANDIDATE_K,
    min_sep_m: float = CANDIDATE_MIN_SEP_M,
    window_extra_m: float = CANDIDATE_WINDOW_EXTRA_M,
    max_distance_m: float = MAX_FEEDER_DISTANCE_M,
) -> dict[int, list[tuple[float, int]]]:
    """Projected-prefiltered equivalent of radius_candidates + candidates_per_component.

    Uses EPSG:7755 projected bounds (SCALE_MARGIN) per component to prune nodes outside
    min(max_distance_m, nearest_m + window_extra_m) before evaluating WGS84 geodesics,
    producing identical results ~20x faster on national-scale graphs.
    """
    from scripts.clean.graph_builder import SCALE_MARGIN, geodesic_m

    if not np.isfinite(point).all():
        return {}
    idx = np.asarray(graph.nh_tree.query_ball_point(point, max_distance_m * SCALE_MARGIN), dtype=np.int64)
    if idx.size == 0:
        return {}
    xy = graph.nh_node_xy[idx]
    proj = np.hypot(xy[:, 0] - point[0], xy[:, 1] - point[1])
    labels = graph.nh_comp_labels[idx]
    if bool((labels == labels[0]).all()):
        cutoff = min(max_distance_m, float(proj.min()) * SCALE_MARGIN + window_extra_m) * SCALE_MARGIN + 1.0
        cand_idx = idx[proj <= cutoff]
    else:
        order = np.argsort(labels, kind="mergesort")
        idx_s, proj_s, lab_s = idx[order], proj[order], labels[order]
        starts = np.flatnonzero(np.r_[True, lab_s[1:] != lab_s[:-1]])
        ends = np.r_[starts[1:], len(lab_s)]
        chunks = []
        for s, e in zip(starts, ends):
            p_sub = proj_s[s:e]
            cutoff = min(max_distance_m, float(p_sub.min()) * SCALE_MARGIN + window_extra_m) * SCALE_MARGIN + 1.0
            chunks.append(idx_s[s:e][p_sub <= cutoff])
        cand_idx = np.concatenate(chunks) if chunks else np.array([], dtype=np.int64)
    if cand_idx.size == 0:
        return {}
    distances = geodesic_m(graph.nh_node_xy[cand_idx], point)
    return candidates_per_component(
        distances,
        cand_idx,
        graph.nh_comp_labels,
        graph.nh_node_xy,
        k=k,
        min_sep_m=min_sep_m,
        window_extra_m=window_extra_m,
        max_distance_m=max_distance_m,
    )


def _node_id(value, size, message="Invalid highway node index"):
    if (isinstance(value, (bool, np.bool_))
            or not isinstance(value, (int, np.integer)) or not 0 <= value < size):
        raise DataIntegrityError(message)
    return int(value)


def radius_candidates(point, graph, *, max_distance_m=MAX_FEEDER_DISTANCE_M):
    """Return (node IDs, WGS84 geodesic metre distances) for all nodes in the radius.

    point is an EPSG:7755 two-vector; graph supplies nh_tree and nh_node_xy.
    The tree collects nodes within SCALE_MARGIN x the radius in projected metres;
    those within the inclusive geodesic radius (default 150000 m) are kept, in
    the tree's order, as in live routing; selection resolves ties separately.
    """
    from scripts.clean.graph_builder import SCALE_MARGIN, geodesic_m

    idx = np.asarray(graph.nh_tree.query_ball_point(point, max_distance_m * SCALE_MARGIN), dtype=int)
    distances = geodesic_m(graph.nh_node_xy[idx], point) if len(idx) else np.array([], dtype=float)
    keep = distances <= max_distance_m
    return idx[keep], distances[keep]


def nearest_node_distance_m(point, graph):
    """WGS84 geodesic metres from an EPSG:7755 point to its geodesically nearest node.

    The projected nearest node bounds the search: every node within SCALE_MARGIN
    x its projected distance is measured on the ellipsoid.
    """
    from scripts.clean.graph_builder import SCALE_MARGIN, geodesic_m

    nearest = float(graph.nh_tree.query(point)[0])
    idx = np.asarray(graph.nh_tree.query_ball_point(point, nearest * SCALE_MARGIN), dtype=int)
    return float(geodesic_m(graph.nh_node_xy[idx], point).min())


def nearest_per_component(distances, indices, comp_labels, *,
                          max_distance_m=MAX_FEEDER_DISTANCE_M):
    """Return {component: (metres, node ID)} after inclusive threshold filtering.

    Parallel distance/ID iterables follow the live zip behavior. Nonfinite,
    negative or over-threshold distances are excluded BEFORE choosing a minimum.
    Equal distances prefer the smaller node ID; sparse labels use dicts, never
    allocation proportional to the maximum label. IDs must be integers, not
    bools or numeric strings. No component-size or mainland preference.
    """
    best = {}
    for distance, idx in zip(distances, indices):
        if not np.isfinite(distance) or not 0 <= distance <= max_distance_m:
            continue
        idx = _node_id(idx, len(comp_labels))
        comp = int(comp_labels[idx])
        value = (float(distance), idx)
        if comp not in best or value < best[comp]:
            best[comp] = value
    return best


MIN_SUPPORTED_COMPONENT_NODES = 1000


def component_sizes(comp_labels):
    """Node count per component label as plain ints; labels may be sparse."""
    values, counts = np.unique(comp_labels, return_counts=True)
    return {int(value): int(count) for value, count in zip(values, counts)}


def nearest_supported(distances, indices, comp_labels, sizes, *,
                      min_nodes=None,
                      max_distance_m=MAX_FEEDER_DISTANCE_M):
    """Return (metres, node ID, component size) of the closest supported-component node, or None.

    Single-source analogue of closest-compatible snapping: the candidate set is
    nearest_per_component (same threshold filter and node-ID ties) restricted to
    components of at least min_nodes nodes, so a hub is never snapped to a tiny
    disconnected fragment when a supported component lies within the limit.
    Ties across components prefer the smaller node ID, then the smaller label.
    """
    min_nodes = MIN_SUPPORTED_COMPONENT_NODES if min_nodes is None else min_nodes
    per_component = nearest_per_component(distances, indices, comp_labels, max_distance_m=max_distance_m)
    supported = [(distance, node, comp) for comp, (distance, node) in per_component.items()
                 if sizes[comp] >= min_nodes]
    if not supported:
        return None
    distance, node, comp = min(supported, key=lambda item: (item[0], item[1], item[2]))
    return distance, node, sizes[comp]


def select_compatible_pair(dists_orig, idxs_orig, dists_dest, idxs_dest, comp_labels, *,
                           max_distance_m=MAX_FEEDER_DISTANCE_M):
    """Return (u, v, origin metres, destination metres, label), or None.

    Both endpoints must have a threshold-valid node on the same component.
    Selection minimizes (sum of feeders, origin ID, destination ID, label).
    This is closest-compatible snapping, NOT global door-to-door optimization.
    None is valid no-compatible-pair unreachability, handled by the caller.
    """
    o = nearest_per_component(dists_orig, idxs_orig, comp_labels, max_distance_m=max_distance_m)
    d = nearest_per_component(dists_dest, idxs_dest, comp_labels, max_distance_m=max_distance_m)
    common = o.keys() & d.keys()
    if not common:
        return None
    comp = min(common, key=lambda c: (o[c][0] + d[c][0], o[c][1], d[c][1], c))
    return o[comp][1], d[comp][1], o[comp][0], d[comp][0], comp


def reconstruct_path(orig_node_idx, dest_node_idx, predecessors):
    """Return one scalar time-Dijkstra predecessor path as a list of node IDs.

    predecessors is the row for orig_node_idx, with SciPy's -9999 sentinel.
    Broken/cyclic/out-of-range/noninteger chains raise the existing domain error;
    no per-node chain cache is constructed. Same-snap returns the checked node.
    """
    message = "Invalid predecessor index during shortest path reconstruction"
    orig_node_idx = _node_id(orig_node_idx, len(predecessors), message)
    dest_node_idx = _node_id(dest_node_idx, len(predecessors), message)
    path, visited = [], set()
    curr = dest_node_idx
    while curr != -9999:
        curr = _node_id(curr, len(predecessors), message)
        if curr in visited:
            break
        visited.add(curr)
        path.append(curr)
        if curr == orig_node_idx:
            return path[::-1]
        curr = predecessors[curr]
    raise DataIntegrityError("Predecessor chain broken during shortest path reconstruction")


def analyze_path_edges(path_nodes, graph):
    """Return (network km, bridge count, bridge km, maximum bridge metres).

    Sum distance metadata on the supplied time-predecessor path, not a second
    shortest-distance path. A singleton has zero metrics. Coherence was validated
    at capture; defensive checks reject corrupt traversed distance/bridge values.
    """
    from scripts.clean.graph_builder import BRIDGE_MAX_METERS, SCALE_MARGIN

    if len(path_nodes) < 2:
        return 0.0, 0, 0.0, 0.0
    # Bridges are chosen within 350 projected metres; their geodesic length is at most SCALE_MARGIN longer.
    bridge_limit_m = BRIDGE_MAX_METERS * SCALE_MARGIN + 1e-6
    n = graph.nh_distance_graph.shape[0]
    if hasattr(graph.nh_distance_graph, "indptr") and hasattr(graph.nh_bridge_mask, "indptr"):
        arr = np.asarray(path_nodes)
        if arr.dtype == np.bool_ or not np.issubdtype(arr.dtype, np.integer):
            arr = np.array([_node_id(x, n) for x in path_nodes], dtype=np.int64)
        else:
            arr = arr.astype(np.int64, copy=False)
            if arr.min() < 0 or arr.max() >= n:
                raise DataIntegrityError("Invalid highway node index")
        u_arr = arr[:-1]
        v_arr = arr[1:]
        kms = np.asarray(graph.nh_distance_graph[u_arr, v_arr], dtype=float).ravel()
        if not np.isfinite(kms).all() or (kms <= 0).any():
            raise DataIntegrityError("Invalid highway edge distance metadata")
        bridges = np.asarray(graph.nh_bridge_mask[u_arr, v_arr], dtype=float).ravel()
        if (not np.isfinite(bridges).all()
                or not np.isin(bridges, (0.0, 1.0)).all()
                or ((bridges == 1.0) & (kms * 1000.0 > bridge_limit_m)).any()):
            raise DataIntegrityError("Invalid highway edge distance/bridge metadata")
        total = float(kms.sum())
        mask = bridges == 1.0
        count = int(mask.sum())
        if count:
            b_kms = kms[mask]
            b_sum = float(b_kms.sum())
            b_max = float(b_kms.max()) * 1000.0
        else:
            b_sum, b_max = 0.0, 0.0
        if not np.isfinite([total, b_sum, b_max]).all():
            raise DataIntegrityError("Invalid highway edge distance metadata")
        return total, count, b_sum, b_max

    total, count, bridges, maximum = 0.0, 0, 0.0, 0.0
    for u, v in pairwise(path_nodes):
        u = _node_id(u, n)
        v = _node_id(v, n)
        km = float(graph.nh_distance_graph[u, v])
        if not np.isfinite(km) or km <= 0:
            raise DataIntegrityError("Invalid highway edge distance metadata")
        total += km
        bridge = graph.nh_bridge_mask[u, v]
        if (not np.isfinite(bridge) or bridge not in (0, 1)
                or (bridge and km * 1000 > bridge_limit_m)):
            raise DataIntegrityError("Invalid highway edge distance/bridge metadata")
        if bridge:
            count += 1
            bridges += km
            maximum = max(maximum, km * 1000)
    if not np.isfinite([total, bridges, maximum]).all():
        raise DataIntegrityError("Invalid highway edge distance metadata")
    return total, count, bridges, maximum


@dataclass(frozen=True)
class PairNetworkMetrics:
    """Unrounded network-only values; no paths, feeders or vehicle adjustments."""

    network_time_hours: float
    network_distance_km: float
    synthetic_bridge_count: int
    synthetic_bridge_distance_km: float
    maximum_synthetic_bridge_m: float


def pair_network_metrics(graph, pairs, *, chunk_size=MAX_SOURCE_CHUNK):
    """Return a list of PairNetworkMetrics | None in input pair order.

    graph is an already validated coherent nh_* capture (snapshot or raw fixture),
    never a default datastore. pairs is an iterable of integer (u, v) node IDs,
    usually produced by select_compatible_pair. Repetitions are preserved. Cross-
    component pairs yield None: the caller handles valid unreachability. Same-
    snap pairs yield zero without Dijkstra. Invalid IDs (including bool/string),
    same-component unreachable nodes, broken predecessor chains or corrupt
    traversed metadata fail as DataIntegrityError, not missing-route nulls.

    Group requests by source; run UNDIRECTED TIME Dijkstra in source chunks of
    1..32. Distances and bridge metrics come from each target's SAME predecessor
    path. No distance Dijkstra, all-origins x all-nodes allocation or cached
    per-node path chains. Working space is O(chunk_size * nodes + pairs + one
    path); buffers are released before the next chunk. Only pair scalar outputs
    are retained. The caller adds feeders/vehicle factors and published rounding.
    """
    if (isinstance(chunk_size, (bool, np.bool_))
            or not isinstance(chunk_size, (int, np.integer))
            or not 1 <= chunk_size <= MAX_SOURCE_CHUNK):
        raise ValueError("chunk_size must be an integer from 1 to 32")
    outputs, grouped = [], {}
    n = graph.nh_graph.shape[0]
    for u, v in pairs:
        u, v = _node_id(u, n), _node_id(v, n)
        slot = len(outputs)
        outputs.append(None)
        if graph.nh_comp_labels[u] != graph.nh_comp_labels[v]:
            continue
        if u == v:
            outputs[slot] = PairNetworkMetrics(0.0, 0.0, 0, 0.0, 0.0)
        else:
            grouped.setdefault(u, []).append((slot, v))
    sources = list(grouped)
    for offset in range(0, len(sources), chunk_size):
        chunk = sources[offset:offset + chunk_size]
        hours, predecessors = dijkstra(graph.nh_graph, directed=False, indices=chunk,
                                       return_predecessors=True)
        for row, u in enumerate(chunk):
            for slot, v in grouped[u]:
                raw_hours = float(hours[row, v])
                if not np.isfinite(raw_hours):
                    raise DataIntegrityError("Same-component destination is unreachable on the highway graph")
                if raw_hours < 0:
                    raise DataIntegrityError("Invalid highway graph metadata")
                nodes = reconstruct_path(u, v, predecessors[row])
                km, count, bridges, maximum = analyze_path_edges(nodes, graph)
                outputs[slot] = PairNetworkMetrics(raw_hours, km, count, bridges, maximum)
                del nodes
        del hours, predecessors
    return outputs
