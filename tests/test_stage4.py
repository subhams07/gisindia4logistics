"""Stage 4 end to end on a small synthetic country: generation, manifest, audit and publication."""
import hashlib
import json
from pathlib import Path
import shutil

import geopandas as gpd
import pandas as pd
import pytest
from shapely import get_coordinates
from shapely.affinity import scale, translate

from scripts.analyze import producer_manifest as pm
from scripts.analyze import stage4_generate as generate
from scripts.analyze import stage4_publication as publication
from scripts.audit import stage4_checks
from tests.stage4_world import write_source

REPO = Path(__file__).resolve().parents[1]
RUN = "synthetic-run"


@pytest.fixture(scope="module")
def world(tmp_path_factory, tiny_component_floor):
    root = tmp_path_factory.mktemp("stage4")
    write_source(root / "data")
    manifest = generate.generate_stage4(source_root=root / "data", stage_root=root / "stage", cache_root=root / "cache", run_id=RUN)
    return root, manifest


@pytest.fixture
def staged(world, tmp_path):
    """A private copy of the finished run: (source root, analysis directory)."""
    shutil.copytree(world[0] / "data", tmp_path / "data")
    shutil.copytree(world[0] / "stage/analysis", tmp_path / "analysis")
    return tmp_path / "data", tmp_path / "analysis"


def issues(source, analysis):
    return pm.validate_manifest(analysis, source_root=source, code_root=REPO)


# ---- generation ---------------------------------------------------------------------------------

def test_a_run_writes_the_seven_outputs_and_a_manifest_that_matches_them(world):
    root, manifest = world
    analysis = root / "stage/analysis"
    assert {path.name for path in analysis.iterdir()} == {*pm.REQUIRED_ARTIFACTS, pm.MANIFEST_FILENAME}
    assert manifest == pm.read_manifest(analysis / pm.MANIFEST_FILENAME)
    assert issues(root / "data", analysis) == []
    assert manifest["run_id"] == RUN and manifest["config"]["alpha"] == 0.85 and manifest["config"]["beta"] == 1.65
    assert manifest["config"]["gravity_scope"] == "commercial"
    assert len(manifest["config"]["capacities"]) == 22
    assert manifest["graph"]["selected_source"] == "roads/india_nh_network.parquet" and manifest["graph"]["node_count"] > 0
    assert set(manifest["inputs"]) == {*pm.FIXED_INPUTS, "roads/india_nh_network.parquet"}
    assert str(root) not in json.dumps(manifest)  # Logical paths only: the manifest is published.


def test_stage4_csv_bytes_survive_git_checkout(world):
    for path in (world[0] / "stage/analysis").glob("*.csv"):
        assert b"\r\n" not in path.read_bytes(), path.name


def test_written_isochrones_are_valid_on_the_publication_grid(world):
    for path in (world[0] / "stage/analysis").glob("*_isochrones.geojson"):
        geometries = gpd.read_file(path).geometry.dropna()
        assert len(geometries) and geometries.is_valid.all()
        coords = get_coordinates(geometries.array)
        assert abs(coords - coords.round(5)).max() < 1e-10, path.name


def test_manifest_tracks_the_district_layer_used_by_dfc(staged):
    source, analysis = staged
    name = "administrative/india_districts_lgd.parquet"
    gpd.read_file(source / "administrative/india_districts_lgd.geojson").to_parquet(source / name)
    assert issues(source, analysis) == [f"input changed: {name}"]


def test_odd_source_rows_stay_in_the_outputs_as_missing_values(world):
    analysis = world[0] / "stage/analysis"
    summary = pd.read_csv(analysis / generate.SUMMARY)
    assert summary.district.tolist() == ["Pune", "NE", "Island", "Nazul", "Invalid"]
    assert summary.district_code.isna().tolist() == [False, False, False, True, False]
    assert summary.port_drive_time_hours.notna().tolist() == [True, True, False, False, False]
    features = json.loads((analysis / generate.MMLP_ISO).read_text())["features"]
    status = {f["properties"]["hub_name"]: f["properties"]["status"] for f in features}
    assert status == {"M1": "ok", "M2": "ok", "NoSnap": "no_highway_within_150km", "Bad": "invalid_coordinates"}


