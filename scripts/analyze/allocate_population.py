"""Census 2011 residents of today's districts.

Census 2011 counted 640 districts; there are 780 today. A district gets its residents in the first of these ways
that applies (column `method`):

village_census      In nine states the village files carry the Census 2011 residents of every village: their sum. It
                    follows today's borders even where only some villages moved, so it also replaces the Census figure
                    of a district that looks unchanged (72 villages of Upper Subansiri are in Kamle today).
census2011          The district continues one 2011 district (see UNCHANGED): the Census figure of that district.
subdistrict_census  The sum of the 2011 sub-districts that lie in it today, for at least nine tenths of its residents.
land_share          Less than that. The Census lists some residents under no sub-district (West Bengal's towns), and
                    some sub-districts no longer exist (Tripura's blocks). These residents are shared out over the
                    successors of their 2011 district: town residents by town land, the others by the other land.

LGD took over the Census 2011 numbers of the sub-districts, so the number of a current sub-district polygon says which
2011 sub-district it continues, and its place says in which district that is today. A sub-district that was itself
divided after 2011 counts whole where the old one lies.

How good this is (2027-01-01): in Andhra Pradesh, Maharashtra and West Bengal the new districts come out within 0.1% of
the published figures where they consist of whole sub-districts, and within 10% where town residents had to be shared
out. In the nine states with village figures, which have the most sub-districts divided since 2011, the sums of
sub-districts are 4.7% off (median of the 110 divided districts), but one in three is over 10% off and nearly one in four
over 20%; the area and village shares used before were 16% off. In Tripura land shares are up to a third off. More in
section 5 of docs/model_assumptions.md.

Every state's total is its Census total (states divided or joined after 2011 together).

Output: data/demographic/district_population_estimates.csv. Run scripts/fetch/build_population_projections.py after it:
it adds the 2026 column.

Usage: python scripts/analyze/allocate_population.py
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "clean"))
from standardize import DATA_DIR  # noqa: E402
from village_files import village_files  # noqa: E402

PROJ = "ESRI:102028"  # Asia South Albers equal-area: shares of land need an equal-area CRS
OFFICIAL_TOTAL = 1_210_854_977
OUT = DATA_DIR / "demographic" / "district_population_estimates.csv"
SUBDISTRICT_POLYGONS = DATA_DIR / "administrative" / "india_subdistricts_lgd.parquet"
SUBDISTRICT_DIRECTORY = DATA_DIR / "administrative" / "lgd_subdistricts.csv"
SUBDISTRICT_CENSUS = DATA_DIR / "demographic" / "census2011_subdistrict_key_indicators.csv"
# A current district continues a 2011 district when each holds at least this share of the other's area; the outlines
# of the two sources differ by a few per cent even where nothing changed. Below 0.90 real divisions begin (Dimapur
# without Chumoukedima). Area alone is not enough: the taluks that Chennai took from Tiruvallur in 2018 are 4% of its
# land and 40% of its residents, so no sub-district may have moved either.
UNCHANGED = 0.90
# Below this share of whole sub-districts a figure is called an estimate by land.
WHOLE = 0.90
# The residents of the villages agree with the Census total of every state within 0.03%. A state that is further off than
# this has lost villages on the way, and scaling it up would hide that.
FAR_OFF = 0.001
# Nazul is 25 km2 of the bed and banks of the Yamuna in Delhi. No sub-district lies in it; the people who do live there
# are counted in the districts on both sides.
WITHOUT_RESIDENTS = frozenset({"name:Delhi|NAZUL"})
# How the village files mark towns. A partly urban village is mostly countryside.
TOWN = frozenset({"urban", "fullyurban", "fully_urban", "urb", "fu"})


def norm(s: str) -> str:
    s = re.sub(r"\s+", " ", str(s).lower().strip())
    s = re.sub(r"\s*\([^)]*\)", "", s)
    for a, b in (("&", "and"), ("orissa", "odisha"), ("uttaranchal", "uttarakhand"),
                 ("pondicherry", "puducherry"), ("nct of ", ""),
                 (" district", ""), ("twenty four", "24"), (" - ", "-"), (" -", "-"), ("- ", "-")):
        s = s.replace(a, b)
    return s.replace(" ", "")  # space-insensitive matching


def load_parents() -> gpd.GeoDataFrame:
    """The 640 districts of 2011: outline, residents and their number in the Census tables (`p_code`)."""
    d11 = gpd.read_file(DATA_DIR / "administrative" / "india_districts.geojson")
    census = pd.read_csv(DATA_DIR / "demographic" / "census2011_district_key_indicators.csv")
    census = census[["state", "district", "census_district_code", "Population"]].rename(
        columns={"district": "name", "census_district_code": "p_code"})
    census["key"] = list(zip(census.state.str.lower(), census.name.map(norm)))
    # "Khandwa (East Nimar)" is also found as "eastnimar"
    second = census[census.name.str.contains(r"\([^)]+\)")].copy()
    second["key"] = [(state.lower(), norm(re.search(r"\(([^)]+)\)", name).group(1)))
                     for state, name in zip(second.state, second.name)]
    census = pd.concat([census, second[~second.key.isin(census.key)].drop_duplicates("key")], ignore_index=True)
    d11["key"] = list(zip(d11.state.str.lower(), d11.district.map(norm)))
    merged = d11.merge(census[["key", "p_code", "Population"]], on="key", how="left", suffixes=("", "_c"))
    if merged.Population.isna().any():
        raise SystemExit(f"2011 districts without a Census row: {sorted(merged.district[merged.Population.isna()])}")
    merged = merged.to_crs(PROJ)
    merged["geometry"] = merged.geometry.make_valid()
    # The layer's district_key is the normalised name alone; ten names are shared by districts of two states
    # (Aurangabad, Bilaspur, Bijapur, Hamirpur, Pratapgarh, Raigarh, and Delhi's and Sikkim's East, North, South, West).
    merged["district_key"] = merged.state.str.lower() + "|" + merged.district_key.astype(str)
    if merged.district_key.duplicated().any():
        raise SystemExit(f"duplicate 2011 parent keys: {sorted(merged.district_key[merged.district_key.duplicated()])}")
    return merged[["state", "district", "district_key", "p_code", "Population", "geometry"]].rename(
        columns={"state": "p_state", "district": "p_district", "district_key": "p_key", "Population": "p_pop"})


def district_key(state, district, code) -> str:
    """One identity per current district: the LGD code (unique nationally), or
    state + name for the four districts without one (Delhi's Nazul and Shahdara,
    J&K's Mirpur and Muzaffarabad). Grouping by (state, district_code) pooled
    each state's uncoded districts into a single group."""
    return f"code:{int(code)}" if pd.notna(code) else f"name:{state}|{district}"


def load_current() -> gpd.GeoDataFrame:
    """Today's 780 districts with their identity (`dkey`)."""
    current = gpd.read_file(DATA_DIR / "administrative" / "india_districts_lgd.geojson").to_crs(PROJ)
    current["geometry"] = current.geometry.make_valid()
    current["district_code"] = pd.to_numeric(current["district_code"], errors="coerce").astype("Int64")
    current["dkey"] = [district_key(s, d, c) for s, d, c in zip(current.state, current.district, current.district_code)]
    if current.dkey.duplicated().any():
        raise SystemExit(f"duplicate district identities: {sorted(current.dkey[current.dkey.duplicated()])}")
    return current[["state", "district", "district_code", "dkey", "geometry"]]


# Current states that share one Census 2011 target: AP+Telangana, J&K+Ladakh,
# DNH+DD (2011 had Dadra and Nagar Haveli, and Daman and Diu, separately).
STATE_GROUPS = {"telangana": "andhra pradesh", "andhra pradesh": "andhra pradesh",
                "dadra and nagar haveli and daman and diu": "dadra group",
                "ladakh": "jammu and kashmir", "jammu and kashmir": "jammu and kashmir",
                "dadra and nagar haveli": "dadra group", "daman and diu": "dadra group"}


def group_key(state: str) -> str:
    """The Census 2011 state group a (current or 2011) state belongs to."""
    return STATE_GROUPS.get(state.lower(), state.lower())


def successors(current: gpd.GeoDataFrame, parents: gpd.GeoDataFrame) -> pd.DataFrame:
    """Every pair of a current and a 2011 district that share land: dkey, p_key, p_pop, inter_area and the share of
    the current district (`area_frac_of_current`). Strips where the two sources draw a border differently are left
    out: pairs across a state line, and pairs that are under 2% of both districts."""
    pairs = gpd.overlay(current, parents, how="intersection", keep_geom_type=True)
    pairs["inter_area"] = pairs.area
    whole = parents.set_index("p_key").area
    of_parent = pairs.inter_area / pairs.p_key.map(whole)
    of_current = pairs.inter_area / pairs.groupby("dkey").inter_area.transform("sum")
    same_state = pairs.state.map(group_key) == pairs.p_state.map(group_key)
    pairs = pd.DataFrame(pairs.drop(columns="geometry"))[same_state & ~((of_parent < 0.02) & (of_current < 0.02))]
    pairs["area_frac_of_current"] = pairs.inter_area / pairs.groupby("dkey").inter_area.transform("sum")
    return pairs.reset_index(drop=True)


def load_subdistricts(parents: pd.DataFrame) -> pd.DataFrame:
    """The Census 2011 rows of all sub-districts, with the 2011 district (`p_key`) they belong to. Rows with
    `is_non_subdistrict_area` hold the residents that the Census lists under no sub-district."""
    census = pd.read_csv(SUBDISTRICT_CENSUS, dtype={"census_subdistrict_code": "string"})
    census["p_key"] = census.census_district_code.map(dict(zip(parents.p_code, parents.p_key)))
    residents = census.groupby("p_key").population.sum().reindex(parents.p_key)
    if census.p_key.isna().any() or (residents.to_numpy() != parents.p_pop.to_numpy()).any():
        raise SystemExit("the sub-districts of a 2011 district do not add up to its residents")
    return census


def place_subdistricts(census: pd.DataFrame, polygons: pd.DataFrame, directory: pd.DataFrame,
                       touching: set[tuple[str, str]]) -> pd.DataFrame:
    """Where each 2011 sub-district lies today: `dkey` (missing if unknown) and `polygon`, its row in the polygon layer.

    `polygons` has code (Census 2011 number), dkey and polygon; `directory` has code and dkey. The map wins, as it is
    the map that says where today's districts are; the directory can already list a later division. A place counts only
    if that district shares land with the 2011 district: four polygons carry the number of a sub-district far away.
    """
    on_map: dict[str, list] = {}
    for code, dkey, polygon in zip(polygons.code, polygons.dkey, polygons.polygon):
        on_map.setdefault(code, []).append((dkey, polygon))
    listed = dict(zip(directory.code, directory.dkey))
    found = []
    for p_key, code, none in zip(census.p_key, census.census_subdistrict_code, census.is_non_subdistrict_area):
        spot = (None, -1)
        if not none:
            spot = next((s for s in on_map.get(code, []) if (p_key, s[0]) in touching), spot)
            if spot[0] is None and (p_key, listed.get(code)) in touching:
                spot = (listed[code], -1)
        found.append(spot)
    return census.assign(dkey=pd.array([d for d, _ in found], dtype="string"), polygon=[p for _, p in found])


def unchanged_districts(pairs: pd.DataFrame, placed: pd.DataFrame | None = None) -> pd.Series:
    """The Census 2011 population of every current district that continues one 2011 district, by dkey.

    `pairs` are the overlaps of current and 2011 districts. The share of the 2011 district is measured on the part
    that current districts cover: the outlines of islands and coasts differ (Lakshadweep: 4% covered). A 2011
    district from which a second district mainly comes was split, however small that district is. So was one with a
    sub-district (`placed`) that lies in another district today, and that other district is not the old one either.
    """
    share = pairs.inter_area / pairs.groupby("p_key").inter_area.transform("sum")
    mainly_from = pairs[pairs.area_frac_of_current >= 0.5].groupby("p_key").dkey.nunique()
    same = pairs[(pairs.area_frac_of_current >= UNCHANGED) & (share >= UNCHANGED) & (pairs.p_key.map(mainly_from) == 1)]
    if placed is not None:
        known = placed[placed.dkey.notna()]
        home = dict(zip(same.p_key, same.dkey))
        old = dict(zip(same.dkey, same.p_key))
        moved = known[[home.get(p, d) != d or old.get(d, p) != p for p, d in zip(known.p_key, known.dkey)]]
        same = same[~same.p_key.isin(moved.p_key) & ~same.dkey.isin(moved.dkey)]
    return same.set_index("dkey").p_pop


def spread(residents: pd.Series, land: pd.DataFrame, *masks: pd.Series) -> pd.DataFrame:
    """Residents per 2011 district shared out over its successors, in proportion to their land.

    `land` has p_key, dkey and km2; the first mask under which a 2011 district has land decides. Returns p_key, dkey,
    residents and `share` (1 where only one successor comes in question).
    """
    left, parts = residents[residents > 0], []
    for mask in masks:
        part = land[mask & land.p_key.isin(left.index)].groupby(["p_key", "dkey"], as_index=False).km2.sum()
        if part.empty:
            continue
        part["share"] = part.km2 / part.groupby("p_key").km2.transform("sum")
        part["residents"] = part.share * part.p_key.map(left)
        parts.append(part[["p_key", "dkey", "residents", "share"]])
        left = left[~left.index.isin(part.p_key)]
    if len(left):
        raise SystemExit(f"no land for the residents of {sorted(left.index)}")
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["p_key", "dkey", "residents", "share"])


