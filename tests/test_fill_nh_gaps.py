"""Gap filling of the NH routing graph (scripts/fetch/fill_nh_gaps.py), on synthetic roads in Goa."""
from __future__ import annotations

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import LineString

pytest.importorskip("scipy")
import scripts.fetch.fill_nh_gaps as fill  # noqa: E402
from scripts.clean import graph_builder as gb  # noqa: E402
from scripts.clean.standardize import national_highways_only  # noqa: E402

LAT = 15.40
WEST_END, GAP_WEST, GAP_EAST, EAST_END = 73.80, 73.89, 73.90, 73.99  # ~1.07 km gap at 73.89-73.90


def nh_rows():
    """Two NH stretches with a ~1 km gap, joined only by a ~120 km loop to the north."""
    lines = [
        [(WEST_END, LAT), (73.85, LAT), (GAP_WEST, LAT)],
        [(GAP_EAST, LAT), (73.95, LAT), (EAST_END, LAT)],
        [(WEST_END, LAT), (WEST_END, 15.80), (EAST_END, 15.80), (EAST_END, LAT)],
    ]
    return gpd.GeoDataFrame({"nh": ["66", "66", "748"], "highway": ["trunk"] * 3},
                            geometry=[LineString(c) for c in lines], crs=4326)


def osm_ways(with_bridge: bool):
    """The same roads as OSM ways (shared node ids at junctions), optionally with the bridge."""
    node = {}

    def nid(lon, lat):
        return node.setdefault((lon, lat), len(node) + 1)

    ways = []
    for k, line in enumerate(nh_rows().geometry):
        ways.append((100 + k, ("trunk", None, "NH66"), [(nid(x, y), x, y) for x, y in line.coords]))
    if with_bridge:  # unreferenced bridge, mapped as a trunk slip road to check the class mapping
        pts = [(GAP_WEST, LAT), (73.895, 15.4005), (GAP_EAST, LAT)]
        ways.append((200, ("trunk_link", "New Zuari Bridge", None), [(nid(x, y), x, y) for x, y in pts]))
    else:  # only a long way round: 0.3 deg south and back
        pts = [(GAP_WEST, LAT), (GAP_WEST, 15.10), (GAP_EAST, 15.10), (GAP_EAST, LAT)]
        ways.append((300, ("secondary", "Long road", "SH1"), [(nid(x, y), x, y) for x, y in pts]))
    return ways


def links_for(with_bridge: bool):
    osm = fill.OsmRoads.from_ways(osm_ways(with_bridge))
    networks = {"local": osm, "major": osm.subset(fill.MAJOR_CLASSES)}
    links, _ = fill.find_links(nh_rows().to_crs(gb.PROJ_EPSG), networks, 1)
    return osm, links, networks


def test_road_class_maps_slip_roads():
    assert fill.road_class("trunk_link") == "trunk"
    assert fill.road_class("secondary") == "secondary"


def test_real_bridge_closes_the_gap():
    osm, links, networks = links_for(with_bridge=True)
    assert len(links) == 1
    link = links[0]
    assert 1.0 < link["straight_km"] < 1.2
    assert link["graph_km_before"] > 100
    assert link["link_km"] == pytest.approx(link["straight_km"], rel=0.05)
    features, rows, next_id = fill.link_features(links, next_id=10)
    assert next_id == 10 + len(features) and len(features) == 1
    props = features[0]["properties"]
    assert props == {"id": "10", "osm_id": 200, "name": "New Zuari Bridge", "ref": None, "nh": "",
                     "highway": "trunk", "gap_fill": True}
    assert rows[0]["osm_way_ids"] == "200" and rows[0]["road_classes"] == "trunk"
    assert rows[0]["kind"] == "local_link" and links[0]["tier"] == "local"

    # with the link the two stretches meet: the gap ends are about 1 km apart on the graph
    nh = gpd.GeoDataFrame.from_features([*nh_rows().iterfeatures(), *features], crs=4326)
    assert fill.find_links(nh.to_crs(gb.PROJ_EPSG), networks, 2)[0] == []


def test_a_long_way_round_is_not_a_link():
    _, links, _ = links_for(with_bridge=False)
    assert links == []