@pytest.mark.parametrize("change, error", [
    ({"run_id": "bad id"}, ValueError), ({"alpha": -1.0}, ValueError), ({"beta": float("nan")}, ValueError),
    ({"stage_root": "data/stage"}, ValueError), ({"cache_root": "data/cache"}, ValueError), ({"stage_root": "analysis"}, ValueError)])
def test_bad_arguments_stop_the_run_before_anything_is_written(staged, tmp_path, change, error):
    arguments = {"source_root": "data", "stage_root": "stage", "cache_root": "cache", "run_id": RUN, **change}
    arguments.update({key: tmp_path / value for key, value in arguments.items() if key.endswith("_root")})
    before = sorted(tmp_path.rglob("*"))
    with pytest.raises(error):
        generate.generate_stage4(**arguments)
    assert sorted(tmp_path.rglob("*")) == before


def test_a_missing_input_is_named(staged, tmp_path):
    (staged[0] / "roads/toll_plazas.csv").unlink()
    with pytest.raises(FileNotFoundError, match="toll_plazas"):
        generate.generate_stage4(source_root=staged[0], stage_root=tmp_path / "stage", cache_root=tmp_path / "cache", run_id=RUN)


def test_an_input_changed_during_the_run_leaves_no_manifest(staged, tmp_path, monkeypatch):
    original = generate.gravity.run_port_gravity_model

    def edit_then_run(**kwargs):
        with (staged[0] / "logistics_hubs/icds.csv").open("a") as stream:
            stream.write("Late,73.0,19.0\n")
        return original(**kwargs)
    monkeypatch.setattr(generate.gravity, "run_port_gravity_model", edit_then_run)
    with pytest.raises(ValueError, match="changed during generation"):
        generate.generate_stage4(source_root=staged[0], stage_root=tmp_path / "stage", cache_root=tmp_path / "cache", run_id=RUN)
    assert not (tmp_path / "stage/analysis" / pm.MANIFEST_FILENAME).exists()


# ---- manifest -----------------------------------------------------------------------------------

@pytest.mark.parametrize("name", pm.REQUIRED_ARTIFACTS)
def test_an_edited_or_missing_output_is_reported(staged, name):
    source, analysis = staged
    with (analysis / name).open("ab") as stream:
        stream.write(b" \n")
    assert len(issues(source, analysis)) == 1 and name in issues(source, analysis)[0]
    (analysis / name).unlink()
    assert len(issues(source, analysis)) == 1 and name in issues(source, analysis)[0]


def test_an_edited_input_is_reported_only_when_the_source_is_given(staged):
    source, analysis = staged
    (source / "logistics_hubs/ports.csv").write_text("name\n")
    assert issues(source, analysis) == ["input changed: logistics_hubs/ports.csv"]
    assert pm.validate_manifest(analysis) == []


def test_line_endings_of_the_working_copy_do_not_change_the_recorded_hashes(staged, tmp_path):
    """pandas writes CRLF on Windows and Git stores LF: the run of either computer must match a clean checkout."""
    source, analysis = staged
    path = source / "rail/dfc_stations.csv"
    lf = path.read_bytes().replace(b"\r\n", b"\n")
    for content in (lf, lf.replace(b"\n", b"\r\n")):
        path.write_bytes(content)
        assert issues(source, analysis) == []
    path.write_bytes(lf + b"\r")
    assert issues(source, analysis) == ["input changed: rail/dfc_stations.csv"]

    # A pair split between two read blocks counts as one line ending, and binary files are hashed as they are.
    long = tmp_path / "long.csv"
    long.write_bytes(b"a" * (1024 * 1024 - 1) + b"\r\nb\r\r\n")
    expected = hashlib.sha256(b"a" * (1024 * 1024 - 1) + b"\nb\r\n").hexdigest()
    assert pm.hash_files({"long": long}) == {"long": expected}
    binary = tmp_path / "x.parquet"
    binary.write_bytes(b"1\r\n2")
    assert pm.hash_files({"x": binary}) == {"x": hashlib.sha256(b"1\r\n2").hexdigest()}