def add_up(census: pd.DataFrame, land: pd.DataFrame) -> pd.DataFrame:
    """Residents per current district from the placed sub-districts and the shares of the rest.

    Residents of a sub-district that is nowhere on the map belong to land that no placed sub-district holds: the
    mandals that replaced Visakhapatnam (Urban) have new numbers. Returns, by dkey, `residents` and `certain`: the part
    that comes from whole sub-districts or has only one possible place.
    """
    here = census[census.dkey.notna()]
    parts = [pd.DataFrame({"p_key": here.p_key, "dkey": here.dkey, "residents": here.population.astype(float), "share": 1.0})]
    rest = census[census.dkey.isna()]
    for outside, rows in rest.groupby("is_non_subdistrict_area"):
        for column, kind in (("urban_population", land.town), ("rural_population", ~land.town)):
            masks = (kind, land.km2 > 0) if outside else (land.free & kind, land.free, kind, land.km2 > 0)
            parts.append(spread(rows.groupby("p_key")[column].sum(), land, *masks))
    parts = pd.concat([p for p in parts if len(p)], ignore_index=True)
    parts["certain"] = parts.residents.where(parts.share > 0.999, 0.0)
    return parts.groupby("dkey")[["residents", "certain"]].sum()


def districts_of(villages: gpd.GeoDataFrame, districts: gpd.GeoDataFrame) -> np.ndarray:
    """The `dkey` of the district that holds most of each village's land, or of the nearest one if none holds any.

    `districts` are those of the state that lists the villages: their residents were counted there, also where the
    outlines of two states disagree. One point per village is not enough: that of Imphal's town area in Imphal East, with
    83,737 residents, lies in a gap between two districts.
    """
    outlines, shapes = np.asarray(districts.geometry), np.asarray(villages.geometry)
    tree = shapely.STRtree(outlines)
    village, district = tree.query(shapes, predicate="intersects")
    pairs = pd.DataFrame({"village": village, "district": district, "land": 0.0})
    shared = pairs.village.duplicated(keep=False)
    pairs.loc[shared, "land"] = shapely.area(shapely.intersection(shapes[pairs.village[shared]], outlines[pairs.district[shared]]))
    most = pairs.sort_values("land", ascending=False, kind="stable").drop_duplicates("village")
    chosen = np.full(len(shapes), -1)
    chosen[most.village] = most.district
    outside = chosen < 0
    if outside.any():
        chosen[outside] = tree.nearest(shapes[outside])
    return districts.dkey.to_numpy()[chosen]