def test_national_highways_only_drops_links():
    gdf = gpd.GeoDataFrame({"nh": ["66", "", "48"], "gap_fill": [None, True, False]},
                           geometry=[LineString([(0, 0), (1, 1)])] * 3, crs=4326)
    assert list(national_highways_only(gdf).nh) == ["66", "48"]
    assert len(national_highways_only(gdf.drop(columns="gap_fill"))) == 3


def run_detour_audit(tmp_path, review_rows):
    """audit_route_detours on a two-district summary; returns its check results."""
    import pandas as pd
    from scripts.audit import audit_all as audit

    source, artifacts = tmp_path / "data", tmp_path / "data" / "analysis"
    artifacts.mkdir(parents=True)
    pd.DataFrame({"state": ["Goa", "Kerala"], "district": ["NORTH GOA", "KOTTAYAM"],
                  "port_straight_km": [22.0, 60.0], "port_road_distance_km": [546.0, 150.0],
                  "icd_straight_km": [10.0, 50.0], "icd_road_distance_km": [12.0, 400.0]}
                 ).to_csv(artifacts / "nh_district_travel_time_summary.csv", index=False)
    if review_rows is not None:
        (tmp_path / "docs" / "review").mkdir(parents=True)
        pd.DataFrame(review_rows, columns=["state", "district", "facility", "reason"]).to_csv(
            tmp_path / "docs" / "review" / "nh_long_detours.csv", index=False)
    results = []
    token = audit._RESULT_SINK.set(results)
    try:
        audit.audit_route_detours(artifacts, source)
    finally:
        audit._RESULT_SINK.reset(token)
    return {r["check"].split(" (")[0]: r["status"] for r in results}


def test_long_detours_follow_the_caveat_rule():
    import pandas as pd
    from scripts.audit.audit_all import long_detours

    summary = pd.DataFrame({"state": ["Goa", "Goa", "Goa"], "district": ["A", "B", "C"],
                            "port_straight_km": [22.0, 22.0, 100.0], "port_road_distance_km": [546.0, 100.0, 310.0]})
    flagged = long_detours(summary)
    assert list(flagged.district) == ["A", "C"]  # B: 4.5x but only 78 km longer
    assert list(flagged.columns) == ["state", "district", "facility", "road_km", "straight_km"]


def test_detour_audit_requires_every_detour_reviewed(tmp_path):
    reviewed = [("Goa", "NORTH GOA", "port", "real: ..."), ("Kerala", "KOTTAYAM", "icd", "network: ...")]
    checks = run_detour_audit(tmp_path / "ok", reviewed)
    assert checks["long detours"] == "PASS" and checks["every reviewed detour has a reason"] == "PASS"
    assert checks["reviewed list has no resolved entries"] == "PASS"
    assert run_detour_audit(tmp_path / "missing", reviewed[:1])["long detours"] == "FAIL"
    stale = run_detour_audit(tmp_path / "stale", reviewed + [("Goa", "SOUTH GOA", "port", "real: ...")])
    assert stale["reviewed list has no resolved entries"] == "WARN"
    assert run_detour_audit(tmp_path / "noreason", [reviewed[0], reviewed[1][:3] + ("",)])[
        "every reviewed detour has a reason"] == "FAIL"
    assert run_detour_audit(tmp_path / "fixture", None) == {}  # no list in the tree: skipped


def test_missing_nh_stretch_adds_only_the_uncovered_part():
    # the layer has NH66 up to 73.90; OSM maps it on to 73.95 (a newer stretch), a state road, and a
    # second carriageway of the existing stretch 40 m away (not missing: left out)
    layer = gpd.GeoDataFrame({"nh": ["66"], "highway": ["trunk"]},
                             geometry=[LineString([(73.80, LAT), (73.90, LAT)])], crs=4326).to_crs(gb.PROJ_EPSG)
    pts = [(73.80, LAT), (73.85, LAT), (73.90, LAT), (73.95, LAT)]
    osm = fill.OsmRoads.from_ways([
        (500, ("trunk", None, "NH 66"), [(k + 1, x, y) for k, (x, y) in enumerate(pts)]),
        (600, ("secondary", None, "SH5"), [(10, 73.95, LAT), (11, 73.95, 15.50)]),
        (700, ("trunk", None, "NH66"), [(20, 73.81, LAT + 0.00036), (21, 73.89, LAT + 0.00036)]),
    ])
    features, rows, next_id = fill.missing_nh_stretches(layer, osm, next_id=7)
    assert len(features) == 1 and next_id == 8
    props, coords = features[0]["properties"], features[0]["geometry"]["coordinates"]
    assert props["osm_id"] == 500 and props["nh"] == "66" and props["gap_fill"] is True
    assert coords[-1] == [73.95, LAT]
    assert 73.899 < coords[0][0] < 73.90  # starts one sample inside the covered part, so it meets the layer
    assert rows[0]["kind"] == "nh_stretch" and 5.3 < rows[0]["link_km"] < 5.5


