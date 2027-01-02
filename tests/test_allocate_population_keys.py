"""allocate_population keys: one identity per current district and per 2011 parent."""
import importlib.util
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyarrow.parquet as pq
import pytest
from shapely import Point, box

ROOT = Path(__file__).resolve().parents[1]


def _module():
    spec = importlib.util.spec_from_file_location("allocate_population", ROOT / "scripts/analyze/allocate_population.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_uncoded_districts_get_their_own_key():
    ap = _module()
    keys = [ap.district_key("Delhi", "NAZUL", pd.NA), ap.district_key("Delhi", "SHAHDARA", pd.NA),
            ap.district_key("Jammu and Kashmir", "MIRPUR", None), ap.district_key("Jammu and Kashmir", "MUZAFFARABAD", None),
            ap.district_key("Delhi", "EAST", 78)]
    assert len(set(keys)) == 5
    assert keys[-1] == "code:78"


def test_every_current_district_has_a_distinct_key():
    ap = _module()
    districts = pd.read_parquet(ROOT / "data/administrative/india_districts_lgd.parquet",
                                columns=["state", "district", "district_code"])
    keys = [ap.district_key(s, d, c) for s, d, c in zip(districts.state, districts.district, districts.district_code)]
    assert len(set(keys)) == len(districts) == 780


def test_2011_parents_with_the_same_name_in_two_states_stay_separate():
    ap = _module()
    parents = ap.load_parents()
    assert parents.p_key.is_unique and len(parents) == 640
    for state, name in [("delhi", "east"), ("sikkim", "east"), ("bihar", "aurangabad"), ("maharashtra", "aurangabad")]:
        assert f"{state}|{name}" in set(parents.p_key)


def test_sikkim_estimates_follow_their_2011_parents():
    """Same-name pooling with Delhi's East/North/South/West gave Mangan 12,481 (North Sikkim: 43,709)."""
    est = pd.read_csv(ROOT / "data/demographic/district_population_estimates.csv").set_index(["state", "district"]).pop_2011
    sikkim = est.loc["Sikkim"]
    assert sikkim.sum() == 610577
    assert sikkim["MANGAN"] == 43709
    assert sikkim["GANGTOK"] + sikkim["PAKYONG"] == 283583


def test_state_groups_cover_the_2011_and_current_names():
    ap = _module()
    assert ap.group_key("Telangana") == ap.group_key("Andhra Pradesh") == "andhra pradesh"
    assert ap.group_key("Ladakh") == "jammu and kashmir"
    # The Census table already uses the current DNH&DD name; it must land in the same group
    assert ap.group_key("Dadra and Nagar Haveli and Daman and Diu") == ap.group_key("Daman and Diu") == "dadra group"
    assert ap.group_key("Kerala") == "kerala"


def _census_rows():
    """2011 district P with sub-districts 1-4 and town residents under none, and its neighbour Q."""
    return pd.DataFrame(
        [("P", "00001", False, 100, 0, 100), ("P", "00002", False, 200, 0, 200), ("P", "00003", False, 50, 0, 50),
         ("P", "00004", False, 40, 30, 10), ("P", "99999", True, 90, 90, 0), ("Q", "00005", False, 70, 0, 70)],
        columns=["p_key", "census_subdistrict_code", "is_non_subdistrict_area", "population", "urban_population", "rural_population"])


def test_a_2011_sub_district_is_placed_by_the_map_then_by_the_directory():
    ap = _module()
    polygons = pd.DataFrame({"code": ["00001", "00002", "00005", "00005"], "dkey": ["a", "far", "far", "q"], "polygon": [0, 1, 2, 3]})
    directory = pd.DataFrame({"code": ["00001", "00002", "00003"], "dkey": ["b", "b", "far"]})
    touching = {("P", "a"), ("P", "b"), ("Q", "q")}
    out = ap.place_subdistricts(_census_rows(), polygons, directory, touching).set_index("census_subdistrict_code")
    assert out.dkey["00001"] == "a" and out.polygon["00001"] == 0      # the map wins over the directory
    assert out.dkey["00002"] == "b" and out.polygon["00002"] == -1     # its polygon lies elsewhere: a wrong number
    assert pd.isna(out.dkey["00003"]) and pd.isna(out.dkey["00004"])   # the directory names a district that never touched P
    assert pd.isna(out.dkey["99999"])                                  # never a place of its own
    assert out.dkey["00005"] == "q" and out.polygon["00005"] == 3      # two polygons with one number: the one that fits


def test_residents_without_a_place_follow_the_land():
    ap = _module()
    census = _census_rows().assign(dkey=pd.array(["a", "b", "a", None, None, "q"], dtype="string"), polygon=[0, 1, 2, -1, -1, 3])
    land = pd.DataFrame([("P", "a", True, False, 1.0), ("P", "b", True, False, 3.0),       # town land in polygons with a 2011 number
                         ("P", "a", False, False, 500.0), ("P", "b", False, False, 100.0),
                         ("P", "b", True, True, 2.0), ("P", "b", False, True, 5.0),         # and in a new one, in b
                         ("Q", "q", False, False, 10.0)], columns=["p_key", "dkey", "town", "free", "km2"])
    out = ap.add_up(census, land)
    # Sub-district 4 (40 residents) can only be the new polygon in b. The 90 town residents go by all town land, 1 : 5.
    assert out.residents.round(6).to_dict() == {"a": 100 + 50 + 90 / 6, "b": 200 + 40 + 90 * 5 / 6, "q": 70}
    assert out.certain.round(6).to_dict() == {"a": 150, "b": 240, "q": 70}
    assert out.residents.sum() == census.population.sum()


def test_residents_are_never_dropped_for_want_of_land():
    ap = _module()
    land = pd.DataFrame({"p_key": ["P"], "dkey": ["a"], "km2": [1.0], "town": [False]})
    with pytest.raises(SystemExit, match="no land"):
        ap.spread(pd.Series({"P": 10, "Q": 5}), land, land.km2 > 0)
    # Town residents of a 2011 district without town land go by its other land.
    assert ap.spread(pd.Series({"P": 10}), land, land.town, ~land.town).residents.tolist() == [10]


def test_rounding_keeps_every_group_total():
    ap = _module()
    out = ap.whole_numbers(pd.Series([1.4, 1.3, 1.3, 7.0, 2.5, 2.5]), pd.Series(["x", "x", "x", "y", "z", "z"]))
    assert out.tolist() == [2, 1, 1, 7, 3, 2]


def test_scaling_is_joint_per_group_and_matches_each_target():
    ap = _module()
    df = pd.DataFrame({"state": ["Andhra Pradesh", "Telangana", "Dadra and Nagar Haveli and Daman and Diu", "Kerala", "Goa"],
                       "pop_2011": [60.0, 40.0, 50.0, 30.0, 10.0]})
    targets = pd.Series({"andhra pradesh": 200.0, "dadra and nagar haveli and daman and diu": 75.0, "kerala": 30.0})
    out = ap.scale_to_state_totals(df, targets).set_index("state").pop_2011
    assert out["Andhra Pradesh"] + out["Telangana"] == 200.0 and out["Andhra Pradesh"] == 120.0  # shared target, shares kept
    assert out["Dadra and Nagar Haveli and Daman and Diu"] == 75.0  # was left unscaled before the fix
    assert out["Kerala"] == 30.0 and out["Goa"] == 10.0  # no target: unchanged


def test_committed_estimates_match_the_census_total_of_every_state():
    ap, est, census = _committed()
    assert est.pop_2011.sum() == census.Population.sum() == ap.OFFICIAL_TOTAL
    ours = est.pop_2011.groupby(est.state.map(ap.group_key)).sum()
    assert ours.to_dict() == census.Population.groupby(census.state.map(ap.group_key)).sum().to_dict()


def test_new_districts_have_their_published_residents():
    """Area and village shares gave Palghar 5.9 million, Visakhapatnam 0.27 million and Hyderabad 3.4 million."""
    _, est, _ = _committed()
    people = est.set_index(["state", "district"]).pop_2011
    published = {("Maharashtra", "PALGHAR"): 2990116, ("Maharashtra", "THANE"): 8070032,   # palghar.gov.in; Thane is the rest of 11,060,148
                 ("Andhra Pradesh", "Visakhapatnam"): 1959544, ("Telangana", "HYDERABAD"): 3943323}
    assert {k: people[k] for k in published} == published
    # Shared out by land: within 10% (Tripura at a Glance 2015-16: 918,200; Census recast for Paschim Bardhaman: 2,882,031).
    assert abs(people["Tripura", "WEST TRIPURA"] / 918200 - 1) < 0.1
    assert abs(people["West Bengal", "PASCHIM BARDDHAMAN"] / 2882031 - 1) < 0.1


def test_chennai_has_the_taluks_it_took_from_tiruvallur():
    """4% of Tiruvallur's land, 40% of its residents: by area alone the district counted as unchanged."""
    _, est, _ = _committed()
    rows = est.set_index(["state", "district"])
    assert rows.method["Tamil Nadu", "TIRUVALLUR"] == rows.method["Tamil Nadu", "CHENNAI"] == "subdistrict_census"
    assert rows.pop_2011["Tamil Nadu", "TIRUVALLUR"] == 3728104 - 906580 - 596156  # less Ambattur and Madhavaram
    assert rows.pop_2011["Tamil Nadu", "CHENNAI"] > 6_100_000


def test_few_districts_are_left_to_land_shares():
    _, est, _ = _committed()
    by_land = est[est.method == "land_share"]
    assert set(by_land.state) == {"West Bengal", "Tripura", "Delhi"} and len(by_land) <= 14
    assert by_land[by_land.state == "Delhi"].district.tolist() == ["NAZUL"]  # the bed of the Yamuna
    assert set(est.method) == {"census2011", "village_census", "subdistrict_census", "land_share"}
    # No one is counted where nobody was: only Nazul and the two districts the Census could not reach.
    assert set(est[est.pop_2011 == 0].district) == {"NAZUL", "MIRPUR", "MUZAFFARABAD"}


def _committed():
    ap = _module()
    est = pd.read_csv(ROOT / "data/demographic/district_population_estimates.csv")
    census = pd.read_csv(ROOT / "data/demographic/census2011_district_key_indicators.csv")
    return ap, est, census


def test_village_populations_count_only_in_their_own_state():
    """One Himachal Pradesh village inside Ambala's outline gave the district 1,560 residents (Census: 1,128,350)."""
    ap, est, census = _committed()
    carries = {slug for slug, f in ap.village_files().items() if "population_2011" in pq.read_schema(f).names}
    used = {state.lower().replace(" ", "_") for state in est[est.method == "village_census"].state}
    assert used == carries and len(carries) == 9
    people = est.set_index(["state", "district"]).pop_2011
    assert people["Haryana", "AMBALA"] == 1128350
    # North Tripura of 2011 is today's North Tripura and Unakoti.
    assert people["Tripura", "NORTH TRIPURA"] + people["Tripura", "UNAKOTI"] == 693947


def test_a_village_counts_where_most_of_its_land_lies():
    """Imphal's town area has its middle in a gap between two districts, and its 83,737 residents were lost."""
    ap = _module()
    districts = gpd.GeoDataFrame({"dkey": ["west", "east"]}, geometry=[box(0, 0, 10, 10), box(11, 0, 20, 10)])
    villages = gpd.GeoDataFrame(geometry=[
        box(1, 1, 2, 2),            # inside one district
        box(8, 4, 14, 6),           # middle in the gap, 2 of its 6 km in the west and 3 in the east
        box(-3, 1, 1, 2),           # across the state line: its middle lies in no district of the state
        box(30, 1, 31, 2),          # an islet: no district holds any of it
        box(10.2, 1, 10.4, 2),      # wholly in the gap
        Point(15, 5).buffer(0.1),
    ])
    assert ap.districts_of(villages, districts).tolist() == ["west", "east", "west", "east", "west", "east"]


def test_residents_that_got_lost_are_not_scaled_away():
    """Without the two places of Imphal the other districts of Manipur were raised by 3.2% to reach the state's total."""
    ap = _module()
    group = pd.Series(["manipur", "manipur", "goa"])
    small = ap.scaling(pd.Series([100.0, 200.0, 50.0]), pd.Series([100.03, 200.06, 50.0]), group)
    assert small.round(6).to_dict() == {"manipur": 1.0003}
    with pytest.raises(SystemExit, match=r"have no district.*manipur.*1\.0324"):
        ap.scaling(pd.Series([100.0, 200.0, 50.0]), pd.Series([103.24, 206.48, 50.0]), group)
    # A district without residents says nothing about the factor.
    assert ap.scaling(pd.Series([0.0, 200.0, 50.0]), pd.Series([0.0, 200.0, 50.0]), group).empty


def test_the_imphal_valley_has_its_residents():
    """Census 2011: the sub-district Jiribam has 43,838 residents; Imphal's town area belongs to Imphal East."""
    _, est, _ = _committed()
    manipur = est[est.state == "Manipur"].set_index("district").pop_2011
    assert abs(manipur["JIRIBAM"] - 43838) < 10
    assert manipur["IMPHAL EAST"] == 378239 and manipur["IMPHAL WEST"] == 535391
    assert manipur.sum() == 2855794


def test_the_audit_notices_residents_without_a_district():
    """What was published before: the state's total was right, and 89,442 residents of Imphal were spread over the others."""
    from scripts.audit.audit_all import residents_placed_differently
    _, est, _ = _committed()
    today = residents_placed_differently(ROOT / "data", est)
    assert len(today) == 9 and max(today.values()) < 0.0125
    est["pop_2011"] = est.pop_2011.astype(float)
    manipur, lost = est.state == "Manipur", 89442
    est.loc[manipur & (est.district == "IMPHAL EAST"), "pop_2011"] -= lost
    est.loc[manipur, "pop_2011"] *= 2855794 / (2855794 - lost)
    assert abs(est.pop_2011[manipur].sum() - 2855794) < 1
    assert residents_placed_differently(ROOT / "data", est)["Manipur"] > 0.025       # the audit stops at 0.02


def test_a_census_figure_is_the_figure_of_one_2011_district():
    """`census2011` rows were area shares: Karimnagar carried 14% of its 2011 district under that label."""
    ap, est, census = _committed()
    figures = census.groupby(census.state.map(ap.group_key)).Population.agg(set)
    rows = est[est.method == "census2011"]
    assert len(rows) > 300
    wrong = [(r.state, r.district, r.pop_2011) for r in rows.itertuples() if r.pop_2011 not in figures[ap.group_key(r.state)]]
    assert not wrong
    # No 2011 district is continued by two of today's.
    assert not rows.assign(group=rows.state.map(ap.group_key)).duplicated(["group", "pop_2011"]).any()
    assert est.set_index(["state", "district"]).method["Telangana", "KARIMNAGAR"] == "subdistrict_census"


def test_unchanged_means_each_holds_nine_tenths_of_the_other():
    ap = _module()
    pairs = pd.DataFrame(
        [("same", "p1", 95.0, 1.00), ("sliver", "p1", 5.0, 0.10),    # p1 lives on in `same`
         ("part", "p2", 60.0, 1.00), ("rest", "p2", 40.0, 1.00),     # p2 was split
         ("merged", "p3", 50.0, 0.50), ("merged", "p4", 50.0, 0.50),   # two 2011 districts became one
         ("most", "p5", 94.0, 1.00), ("carved", "p5", 6.0, 1.00)],     # p5 lost a small new district
        columns=["dkey", "p_key", "inter_area", "area_frac_of_current"])
    pairs["p_pop"] = pairs.p_key.map({"p1": 1000, "p2": 2000, "p3": 300, "p4": 400, "p5": 500})
    assert ap.unchanged_districts(pairs).to_dict() == {"same": 1000}


def test_a_district_that_gave_or_took_a_sub_district_is_not_unchanged():
    ap = _module()
    pairs = pd.DataFrame([("a", "p1", 100.0, 1.0), ("b", "p2", 96.0, 0.96), ("b", "p3", 4.0, 0.04), ("c", "p3", 96.0, 1.0), ("d", "p4", 9.0, 1.0)],
                         columns=["dkey", "p_key", "inter_area", "area_frac_of_current"])
    pairs["p_pop"] = pairs.p_key.map({"p1": 1, "p2": 2, "p3": 3, "p4": 4})
    assert ap.unchanged_districts(pairs).to_dict() == {"a": 1, "b": 2, "c": 3, "d": 4}
    placed = pd.DataFrame({"p_key": ["p1", "p2", "p3", "p3"], "dkey": pd.array(["a", "b", "b", None], dtype="string")})
    # One sub-district of p3 lies in b: neither b nor c is the old district, and one without a place says nothing.
    assert ap.unchanged_districts(pairs, placed).to_dict() == {"a": 1, "d": 4}


def test_scaling_keeps_census_figures_and_shares_out_the_rest():
    ap = _module()
    df = pd.DataFrame({"state": ["Haryana"] * 3, "method": ["census2011", "land_share", "land_share"], "pop_2011": [100.0, 30.0, 10.0]})
    out = ap.scale_to_state_totals(df, pd.Series({"haryana": 180.0}))
    assert out.pop_2011.tolist() == [100.0, 60.0, 20.0]