def survey(current: gpd.GeoDataFrame, parents: gpd.GeoDataFrame, polygons: gpd.GeoDataFrame
           ) -> tuple[pd.DataFrame, pd.Series, pd.Series]:
    """What the village files say: land per p_key, dkey, sub-district polygon and kind (`town`), in km2; the number of
    villages per dkey; and the Census 2011 residents per dkey in the states whose file carries them.

    Land and counts go by the village's representative point, residents by `districts_of`. The files' own district
    codes mix Census, LGD and older numbers, so they are not used.
    """
    slug = current.state.str.lower().str.replace(" ", "_")
    land, counts, residents = [], [], []
    for state, path in village_files().items():
        villages = gpd.read_parquet(path).to_crs(PROJ)
        points = gpd.GeoDataFrame({"km2": villages.area / 1e6}, geometry=villages.representative_point(), crs=PROJ)
        points["town"] = villages.village_category.astype("string").str.lower().str.replace(" ", "").isin(TOWN).fillna(False).astype(bool)
        for name, areas in (("dkey", current), ("p_key", parents), ("polygon", polygons)):
            points = gpd.sjoin(points, areas[[name, "geometry"]], predicate="within", how="left").drop(columns="index_right")
            points = points[~points.index.duplicated(keep="first")]
        counts.append(points.dkey.dropna())
        land.append(points.groupby(["p_key", "dkey", "polygon", "town"], dropna=False, as_index=False).km2.sum())
        if "population_2011" in villages:
            # Only the state's own districts: the sum replaces a district's figure, and one Himachal Pradesh village
            # across the state line gave Ambala 1,560 residents instead of 1.1 million.
            residents.append(villages.population_2011.groupby(districts_of(villages, current[slug == state])).sum())
    counts = pd.concat(counts)
    residents = pd.concat(residents) if residents else pd.Series(dtype=float)
    return pd.concat(land, ignore_index=True).dropna(subset=["p_key", "dkey"]), counts.groupby(counts).size(), residents


