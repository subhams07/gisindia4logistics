"""The atlas (docs/explorer): its files, its data against the sources and the services, its calculations, and the /atlas route."""
from __future__ import annotations

import ast
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess

from fastapi.testclient import TestClient
import geopandas as gpd
import pandas as pd
import pytest
import shapely
from shapely.geometry import Point

from scripts.analyze.district_metrics import DEFAULT_COMPARISON_WEIGHTS, VILLAGE_FACILITIES
from server.app import app
from server.dependencies import DataStore
from server.models.phase1 import HubLocation, VehicleType
from server.models.planning import MAX_CANDIDATES, MAX_DEMAND
from server.routers import atlas
from server.services import logistics_insights
from server.services.hub_optimizer import optimize_hub_locations
from server.services.location_resolver import LocationResolver
from server.services.planning.study_map import MARKER
from server.services.routing_service import VEHICLE_SPEED_FACTORS

ROOT = Path(__file__).resolve().parents[1]
EXPLORER = ROOT / "docs" / "explorer"
DATA = EXPLORER / "data"
SOURCE = ROOT / "data"
MOST_BYTES = 8 * 1024 * 1024
OUTSIDE = ("tile.openstreetmap", "cartocdn", "mapbox", "googleapis", "unpkg", "jsdelivr", "leaflet", "fonts.gstatic", "cdnjs.cloudflare")


def test_station_evidence_agrees_with_the_published_district_prices(store):
    from server.services.planning.freight import origins
    by_district = {(r.state, r.district): r.dfc_warning for r in origins(store).values()}
    warned = []
    for feature in read("districts.geojson")["features"]:
        row = feature["properties"]
        expected = by_district[row["state"], row["district"]] if row["dfc_cost"] is not None else None
        assert row["dfc_warning"] == expected
        if expected:
            warned.append(row)
    assert len(warned) == 62
    assert sum(r["opt_mode"] == "Dedicated Freight Corridor (DFC)" for r in warned) == 50


def test_savings_caveats_follow_the_winning_mode_across_services_and_atlas(store, figures):
    metric = "modal_shift_savings_pct"
    rows = [f["properties"] for f in read("districts.geojson")["features"]]
    expected = {str(i): r["dfc_warning"] for i, r in enumerate(rows)
                if r["opt_mode"] == "Dedicated Freight Corridor (DFC)" and r["dfc_warning"]}
    assert figures["dfc_warnings"] == expected
    by_district = {(rows[int(i)]["state"], rows[int(i)]["district"]): msg for i, msg in expected.items()}
    ranked = logistics_insights.rank_districts(store, metric, limit=780)
    assert len(ranked["districts"]) == 776
    assert all(r.get("caveat") == by_district.get((r["state"], r["district"])) for r in ranked["districts"])
    assert "50" in ranked["notes"][-1] and "unconfirmed" in ranked["notes"][-1]
    comparison = logistics_insights.compare_districts(store, {
        "districts": [{"district": "Etawah", "state": "Uttar Pradesh"}, {"district": "Pune", "state": "Maharashtra"}],
        "metrics": [metric], "weights": {metric: 1}})
    etawah, pune = comparison["districts"]
    assert "New Etawah" in etawah["metrics"][0]["caveat"] and pune["metrics"][0]["caveat"] is None
    profile = logistics_insights.state_profile(store, "Uttar Pradesh")
    assert len(profile["dfc_station_warnings"]) == 9 and "unconfirmed" in profile["notes"][-1]
    assert "dfc_station_warnings" not in logistics_insights.state_profile(store, "Goa")


def read(name: str):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def store() -> DataStore:
    return DataStore.get_instance()


@pytest.fixture(scope="module")
def figures() -> dict:
    return read("metrics.json")


# --------------------------------------------------------------------------- #
# Files
# --------------------------------------------------------------------------- #