def test_changed_or_added_code_is_reported(staged, monkeypatch):
    source, analysis = staged
    path = analysis / pm.MANIFEST_FILENAME
    manifest = json.loads(path.read_text())
    manifest["code_hashes"]["scripts/errors.py"] = "0" * 64
    del manifest["code_hashes"]["scripts/clean/standardize.py"]
    path.write_text(json.dumps(manifest))
    assert issues(source, analysis) == ["code changed: scripts/clean/standardize.py", "code changed: scripts/errors.py"]


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"schema_version": 1}', '{"schema_version": 2}'])
def test_an_unusable_manifest_is_one_issue(staged, text):
    (staged[1] / pm.MANIFEST_FILENAME).write_text(text)
    assert len(issues(*staged)) == 1


def test_the_published_run_matches_the_committed_data_and_code():
    """Fails after an edit to an output, an input or a file of the Stage 4 code until Stage 4 is rerun and published."""
    assert pm.validate_manifest(REPO / "data/analysis", source_root=REPO / "data", code_root=REPO) == []


def test_the_closure_holds_the_producers_and_nothing_from_the_server():
    closure = pm.code_closure(REPO)
    assert {pm.CODE_ENTRY, "scripts/analyze/nh_travel_matrix.py", "scripts/clean/graph_builder.py", "scripts/errors.py"} <= set(closure)
    assert [name for name in closure if not name.startswith("scripts/")] == []  # Server edits must not require a rerun.


def test_the_closure_follows_every_import_form(tmp_path):
    files = {"scripts/analyze/entry.py": "import os\nfrom scripts.clean import a\ndef f():\n    import lib.b\n",
             "scripts/clean/a.py": "from scripts.clean.c import name\n", "scripts/clean/c.py": "name = 1\n",
             "scripts/clean/unused.py": "", "lib/__init__.py": "from lib import d\n", "lib/b.py": "", "lib/d.py": ""}
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    assert pm.code_closure(tmp_path, "scripts/analyze/entry.py") == sorted(set(files) - {"scripts/clean/unused.py"})
    (tmp_path / "scripts/clean/c.py").write_text("import unused\n")  # Works only through sys.path: not traceable.
    with pytest.raises(ImportError, match="unused"):
        pm.code_closure(tmp_path, "scripts/analyze/entry.py")


# ---- audit --------------------------------------------------------------------------------------

def failed_checks(source, analysis, cache=None) -> set[str]:
    failed = set()

    def check(dataset, name, severity, ok, detail=""):
        if not ok and severity == "FAIL":
            failed.add(f"{dataset}: {name}")
    stage4_checks.run(check, source, analysis, cache)
    return failed


def edit_table(analysis, name, edit):
    """Change an output the way a faulty producer would: Parquet twin and manifest agree with the change."""
    frame = pd.read_csv(analysis / name)
    result = edit(frame)
    frame = frame if result is None else result
    frame.to_csv(analysis / name, index=False)
    if name == generate.SUMMARY:
        frame.to_parquet(analysis / generate.PARQUET, index=False)
    rewrite_manifest(analysis)


def edit_catchments(analysis, name, edit):
    frame = gpd.read_file(analysis / name)
    result = edit(frame)
    (frame if result is None else result).to_file(analysis / name, driver="GeoJSON", index=False)
    rewrite_manifest(analysis)


def rewrite_manifest(analysis):
    path = analysis / pm.MANIFEST_FILENAME
    manifest = json.loads(path.read_text())
    manifest["artifacts"] = {name: pm._describe(analysis / name) for name in pm.REQUIRED_ARTIFACTS}
    path.write_text(json.dumps(manifest))


def put(row, **values):
    """An edit that sets cells of one row (0 = Pune, 1 = NE, 2 = the island)."""
    def edit(frame):
        for column, value in values.items():
            frame.loc[row, column] = value
    return edit


def swap_first_rows(frame):
    return frame.iloc[[1, 0, *range(2, len(frame))]]


def shape(change):
    def edit(frame):
        frame.loc[0, "geometry"] = change(frame.geometry[0])
    return edit


def test_a_correct_run_passes_every_check(world, tmp_path):
    assert failed_checks(world[0] / "data", world[0] / "stage/analysis", tmp_path / "cache") == set()