def scale_to_state_totals(df: pd.DataFrame, census_state_totals: pd.Series) -> pd.DataFrame:
    """Scale each state group JOINTLY to its Census 2011 total (AP+TG share one
    target, so do J&K+Ladakh and DNH+DD; per-state scaling would double-count).
    `census_state_totals` is indexed by lower-case 2011 state name; groups with
    no target or no population are left unscaled. Census figures stay as they
    are; the other districts of the group share what is left of its total."""
    totals = census_state_totals.copy()
    totals.index = totals.index.map(group_key)
    totals = totals.groupby(level=0).sum()
    df = df.copy()
    df["group"] = df.state.map(group_key)
    scaled = []
    for g, grp in df.groupby("group"):
        known = grp.method.eq("census2011") if "method" in grp else pd.Series(False, index=grp.index)
        tot = grp.pop_2011[~known].sum()
        tgt = totals.get(g)
        if tot > 0 and tgt:
            rest = tgt - grp.pop_2011[known].sum()
            if rest <= 0:
                raise SystemExit(f"{g}: the Census figures of unchanged districts leave nothing for the others")
            grp = grp.copy()
            grp["pop_2011"] = grp.pop_2011.where(known, grp.pop_2011 * rest / tot)
        scaled.append(grp)
    return pd.concat(scaled, ignore_index=True)