def test_the_files_are_there_and_small_enough():
    assert {p.name for p in EXPLORER.iterdir() if p.is_file()} == set(atlas.APP_FILES)
    assert {p.name for p in DATA.iterdir()} == set(atlas.DATA_FILES)
    rules = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "docs/explorer/*" in rules and "docs/explorer/data/*" in rules
    included = {line.removeprefix("!docs/explorer/") for line in rules if line.startswith("!docs/explorer/")}
    assert included == set(atlas.ASSETS) | {"data"}
    assert sum(p.stat().st_size for p in DATA.iterdir()) < MOST_BYTES
    html = (EXPLORER / "index.html").read_text(encoding="utf-8")
    assert re.findall(r'<script src="([^"]+)"', html) == ["core.js", "map.js", "app.js", "plan.js"]


def test_the_page_asks_nothing_of_other_servers():
    for name in atlas.APP_FILES:
        text = (EXPLORER / name).read_text(encoding="utf-8")
        assert not [w for w in OUTSIDE if w in text.lower()], name
        assert not [u for u in re.findall(r"https?://[^\s'\"<>)]+", text) if u != "http://www.w3.org/2000/svg"], name


def test_every_view_says_that_the_boundaries_are_indicative():
    html = (EXPLORER / "index.html").read_text(encoding="utf-8")
    note = re.search(r'<p id="boundary-note">(.*?)</p>', html, re.S).group(1)
    for words in ("Survey of India", "Aksai Chin and Gilgit-Baltistan are in Ladakh", "Mirpur and Muzaffarabad", "Arunachal Pradesh is shown in full"):
        assert words in " ".join(note.split())
    assert 'class="boundary">Indicative boundaries' in html
    assert "Indicative boundaries" in (EXPLORER / "plan.js").read_text(encoding="utf-8")         # the small map of road sections
    assert "boundary-note" in (EXPLORER / "app.js").read_text(encoding="utf-8")                  # the printed brief


def test_the_export_does_not_need_the_server():
    script = ROOT / "scripts" / "analyze" / "export_explorer_data.py"
    for node in ast.walk(ast.parse(script.read_text(encoding="utf-8"))):
        names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
        assert not [n for n in names if n.split(".")[0] == "server"]


# --------------------------------------------------------------------------- #
# Maps
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(("name", "count"), [("states.geojson", 36), ("districts.geojson", 780), ("dfc.geojson", 3), ("isochrones_ports.geojson", 88),
                                             ("isochrones_mmlps.geojson", 60)])
def test_the_shapes_are_valid_and_in_india(name, count):
    shapes = gpd.read_file(DATA / name)
    assert len(shapes) == count
    assert shapes.geometry.notna().all() and shapes.geometry.is_valid.all() and not shapes.geometry.is_empty.any()
    west, south, east, north = shapes.total_bounds
    assert 67.0 <= west and east <= 98.0 and 6.0 <= south and north <= 38.0


@pytest.mark.parametrize(("place", "lon", "lat", "state"), [
    ("Aksai Chin", 79.0, 35.0, "Ladakh"), ("Gilgit-Baltistan", 74.8, 35.9, "Ladakh"), ("Mirpur", 73.75, 33.15, "Jammu and Kashmir"),
    ("Muzaffarabad", 73.47, 34.37, "Jammu and Kashmir"), ("Tawang", 91.86, 27.59, "Arunachal Pradesh"),
])
def test_the_map_is_that_of_the_survey_of_india(place, lon, lat, state):
    for name in ("states.geojson", "districts.geojson"):
        shapes = gpd.read_file(DATA / name)
        assert list(shapes.loc[shapes.contains(Point(lon, lat)), "state"]) == [state], place


def test_neighbours_share_one_line():
    districts, states = gpd.read_file(DATA / "districts.geojson"), gpd.read_file(DATA / "states.geojson").set_index("state").geometry
    land = shapely.union_all(districts.geometry.values)
    # What stays open is open in the source too: Dahagram-Angarpota, which is not India, and some places on state borders.
    assert sum(len(part.interiors) for part in shapely.get_parts(land)) <= 30
    of_districts, of_states = (shapely.area(shapes.values).sum() for shapes in (districts.geometry, states))      # square degrees
    assert of_districts - land.area < 1e-3 and abs(of_states - land.area) < 1e-3
    for state, group in districts.groupby("state"):
        assert shapely.union_all(group.geometry.values).symmetric_difference(states[state]).area < 1e-3, state