def test_major_tier_bridges_a_long_unreferenced_primary_road():
    # NH stretches 12 km apart (beyond the local tier's 5 km), joined by an unreferenced primary road;
    # a tertiary road would be shorter but only the major tier's classes count over that distance
    west, east = 73.70, 73.81
    nh = gpd.GeoDataFrame({"nh": ["13", "13", "15"], "highway": ["trunk"] * 3}, geometry=[
        LineString([(73.50, LAT), (west, LAT)]), LineString([(east, LAT), (74.0, LAT)]),
        LineString([(73.50, LAT), (73.50, 16.5), (74.0, 16.5), (74.0, LAT)])], crs=4326)
    node = {}
    nid = lambda x, y: node.setdefault((x, y), len(node) + 1)  # noqa: E731
    ways = [(100 + k, ("trunk", None, "NH13"), [(nid(x, y), x, y) for x, y in g.coords]) for k, g in enumerate(nh.geometry)]
    road = [(west, LAT), (73.755, LAT + 0.01), (east, LAT)]
    ways.append((900, ("primary", "Bhalukpong Road", None), [(nid(x, y), x, y) for x, y in road]))
    osm = fill.OsmRoads.from_ways(ways)
    links, _ = fill.find_links(nh.to_crs(gb.PROJ_EPSG), {"local": osm, "major": osm.subset(fill.MAJOR_CLASSES)}, 1)
    assert [link["tier"] for link in links] == ["major"]
    assert 11.5 < links[0]["straight_km"] < 12.5 and links[0]["link_km"] < 1.5 * links[0]["straight_km"] + 3
    features, rows, _ = fill.link_features(links, next_id=1)
    assert rows[0]["kind"] == "major_link" and features[0]["properties"]["osm_id"] == 900


def test_link_pieces_never_collapse_to_one_point():
    # a link whose two OSM nodes are within one 15 m graph cell yields no piece rather than a 1-point line
    osm = fill.OsmRoads.from_ways([(1, ("trunk", None, None), [(1, 73.9, LAT), (2, 73.90005, LAT)])])
    xy = np.array(fill.Transformer.from_crs(4326, gb.PROJ_EPSG, always_xy=True).transform(73.9, LAT))
    link = {"round": 1, "tier": "local", "osm": osm, "end_xy": xy, "target_xy": xy, "path": [0, 1],
            "straight_km": 0.0, "graph_km_before": float("inf"), "link_km": 0.005}
    features, rows, _ = fill.link_features([link], next_id=1)
    assert features == [] and len(rows) == 1