SUMMARY, MATRIX, FREIGHT, HINTERLAND, ISO = (generate.SUMMARY, generate.MATRIX, generate.FREIGHT, generate.HINTERLAND, generate.MMLP_ISO)
WRONG_VALUES = {
    "column missing": (SUMMARY, lambda f: f.drop(columns="icd_straight_km"), "summary: expected columns"),
    "districts in another order": (MATRIX, swap_first_rows, "matrix: same districts and codes"),
    "district code invented": (FREIGHT, put(3, district_code=9.0), "freight: same districts and codes"),
    "population": (SUMMARY, put(1, pop_2011=2001.0), "summary: population from the estimates file"),
    "island flag": (HINTERLAND, put(2, is_island=False), "hinterland: island flag"),
    "route shorter than the straight line": (SUMMARY, put(0, icp_road_distance_km=20.0), "summary: plausible route to the nearest icp"),
    "impossible speed": (SUMMARY, put(0, icd_drive_time_hours=0.05, icd_drive_time_min=3.0), "summary: plausible route to the nearest icd"),
    "minutes and hours disagree": (SUMMARY, put(0, mmlp_drive_time_min=9.0), "summary: plausible route to the nearest mmlp"),
    "route without a name": (SUMMARY, put(0, nearest_icp_name=None), "summary: plausible route to the nearest icp"),
    "facility that does not exist": (SUMMARY, put(0, nearest_icd_name="Nowhere"), "summary: nearest icd is in its source file"),
    "straight-line distance": (SUMMARY, put(0, rail_station_straight_km=9.0), "summary: nearest rail_station is in its source file"),
    "minutes to the highway": (SUMMARY, put(0, highway_access_time_min=5.0), "summary: minutes to the highway"),
    "distance lost from the matrix": (MATRIX, put(0, road_km_to_mumbai=None), "matrix: plausible route to mumbai"),
    "road from an island": (MATRIX, put(2, drive_hours_to_mumbai=1.0, road_km_to_mumbai=60.0), "matrix: no mainland port route from an island"),
    "faster port ignored": (MATRIX, put(0, drive_hours_to_mumbai=0.2, road_km_to_mumbai=15.0), "summary: no major port is faster"),
    "port row not from the matrix": (SUMMARY, put(0, port_road_distance_km=30.0), "summary: a nearest major port repeats the matrix"),
    "freight cost": (FREIGHT, put(0, road_cost_per_ton_inr=251.3), "freight: costs recomputed"),
    "freight co2": (FREIGHT, put(0, road_co2_kg_per_ton=99.99), "freight: costs recomputed"),
    "cheapest mode": (FREIGHT, put(0, optimal_mode="Conventional Rail"), "freight: costs recomputed"),
    "port share": (HINTERLAND, put(0, primary_port_probability=17.5), "hinterland: gravity shares recomputed"),
    "hub without its catchments": (ISO, lambda f: f[f.hub_name != "M2"], "isochrones_mmlp: every source hub and threshold"),
    "status without a polygon": (ISO, shape(lambda polygon: None), "isochrones_mmlp: known status; a valid polygon"),
    "unknown status": (ISO, put(0, status="done"), "isochrones_mmlp: known status; a valid polygon"),
    "more nodes than the network piece": (ISO, put(0, reachable_node_count=99), "isochrones_mmlp: snap distance, feeder time and node counts"),
    "feeder time": (ISO, put(0, feeder_time_hours=1.0), "isochrones_mmlp: snap distance, feeder time and node counts"),
    "short drive reaching farther": (ISO, shape(lambda polygon: scale(polygon, 2, 2)), "isochrones_mmlp: a longer drive reaches more"),
}


@pytest.mark.parametrize("name, edit, expected", WRONG_VALUES.values(), ids=WRONG_VALUES)
def test_the_fast_audit_catches_a_wrong_value(staged, name, edit, expected):
    source, analysis = staged
    (edit_catchments if name.endswith(".geojson") else edit_table)(analysis, name, edit)
    failed = failed_checks(source, analysis)
    assert any(check.startswith(expected) for check in failed), failed


def test_the_fast_audit_catches_a_parquet_twin_that_differs(staged):
    source, analysis = staged
    pd.read_csv(analysis / SUMMARY).assign(highway_access_dist_km=1.0).to_parquet(analysis / generate.PARQUET, index=False)
    rewrite_manifest(analysis)
    assert failed_checks(source, analysis) == {"summary: Parquet equals CSV"}


def farther_station(frame):
    """NE gets RailB, which stands where IcdA does, instead of the nearer RailA."""
    for column in ("straight_km", "road_distance_km", "drive_time_hours", "drive_time_min"):
        frame.loc[1, f"rail_station_{column}"] = frame.loc[1, f"icd_{column}"]
    frame.loc[1, "nearest_rail_station_name"] = "RailB"