def test_list_and_map_have_the_same_districts(figures):
    listed = [(state, name) for state, name, *_ in figures["districts"]]
    drawn = [(f["properties"]["state"], f["properties"]["district"]) for f in read("districts.geojson")["features"]]
    assert listed == drawn and len(set(listed)) == 780 and len({s for s, _ in listed}) == 36
    assert sum(1 for d in figures["districts"] if d[2] is None) == 4


# --------------------------------------------------------------------------- #
# Figures
# --------------------------------------------------------------------------- #


def test_the_data_belong_to_the_published_run(figures):
    meta = read("meta.json")
    manifest = json.loads((SOURCE / "analysis" / "producer_manifest.json").read_text(encoding="utf-8"))
    assert meta["stage4_run_id"] == manifest["run_id"]
    assert (meta["district_count"], meta["port_count"], meta["major_port_count"], meta["mmlp_count"]) == (780, 22, 12, 20)
    assert {"Kutch", "Trichy", "Vizag", "Bombay"} <= {a["a"] for a in meta["aliases"]}
    assert {v["id"]: v["speed"] for v in meta["vehicles"]} == {v.value: VEHICLE_SPEED_FACTORS[v] for v in VehicleType}
    assert figures["standard"] == list(DEFAULT_COMPARISON_WEIGHTS)


def test_every_figure_is_that_of_the_service(store, figures):
    """All districts and metrics: the same value, the same place in the country, and a gap where the service has one."""
    table = logistics_insights.district_table(store)
    order = {key: i for i, key in enumerate(zip(table["state"], table["district"]))}
    rows = [order[(state, name)] for state, name, *_ in figures["districts"]]
    assert [m["key"] for m in figures["metrics"]] == list(logistics_insights.metric_registry())
    for m in figures["metrics"]:
        definition = logistics_insights._metric(m["key"])
        assert (m["label"], m["unit"], m["direction"]) == (definition["label"], definition["unit"], definition["direction"])
        values = logistics_insights._metric_values(table, definition)
        places = logistics_insights._percentile_of(values, values, definition["direction"] == "higher_is_better")
        for mine, place, row in zip(m["v"], m["pct"], rows):
            value = values.iloc[row]
            if pd.isna(value):
                assert mine is None and place is None, m["key"]
            else:
                assert mine == pytest.approx(value, abs=0.006, rel=1e-6) and place == pytest.approx(places[row], abs=0.06), m["key"]


def test_the_matrices_are_complete():
    for name, key, columns in (("port_matrix_compact.json", "ports", 22), ("mmlp_matrix_compact.json", "mmlps", 20)):
        data = read(name)
        assert len(data[key]) == columns and len(data["t"]) == 780
        assert all(len(row) == columns and all(v is None or (math.isfinite(v) and v >= 0) for v in row) for row in data["t"])
        assert sum(1 for row in data["t"] if any(v is not None for v in row)) == 776          # four island districts have no road to the mainland
    assert sum(1 for p in read("port_matrix_compact.json")["ports"] if p["major"]) == 12


def test_no_facility_station_or_subdistrict_is_missing():
    """A facility without a verified point stays in the list and says so."""
    hubs, places = read("hubs.json"), read("places.json")
    files = {"mmlps": "logistics_hubs/mmlps.csv", "icds": "logistics_hubs/icds.csv", "icps": "logistics_hubs/icps.csv", "air_cargo": "logistics_hubs/air_cargo.csv",
             "freight_terminals": "rail/terminal_facilities.csv", "industrial_estates": "logistics_hubs/industrial_estates.csv"}
    for kind, path in files.items():
        assert len(hubs[kind]) == len(pd.read_csv(SOURCE / path)), kind
    assert len(hubs["ports"]) == 22
    for kind, items in hubs.items():
        for h in items:
            assert ("lon" in h) == ("lat" in h) == (h["precision"] != "pending"), (kind, h["name"])
    stations = pd.read_csv(SOURCE / "rail" / "railway_stations.csv")
    here = stations[stations["state"].notna()]
    assert [(s[0], s[1]) for s in places["stations"]] == list(zip(here["station_name"], here["station_code"]))      # not only as many
    assert len(places["subdistricts"]) == 6636 - 7                 # seven areas of the layer are a lake, forest or open land without a name
    assert not {"nan", "none", "<na>", ""} & {str(name).strip().lower() for name, *_ in places["subdistricts"] + places["stations"]}
    assert len(read("estate_access.json")["hours"]) == len(hubs["industrial_estates"])