def scaling(before: pd.Series, after: pd.Series, group: pd.Series) -> pd.Series:
    """What each state group was scaled by, for the groups where that is not 1. Stops if residents were lost."""
    factor = (after / before).groupby(group).agg(lambda f: f[f.sub(1).abs().idxmax()] if f.notna().any() else 1.0)
    factor = factor[factor.sub(1).abs() > 1e-9]
    if (factor.sub(1).abs() > FAR_OFF).any():
        raise SystemExit("the residents of these states do not add up to the Census, so some have no district: "
                         f"{factor[factor.sub(1).abs() > FAR_OFF].round(4).to_dict()}")
    return factor


def whole_numbers(values: pd.Series, groups: pd.Series) -> pd.Series:
    """Rounded so that every group keeps its total: the largest fractions are rounded up."""
    down = np.floor(values.round(6))
    missing = (values.groupby(groups).sum().round() - down.groupby(groups).sum()).astype(int)
    rank = (values - down).groupby(groups).rank(method="first", ascending=False)
    return (down + (rank <= groups.map(missing))).astype("int64")


def main() -> None:
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args()
    parents, current = load_parents(), load_current()
    print(f"2011 districts: {len(parents)} | current: {len(current)}")
    pairs = successors(current, parents)
    touching = set(zip(pairs.p_key, pairs.dkey))

    polygons = gpd.read_parquet(SUBDISTRICT_POLYGONS).to_crs(PROJ)
    polygons["geometry"] = polygons.geometry.make_valid()
    polygons["polygon"] = range(len(polygons))
    inside = gpd.sjoin(gpd.GeoDataFrame(polygons[["polygon"]], geometry=polygons.representative_point(), crs=PROJ),
                       current[["dkey", "geometry"]], predicate="within").drop_duplicates("polygon")
    polygons["dkey"] = polygons.polygon.map(inside.set_index("polygon").dkey)
    # Codes such as 04521N001 are carve-outs without a 2011 number of their own.
    polygons["code"] = polygons.sub_district_code.astype("string").where(lambda s: s.str.fullmatch(r"\d+").fillna(False)).str.zfill(5)
    directory = pd.read_csv(SUBDISTRICT_DIRECTORY, dtype="string").dropna(subset=["census2011_code"])
    directory = pd.DataFrame({"code": directory.census2011_code, "dkey": "code:" + directory.district_code})

    census = load_subdistricts(parents)
    census = place_subdistricts(census, polygons.dropna(subset=["code", "dkey"]), directory, touching)
    lost = census[census.dkey.isna() & ~census.is_non_subdistrict_area]
    print(f"2011 sub-districts found in a current district: {int(census.dkey.notna().sum()):,}; "
          f"not found: {len(lost)} with {lost.population.sum():,} residents; "
          f"residents under no sub-district: {census.population[census.is_non_subdistrict_area].sum():,}")

    land, villages, village_residents = survey(current, parents, polygons)
    figures = unchanged_districts(pairs, census)
    # A 2011 district that lives on is used up: a strip where the outlines disagree gives nothing to its neighbours.
    # (Only its successor shares land with a sub-district of it, by the rule above.)
    continued = set(pairs.p_key[pairs.dkey.isin(figures.index) & (pairs.area_frac_of_current >= UNCHANGED)])
    open_land = land[[pair in touching for pair in zip(land.p_key, land.dkey)]]
    open_land = open_land[~open_land.p_key.isin(continued) & ~open_land.dkey.isin(figures.index)]
    open_land = open_land.assign(free=~open_land.polygon.isin(set(census.polygon)))
    sums = add_up(census[~census.p_key.isin(continued)], open_land)

    df = pd.DataFrame(current.drop(columns="geometry"))
    df["pop_2011"] = df.dkey.map(figures).astype(float).fillna(df.dkey.map(sums.residents))
    df.loc[df.dkey.isin(WITHOUT_RESIDENTS) & df.pop_2011.isna(), "pop_2011"] = 0.0
    df["method"] = np.where(df.dkey.isin(figures.index), "census2011",
                            np.where(df.dkey.map(sums.certain) >= WHOLE * df.pop_2011, "subdistrict_census", "land_share"))
    carried = df.dkey.isin(village_residents.index)
    df.loc[carried, "pop_2011"] = df.dkey[carried].map(village_residents).astype(float)
    df.loc[carried, "method"] = "village_census"
    df["villages"] = df.dkey.map(villages).fillna(0).astype(int)
    if df.pop_2011.isna().any():
        raise SystemExit(f"districts without residents: {df.district[df.pop_2011.isna()].tolist()}")

    totals = parents.groupby(parents.p_state.str.lower()).p_pop.sum()
    before = df.set_index("dkey").pop_2011
    df = scale_to_state_totals(df, totals)
    after = df.set_index("dkey")
    print("scaled to the state total (village figures do not quite add up to it):")
    print(scaling(before, after.pop_2011, after.group).round(5).to_string())
    df["pop_2011"] = whole_numbers(df.pop_2011, df.group)
    if len(df) != len(current) or df.pop_2011.sum() != OFFICIAL_TOTAL:
        raise SystemExit(f"{len(df)} of {len(current)} districts with {df.pop_2011.sum():,} residents")
    print("estimates by land:")
    print(df[df.method == "land_share"].nlargest(40, "pop_2011")[["state", "district", "pop_2011"]].to_string(index=False))

    out = df[["state", "district", "district_code", "pop_2011", "method", "villages"]].sort_values(["state", "district"])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(OUT, index=False, lineterminator="\n")
    print(f"\nWrote {len(out)} districts, {out.pop_2011.sum():,} residents -> {OUT}")
    print("methods:", out.method.value_counts().to_dict())


if __name__ == "__main__":
    main()