def test_corridor_shortcut_needs_no_loose_end():
    # a closed NH loop (no loose end anywhere); P and Q sit on opposite sides, 43 km apart in a straight
    # line but ~130 km apart on the loop; a state road (secondary, SH7) joins them directly
    loop = [(73.8, 15.0), (73.8, 15.4), (73.8, 15.8), (74.2, 15.8), (74.2, 15.4), (74.2, 15.0), (73.8, 15.0)]
    nh = gpd.GeoDataFrame({"nh": ["4"], "highway": ["trunk"]}, geometry=[LineString(loop)], crs=4326)
    node = {}
    nid = lambda x, y: node.setdefault((x, y), len(node) + 1)  # noqa: E731
    road = [(73.8, 15.4), (74.0, 15.42), (74.2, 15.4)]
    osm = fill.OsmRoads.from_ways([
        (1, ("trunk", None, "NH4"), [(nid(x, y), x, y) for x, y in loop]),
        (2, ("secondary", "Ponda Road", "SH7"), [(nid(x, y), x, y) for x, y in road]),
    ]).subset(fill.SHORTCUT_CLASSES)
    to7755 = fill.Transformer.from_crs(4326, gb.PROJ_EPSG, always_xy=True)
    points = np.array([to7755.transform(73.8, 15.4), to7755.transform(74.2, 15.4)])
    projected = nh.to_crs(gb.PROJ_EPSG)
    found = fill.corridor_shortcuts(projected, osm, points, ["P", "Q"], 1)
    assert len(found) == 1 and found[0]["g_km"] > 120 and 42 < found[0]["o_km"] < 46
    features, rows, next_id = fill.shortcut_features(found, osm, projected, ["P", "Q"], next_id=5, used=set())
    assert [f["properties"]["osm_id"] for f in features] == [2] and next_id == 6
    assert features[0]["properties"]["nh"] == "" and features[0]["properties"]["highway"] == "secondary"
    assert rows[0]["kind"] == "shortcut" and rows[0]["names"] == "P -> Q"
    # once the road is in the layer, nothing is left to shortcut
    both = gpd.GeoDataFrame.from_features([*nh.iterfeatures(), *features], crs=4326).to_crs(gb.PROJ_EPSG)
    assert fill.corridor_shortcuts(both, osm, points, ["P", "Q"], 2) == []


def test_foreign_mask_keeps_coastal_rows_and_drops_land_border_ones():
    from scripts.fetch.fetch_nh_network import foreign_mask
    lon = np.array([83.40, 93.19, 70.73, 77.21, 88.36])   # Nepal (Siddhartha Rajmarg), Myanmar, Rann of Kutch,
    lat = np.array([27.51, 22.75, 23.16, 28.61, 22.57])    # Delhi, Kolkata
    assert foreign_mask(lon, lat).tolist() == [True, True, False, False, False]


def test_nh_rows_from_the_extract_keep_main_ways_with_an_nh_ref(monkeypatch):
    from scripts.fetch import fetch_nh_network as fetch
    import osm_extract
    roads = fill.OsmRoads.from_ways([
        (1, ("trunk", "Agra Road", "NH 48"), [(1, 73.0, 19.0), (2, 73.1, 19.1)]),
        (2, ("trunk_link", None, "NH48"), [(3, 73.1, 19.1), (4, 73.11, 19.12)]),   # slip road: out
        (3, ("primary", None, "SH5"), [(5, 73.2, 19.2), (6, 73.3, 19.3)]),          # no NH ref: out
        (4, ("secondary", None, "NH 160;SH10"), [(7, 74.0, 19.0), (8, 74.1, 19.0)]),
    ])
    monkeypatch.setattr(osm_extract.OsmRoads, "from_pbf", classmethod(lambda cls, pbf=None, work=None: roads))
    rows = fetch.features_from_extract()
    assert [(r["properties"]["osm_id"], r["properties"]["nh"], r["properties"]["highway"]) for r in rows] == [
        (1, "48", "trunk"), (4, "160", "secondary")]


def test_osm_roads_select_and_midpoints():
    roads = fill.OsmRoads.from_ways([
        (1, ("trunk", None, None), [(1, 73.0, 19.0), (2, 73.1, 19.0), (3, 73.2, 19.0)]),
        (2, ("tertiary", None, None), [(3, 73.2, 19.0), (4, 73.2, 19.1)]),
    ])
    lon, lat = roads.way_midpoints()
    assert lon.tolist() == [73.1, 73.2] and lat.tolist() == [19.0, 19.1]
    kept = roads.select(np.array([False, True]))
    assert kept.way_ids.tolist() == [2] and len(kept.osm_node_ids) == 2
    assert roads.subset(("trunk",)).way_ids.tolist() == [1]