# --------------------------------------------------------------------------- #
# What the page calculates
# --------------------------------------------------------------------------- #


def _expected(store) -> dict:
    """What the services say to the questions that tests/atlas_core.test.js asks the page."""
    mp, comparisons = "Madhya Pradesh", []
    for districts, weights in (
        ([(mp, "Bhopal"), (mp, "Indore")], dict(DEFAULT_COMPARISON_WEIGHTS)),
        ([("Bihar", "Patna"), (mp, "Indore"), (mp, "Bhopal"), ("Chhattisgarh", "Bilaspur"), ("Himachal Pradesh", "Bilaspur")], {"port_drive_time_hours": 1.0, "population": 3.0}),
        ([("Andaman and Nicobar Islands", "Nicobars"), ("Goa", "North Goa")], {"port_drive_time_hours": 0.5, "rail_village_share_10km": 0.2, "highway_access_distance_km": 0.0}),
    ):
        answer = logistics_insights.compare_districts(store, {"districts": [{"state": s, "district": d} for s, d in districts], "metrics": list(weights), "weights": weights})
        items = [{"district": i["district"], "score": i["overall_score"], "metrics": [[m["metric"], m["raw_value"], m["score"]] for m in i["metrics"]]} for i in answer["districts"]]
        comparisons.append({"districts": districts, "weights": weights, "items": items})
    where = [("", count) for count in (1, 3, 5)] + [(state, count) for state in ("Ladakh", "Assam", "Kerala", "Uttar Pradesh") for count in (1, 2)]    # in Ladakh nothing is within 8 hours
    sites = [{"count": count, "goal": goal, "limit": 8, "state": state, "parks": sorted(f"{h['state']}: {h['name']}" for h in optimize_hub_locations(
                 store, num_hubs=count, candidate_pools=["mmlps"], objective=rule, target_hours=8.0, **({"demand_states": [state]} if state else {}))["selected_hubs"])}
             for goal, rule in (("time", "p_median"), ("cover", "max_coverage")) for state, count in where]
    return {"comparisons": comparisons, "sites": sites}


def test_the_server_finds_every_facility_that_the_page_can_send(store):
    """A route or a study names a facility by its kind and code. The cargo terminals once had a code that only the page knew."""
    kinds = dict(re.findall(r'^ {4}(\w+): \{ label: .*?, api: "(\w+)" \}', (EXPLORER / "app.js").read_text(encoding="utf-8"), re.MULTILINE))
    assert {"ports", "mmlps", "icds", "freight_terminals", "stations"} <= set(kinds)
    resolver, count = LocationResolver(), 0
    for group, records in read("hubs.json").items():
        for h in records:
            if group in kinds and "code" in h and "lon" in h:
                found = resolver.resolve(HubLocation(hub_type=kinds[group], code=h["code"]), store)
                assert (round(found.longitude, 4), round(found.latitude, 4)) == pytest.approx((h["lon"], h["lat"]), abs=1.01e-4), h["code"]
                count += 1
    assert count == 331