# Values that agree with each other but not with the road network: only the recomputation can tell.
WRONG_ON_THE_GRAPH = {
    "slower route": (SUMMARY, put(0, icp_drive_time_hours=0.4, icp_drive_time_min=24.0), "summary: sampled districts"),
    "second-nearest hub": (SUMMARY, farther_station, "summary: sampled districts"),
    "road access": (SUMMARY, put(0, highway_access_dist_km=0.5, highway_access_time_min=0.9), "summary: sampled districts"),
    "catchment moved": (ISO, lambda f: f.assign(geometry=[g if g is None else translate(g, 0.01) for g in f.geometry]),
                        "isochrones_mmlp: catchments recomputed"),
    "snapped to a farther road": (ISO, lambda f: f.assign(snap_feeder_km=f.snap_feeder_km + 3.5, feeder_time_hours=f.feeder_time_hours + 0.1),
                                  "isochrones_mmlp: road snaps recomputed"),
}


@pytest.mark.parametrize("name, edit, expected", WRONG_ON_THE_GRAPH.values(), ids=WRONG_ON_THE_GRAPH)
def test_only_the_full_audit_catches_a_consistent_error(staged, tmp_path, name, edit, expected):
    source, analysis = staged
    (edit_catchments if name.endswith(".geojson") else edit_table)(analysis, name, edit)
    assert failed_checks(source, analysis) == set()
    failed = failed_checks(source, analysis, tmp_path / "cache")
    assert any(check.startswith(expected) for check in failed), failed


def test_the_full_audit_catches_a_graph_other_than_the_recorded_one(staged, tmp_path):
    source, analysis = staged
    manifest = json.loads((analysis / pm.MANIFEST_FILENAME).read_text())
    manifest["graph"]["node_count"] += 1
    (analysis / pm.MANIFEST_FILENAME).write_text(json.dumps(manifest))
    assert failed_checks(source, analysis, tmp_path / "cache") == {"graph: the manifest describes the graph built from the source"}


@pytest.mark.parametrize("km, hours, ok", [
    (0.0, 0.0, True), (0.1, 0.0, True), (0.0, 0.01, False), (70.0, 1.0, True), (35.0, 1.0, True), (90.0, 1.0, True), (120.0, 1.0, False),
    (10.0, 1.0, False), (-1.0, 0.0, False), (float("inf"), 1.0, False), (None, 1.0, False), (70.0, None, False), (None, None, True)])
def test_route_plausibility_allows_only_rounding(km, hours, ok):
    assert stage4_checks.valid_routes(pd.Series([km], dtype=float), pd.Series([hours], dtype=float)).tolist() == [ok]


# ---- publication --------------------------------------------------------------------------------

def test_publish_copies_the_run_and_refuses_one_that_fails_the_audit(staged, tmp_path):
    source, analysis = staged
    target = source / "analysis"
    publication.publish(analysis, target, source_root=source, cache_dir=tmp_path / "cache")
    assert issues(source, target) == []
    before = (target / FREIGHT).read_bytes()
    edit_table(analysis, FREIGHT, put(0, road_cost_per_ton_inr=1.0))
    with pytest.raises(ValueError, match="not publishable: freight: costs recomputed"):
        publication.publish(analysis, target, source_root=source, cache_dir=tmp_path / "cache")
    assert (target / FREIGHT).read_bytes() == before


def test_compare_runs_names_what_changed_for_users(staged, tmp_path):
    new, old = staged[1], tmp_path / "old"
    shutil.copytree(new, old)
    assert publication.compare_runs(new, old) == ["all seven outputs are identical to the published run"]
    summary = pd.read_csv(old / generate.SUMMARY)
    summary.loc[0, "port_drive_time_hours"] -= 1.0
    summary.to_csv(old / generate.SUMMARY, index=False)
    costs = pd.read_csv(old / generate.FREIGHT, keep_default_na=False)
    costs.loc[1, "optimal_mode"] = "Other"
    costs.to_csv(old / generate.FREIGHT, index=False)
    lines = "\n".join(publication.compare_runs(new, old))
    assert "port_drive_time_hours: 1 slower, 0 faster, 0 lost; most slower: Pune +1.0 h" in lines
    assert "optimal_mode: 1 districts changed, e.g. NE" in lines