def test_prune_spurs_removes_dead_end_additions_but_keeps_nh_and_through_links():
    def feat(coords, gap):
        props = {"nh": "" if gap else "66", "highway": "trunk", "osm_id": 1}
        if gap:
            props["gap_fill"] = True
        return {"type": "Feature", "properties": props, "geometry": {"type": "LineString", "coordinates": coords}}
    base = [feat([[73.80, LAT], [73.85, LAT], [73.89, LAT]], False), feat([[73.90, LAT], [73.95, LAT]], False),
            feat([[74.20, LAT], [74.30, LAT]], False)]                                      # an NH dead end stays
    through = feat([[73.89, LAT], [73.895, LAT + 0.0005], [73.90, LAT]], True)          # joins both NH rows
    spur = feat([[73.85, LAT], [73.85, LAT + 0.05], [73.86, LAT + 0.10]], True)          # free far end
    half = feat([[73.95, LAT], [74.00, LAT], [74.05, LAT + 0.05]], True)                  # dead-ends too
    kept, removed, trimmed = fill.prune_spurs(base, [through, spur, half])
    assert kept == [through] and removed == 2 and trimmed == 0


def test_keep_junctions_keeps_shared_nodes_as_vertices():
    # an NH way bends gently through node 3 (simplification would drop it); a piece joins there
    nh_way = [(1, 73.80, LAT), (2, 73.85, LAT + 0.0001), (3, 73.90, LAT + 0.0002), (4, 73.95, LAT)]
    osm = fill.OsmRoads.from_ways([(10, ("trunk", None, "NH66"), nh_way),
                                   (20, ("secondary", None, None), [(3, 73.90, LAT + 0.0002), (5, 73.90, LAT + 0.05)])])
    base = [{"type": "Feature", "properties": {"osm_id": 10, "nh": "66", "highway": "trunk"},
             "geometry": {"type": "LineString", "coordinates": [[73.8, LAT], [73.95, LAT]]}}]  # simplified away
    piece = {"type": "Feature", "properties": {"osm_id": 20, "gap_fill": True},
             "geometry": {"type": "LineString", "coordinates": [[73.9, LAT + 0.0002], [73.9, LAT + 0.05]]},
             "_nodes": [3, 5]}
    assert fill.keep_junctions(base, [piece], osm) == 1
    assert [73.9, round(LAT + 0.0002, 5)] in base[0]["geometry"]["coordinates"]   # the junction is back
    assert base[0]["geometry"]["coordinates"][0] == [73.8, LAT] and len(base[0]["geometry"]["coordinates"]) == 3


def test_prune_spurs_drops_dead_end_networks_with_a_loop():
    def feat(coords, gap):
        props = {"nh": "" if gap else "66", "highway": "trunk", "osm_id": 1}
        if gap:
            props["gap_fill"] = True
        return {"type": "Feature", "properties": props, "geometry": {"type": "LineString", "coordinates": coords}}
    base = [feat([[73.80, LAT], [73.85, LAT], [73.90, LAT]], False)]
    # a road leaving the NH at one node and ending in a small loop (two overlapping pieces)
    stem = feat([[73.85, LAT], [73.85, LAT + 0.05]], True)
    loop_a = feat([[73.85, LAT + 0.05], [73.86, LAT + 0.06], [73.85, LAT + 0.07]], True)
    loop_b = feat([[73.85, LAT + 0.05], [73.84, LAT + 0.06], [73.85, LAT + 0.07]], True)
    through = feat([[73.80, LAT], [73.85, LAT - 0.03], [73.90, LAT]], True)          # meets the NH twice: stays
    kept, removed, _ = fill.prune_spurs(base, [stem, loop_a, loop_b, through])
    assert kept == [through] and removed == 3


def test_prune_spurs_ignores_junction_bridges_at_a_free_end():
    def feat(coords, gap):
        props = {"nh": "" if gap else "66", "highway": "trunk", "osm_id": 1}
        if gap:
            props["gap_fill"] = True
        return {"type": "Feature", "properties": props, "geometry": {"type": "LineString", "coordinates": coords}}
    base = [feat([[73.80, LAT], [73.85, LAT], [73.90, LAT]], False)]
    # a dead-end road whose free end lies ~250 m from the end of its own second piece: the graph bridges
    # the two ends (350 m rule), which closes a loop the peeling would otherwise stop at
    a = feat([[73.85, LAT], [73.85, LAT + 0.05]], True)
    b = feat([[73.85, LAT + 0.05], [73.86, LAT + 0.06], [73.8525, LAT + 0.0505]], True)
    kept, removed, _ = fill.prune_spurs(base, [a, b])
    assert kept == [] and removed == 2