def test_the_page_calculates_what_the_services_calculate(store, tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed")
    expected = tmp_path / "expected.json"
    expected.write_text(json.dumps(_expected(store)), encoding="utf-8")
    done = subprocess.run([node, "--test", str(ROOT / "tests" / "atlas_core.test.js")], capture_output=True, text=True, encoding="utf-8", timeout=120,
                          env={**os.environ, "ATLAS_EXPECTED": str(expected)})
    assert done.returncode == 0 and re.search(r"skipped 0\b", done.stdout), done.stdout[-6000:] + done.stderr[-2000:]


# --------------------------------------------------------------------------- #
# /atlas
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50123))


@pytest.mark.parametrize(("state", "district"), [
    ("Madhya Pradesh", "BHOPAL"), ("Chhattisgarh", "BILASPUR"), ("Himachal Pradesh", "BILASPUR"), ("Madhya Pradesh", "MAIHAR"),
    ("Andhra Pradesh", "Alluri Sitarama Raju"), ("Delhi", "NAZUL"), ("Delhi", "SHAHDARA"), ("Jammu and Kashmir", "MIRPUR"), ("Lakshadweep", "Lakshadweep"),
])
def test_the_villages_on_the_map_are_those_behind_the_figures(client, figures, state, district):
    """The page draws this answer: as many villages as it says elsewhere, with the published shares within 10 and 25 km. Also for new
    districts, districts without a code and two of the same name."""
    row = [d[:2] for d in figures["districts"]].index([state, district])
    answer = client.get("/api/v1/admin/villages/geojson", params={"state": state, "district": district})
    assert answer.status_code == 200
    villages = [f["properties"] for f in answer.json()["features"]]
    assert len(villages) == figures["districts"][row][6]
    published = {m["key"]: m["v"][row] for m in figures["metrics"] + figures["more"]}
    for facility, (short, _) in VILLAGE_FACILITIES.items():
        km = [v[f"dist_{facility}_km"] for v in villages]
        for limit in (10, 25):
            assert published[f"{short}_village_share_{limit}km"] == pytest.approx(100 * sum(d <= limit for d in km) / len(km), abs=0.06), facility
    assert all(v["village_code"] is None or isinstance(v["village_code"], str) for v in villages)


def test_villages_are_counted_alike_everywhere(client, store, figures):
    """The shares are of all villages. The population file counts fewer: those just outside the outline of a district, such as islets, are not in it."""
    published = pd.read_csv(SOURCE / "analysis" / "india_district_access_summary.csv")
    published = published[published["district"] != "__STATE__"].set_index(["state", "district"])["villages"]
    assert published.sum() == 658_248
    assert {(d[0], d[1]): d[6] for d in figures["districts"]} == published.to_dict()
    table = logistics_insights.district_table(store)
    assert dict(zip(zip(table["state"], table["district"]), table["villages"])) == published.to_dict()
    states = {s["state"]: s["village_count"] for s in client.get("/api/v1/admin/states").json()}
    assert states == published.groupby("state").sum().to_dict()


def test_the_page_offers_every_facility_that_villages_are_measured_to():
    listed = re.search(r"const TO = Object\.fromEntries\(\[(.*?)\n  \]\.map", (EXPLORER / "app.js").read_text(encoding="utf-8"), re.S).group(1)
    assert sorted(re.findall(r'\["(\w+)", "', listed)) == sorted(VILLAGE_FACILITIES)


def test_the_page_knows_the_limits_the_vehicles_and_the_marks_of_the_studies():
    app_js, plan_js, map_js = ((EXPLORER / name).read_text(encoding="utf-8") for name in ("app.js", "plan.js", "map.js"))
    take = re.search(r"const TAKE = \{ sites: \{ text: \"[^\"]+\", most: (\d+) \}, demand: \{ text: \"[^\"]+\", most: (\d+) \} \}", app_js)
    assert tuple(map(int, take.groups())) == (MAX_CANDIDATES, MAX_DEMAND)
    vehicles = re.search(r"const VEHICLE = \{(.+?)\};", plan_js).group(1)
    assert set(re.findall(r'"?(\w+)"?: "', vehicles)) == {v.value for v in VehicleType}
    marks = re.search(r"const MARKS = \{(.+?)\n  \};", map_js, re.S).group(1)
    assert set(MARKER) <= set(re.findall(r"(\w+): \"M", marks))


def test_the_server_tells_the_page_where_the_api_is(client):
    assert client.get("/atlas", follow_redirects=False).headers["location"] == "/atlas/"
    answer = client.get("/atlas/")
    assert answer.status_code == 200 and answer.text.count('<meta name="gis4l-api" content="/api/v1">') == 1
    assert "gis4l-api" not in (EXPLORER / "index.html").read_text(encoding="utf-8")              # the file itself works without a server
    policy = answer.headers["content-security-policy"]
    assert "default-src 'self'" in policy and "http" not in policy and "script-src" not in policy


@pytest.mark.parametrize(("path", "kind"), [("app.js", "text/javascript"), ("styles.css", "text/css"), ("data/meta.json", "application/json"),
                                            ("data/states.geojson", "application/geo+json")])
def test_files_have_a_type_that_does_not_depend_on_the_computer(client, path, kind):
    answer = client.get(f"/atlas/{path}")
    assert answer.status_code == 200 and answer.headers["content-type"].startswith(kind) and answer.headers["x-content-type-options"] == "nosniff"
    assert answer.content == (EXPLORER / path).read_bytes()


@pytest.mark.parametrize("path", ["missing.js", "../USER_MANUAL.md", "%2e%2e/USER_MANUAL.md", "..%2f..%2fcatalog.yaml", "data", "data/", "../../data/version_manifest.json",
                                  "%2e%2e/%2e%2e/data/version_manifest.json", "C:/Windows/win.ini", "data/meta.json%00.html"])
def test_nothing_else_can_be_read_through_the_atlas(client, path):
    answer = client.get(f"/atlas/{path}")
    assert answer.status_code == 404 and set(answer.json()["detail"]) == {"status", "code", "message"}


def test_a_study_saved_beside_the_atlas_stays_private(client, monkeypatch, tmp_path):
    monkeypatch.setattr(atlas, "FOLDER", tmp_path)
    (tmp_path / "data").mkdir()
    for name in ("study.json", "brief.html", "data/quotes.json", "data/private.geojson"):
        (tmp_path / name).write_text("private", encoding="utf-8")
        response = client.get(f"/atlas/{name}")
        assert response.status_code == 404 and "private" not in response.text


def test_what_is_asked_for_never_becomes_a_path(client, monkeypatch):
    """On Windows, looking at "//host/share/x.json" signs in to that host with the account of the user."""
    looked_at = []
    for name in ("is_file", "stat", "resolve", "exists"):
        real = getattr(Path, name)
        monkeypatch.setattr(Path, name, lambda self, *args, _real=real, **more: looked_at.append(self) or _real(self, *args, **more))
    for path in ("//127.0.0.1/share/x.json", "/127.0.0.1/share/x.json", "%5C%5C127.0.0.1%5Cshare%5Cx.json", "//localhost/C$/Windows/win.ini", "NUL.json", "data/%2E%2E/app.js", "APP.JS"):
        assert client.get(f"/atlas/{path}").status_code == 404, path
    assert client.get("/atlas/app.js").status_code == 200
    project = atlas.FOLDER.parents[1]               # the server also looks at its version file
    assert looked_at and all(seen.is_relative_to(project) for seen in looked_at)


def test_the_page_by_its_file_name_is_the_same_page(client):
    """index.html went out as the plain file once, so the page did not know that it has a server."""
    assert client.get("/atlas/index.html").content == client.get("/atlas/").content


def test_an_installation_without_the_atlas_says_so(client, monkeypatch, tmp_path):
    monkeypatch.setattr(atlas, "FOLDER", tmp_path)
    answer = client.get("/atlas/")
    assert answer.status_code == 404 and "docs/explorer" in answer.json()["detail"]["message"]


def test_a_private_mcp_server_has_no_atlas(client, monkeypatch):
    class Config:
        mcp_only = True
    monkeypatch.setattr(app.state, "mcp_http_config", Config(), raising=False)
    assert client.get("/atlas/").status_code == 404 and client.get("/atlas/app.js").status_code == 404
