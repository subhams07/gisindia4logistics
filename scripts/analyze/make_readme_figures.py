"""
scripts/analyze/make_readme_figures.py
Generate the README hero maps (light and dark variants) and the social card into docs/img/.

Maps (780 current LGD districts, EPSG:7755, state outlines overlaid):
1. readme_rail_access_{light,dark}.png - median straight-line distance from a
   district's villages to the nearest railway station
   (``rail_station_median_km`` in data/analysis/india_district_access_summary.csv).
2. readme_icd_drive_{light,dark}.png - drive time along the National Highway
   network to the nearest inland container depot
   (``icd_drive_time_hours`` in data/analysis/nh_district_travel_time_summary.csv).
3. social_preview.png (1280 x 640) - the README banner and the GitHub social
   preview: layer counts read from the data, and the rail map in teal.

Colour: Koraput × Ganjam (South Odisha) cartographic palette — two 5-class
sequential ramps with fixed, human-readable classes (not quantiles):
  * Rail access: Kotpad Aal (GI-tagged madder dye on unbleached cotton).
  * ICD drive time: Gopalpur Sea (Bay of Bengal / Rushikulya coastal teal).
Island districts / districts without a value get a warm neutral stone grey with
its own legend entry. Every map carries the boundary disclaimer.

Joins (all on LGD ``district_code``, scoped by state)
------------------------------------------------------
* Rail map: ``india_district_access_summary.csv`` joined on (state,
  district_code). Its villages are assigned to the current LGD district polygon
  they fall in (scripts/analyze/nearest_facility.py), so the codes match this
  layer one-to-one; the script refuses to draw if they do not.
* ICD map: ``nh_district_travel_time_summary.csv`` joined on (state,
  district_code); island districts have no road route.
* Polygons with a null code (Nazul, Mirpur, Muzaffarabad) fall back to an exact
  normalised (state, district) name match. Joins stay state-scoped so a
  cross-state code collision can never paint the wrong district. Nothing is guessed:
  unmatched polygons are drawn grey and reported.
* No-data polygons are drawn first, valued polygons on top, so a no-data
  polygon can never hide a valued one if polygons ever overlap; on the rail
  map valued polygons are drawn in ascending village count.

Usage: python scripts/analyze/make_readme_figures.py [--out-dir docs/img]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import geopandas as gpd  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402
from matplotlib.colors import to_rgba  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
from scripts.clean.standardize import national_highways_only  # noqa: E402

DATA_DIR = REPO_ROOT / "data"
DEFAULT_OUT = REPO_ROOT / "docs" / "img"

# Inter where installed; the card is laid out for a font of about its width
_INSTALLED = {f.name for f in font_manager.fontManager.ttflist}
plt.rcParams["font.family"] = [f for f in ("Inter", "Segoe UI", "Arial", "DejaVu Sans") if f in _INSTALLED]

PROJ_EPSG = 7755
FOOTER_LINES = (
    "Source: GISIndia4Logistics committed data. Boundaries indicative "
    "(Survey of India ABDB), not authoritative depictions.",
    "Map data \u00a9 OpenStreetMap contributors (ODbL).",
)

# Koraput × Ganjam (South Odisha) sequential ramps, 5 classes, index 0 = smallest values.
# Light mode (Kotpad unbleached cotton #faf6ee): light -> dark = small -> large.
# Dark mode (Iron-mordant obsidian #171514): larger values = lighter/brighter ("more ink").
RAMPS = {
    "kotpad_aal": {
        "light": ["#f4e8dc", "#dfaa8f", "#c15b47", "#8f2d27", "#4d1716"],
        "dark": ["#4d1716", "#8f2d27", "#c15b47", "#df9d7a", "#f3dec9"],
    },
    "gopalpur_sea": {
        "light": ["#dcecef", "#8cc1cc", "#2e788e", "#1e5468", "#10313e"],
        "dark": ["#143a49", "#1e5468", "#2e788e", "#7fb8c4", "#d4eaee"],
    },
}
THEMES = {
    "light": dict(surface="#faf6ee", text="#1b1917", muted="#6b6158", nodata="#dcd3c6"),
    "dark": dict(surface="#171514", text="#f5efe2", muted="#b5aa9d", nodata="#4a423c"),
}

SOCIAL_BINS = ["< 5 km", "5–10 km", "10–20 km", "20–40 km", "≥ 40 km"]

# Fixed class breaks (lower-inclusive: 5 falls in "5-10", 40 in ">=40").
MAPS = {
    "rail_access": dict(
        stem="readme_rail_access",
        ramp="kotpad_aal",
        title="How far is the nearest railway station?",
        subtitle="Median straight-line distance from each district's villages to the nearest station",
        legend_title="Median distance, km",
        bins=[5, 10, 20, 40],
        labels=["<5", "5–10", "10–20", "20–40", "≥40"],
        nodata_label="No data",
    ),
    "icd_drive": dict(
        stem="readme_icd_drive",
        ramp="gopalpur_sea",
        title="Drive time to the nearest ICD / CFS",
        subtitle="Estimated National Highway drive time from each district to its nearest inland container depot or CFS",
        legend_title="Drive time, hours",
        bins=[2, 4, 6, 8],
        labels=["<2", "2–4", "4–6", "6–8", "≥8"],
        nodata_label="No road route",
    ),
}

FIG_W, FIG_H, DPI = 8, 9, 150


# --------------------------------------------------------------------------
# Loading and joining
# --------------------------------------------------------------------------
def norm_code(s: pd.Series) -> pd.Series:
    """Normalise float/int/str LGD codes to nullable Int64 (fails on non-integers)."""
    num = pd.to_numeric(s, errors="coerce")
    if ((num.dropna() % 1) != 0).any():
        raise ValueError("district_code contains non-integer values")
    return num.astype("Int64")


def load_data():
    districts = gpd.read_parquet(DATA_DIR / "administrative" / "india_districts_lgd.parquet")
    states = gpd.read_parquet(DATA_DIR / "administrative" / "india_states_lgd.parquet")
    travel = pd.read_csv(DATA_DIR / "analysis" / "nh_district_travel_time_summary.csv")
    districts = districts.reset_index(drop=True)
    districts["district_code"] = norm_code(districts["district_code"])
    travel["district_code"] = norm_code(travel["district_code"])
    return districts, states, travel


def join_on_code(districts: gpd.GeoDataFrame, table: pd.DataFrame, cols: list[str], label: str) -> pd.DataFrame:
    """``cols`` of ``table`` per polygon, joined on (state, district_code); exact name fallback if code is null."""
    print(f"\n[join] {label} -> district polygons")
    for name, df in (("polygons", districts), (label, table)):
        codes = df["district_code"].dropna()
        dup = codes[codes.duplicated(keep=False)]
        print(f"  {name}: {len(df)} rows, {df['district_code'].isna().sum()} null code(s), "
              f"{dup.nunique()} duplicated code(s) {sorted(dup.unique().tolist())}")
    key_t = table.dropna(subset=["district_code"])  # null-code rows are resolved by name below
    if key_t.duplicated(["state", "district_code"]).any():
        raise SystemExit(f"(state, district_code) is not unique in the {label}; refusing to guess")
    merged = districts[["state", "district", "district_code"]].merge(
        key_t[["state", "district", "district_code"] + cols],
        on=["state", "district_code"], how="left", suffixes=("", "_t"), validate="m:1",
    )
    # null-code polygons stay unmatched in the merge above; resolve them by exact (state, district) name
    nocode = districts["district_code"].isna()
    matched_code = int((~nocode & merged["district_t"].notna()).sum())
    name_ok = 0
    for i in districts.index[nocode]:
        hit = table[(table["state"] == districts.at[i, "state"])
                    & (table["district"] == districts.at[i, "district"])
                    & table["district_code"].isna()]
        if len(hit) == 1:
            merged.loc[i, ["district_t"] + cols] = hit.iloc[0][["district"] + cols].values
            name_ok += 1
        else:
            merged.loc[i, ["district_t"] + cols] = [np.nan] * (len(cols) + 1)
    unmatched = int(merged["district_t"].isna().sum())
    print(f"  matched by (state, district_code): {matched_code}/{(~nocode).sum()} coded polygons")
    print(f"  matched by exact (state, district) name (null-code polygons): {name_ok}/{nocode.sum()}")
    print(f"  unmatched polygons: {unmatched}")
    print(f"  {label} rows not used: {len(table) - matched_code - name_ok}")
    mism = merged[(merged["district_t"].notna()) & (merged["district"] != merged["district_t"])]
    print(f"  name mismatches between code-matched pairs (sanity): {len(mism)}")
    if len(mism):
        raise SystemExit(f"{len(mism)} code-matched rows of the {label} name a different district; refusing to draw")
    return merged


def join_travel(districts: gpd.GeoDataFrame, travel: pd.DataFrame) -> pd.Series:
    """icd_drive_time_hours per polygon; islands have no road route."""
    merged = join_on_code(districts, travel, ["icd_drive_time_hours", "is_island"], "travel table")
    out = merged["icd_drive_time_hours"].astype(float)
    island = merged["is_island"].astype("boolean").fillna(False).astype(bool)
    out[island] = np.nan  # islands: no road route
    print(f"  island districts (no road route): {int(island.sum())}; NaN total after join: {int(out.isna().sum())}")
    return out


def join_access(districts: gpd.GeoDataFrame) -> tuple[pd.Series, pd.Series]:
    """(rail_station_median_km, villages) per polygon from the national access summary."""
    summary = pd.read_csv(DATA_DIR / "analysis" / "india_district_access_summary.csv")
    summary = summary[summary["district"] != "__STATE__"].copy()
    summary["district_code"] = norm_code(summary["district_code"])
    merged = join_on_code(districts, summary, ["rail_station_median_km", "villages"], "access summary")
    vals = merged["rail_station_median_km"].astype(float)
    nvill = merged["villages"].astype(float).fillna(0)
    for st, dn in (("Gujarat", "DEVBHUMI DWARKA"), ("Maharashtra", "DHULE")):
        for i in districts.index[(districts["state"] == st) & (districts["district"].str.upper() == dn)]:
            print(f"  check {st} / {dn} (code {districts.at[i, 'district_code']}): "
                  + (f"median {vals[i]:.2f} km from {int(nvill[i])} villages" if nvill[i] else "no value (no-data)"))
    return vals, nvill


# --------------------------------------------------------------------------
# Plotting
# --------------------------------------------------------------------------
def classify(values: pd.Series, bins: list[float]) -> np.ndarray:
    """Class index 0..4 (lower-inclusive breaks); -1 where the value is NaN."""
    v = values.to_numpy(dtype=float)
    cls = np.digitize(np.nan_to_num(v), bins, right=False)
    cls[np.isnan(v)] = -1
    return cls


def render(districts_p: gpd.GeoDataFrame, states_p: gpd.GeoDataFrame, classes: np.ndarray,
           spec: dict, theme: str, out_path: Path, order: pd.Series | None = None) -> None:
    th, ramp = THEMES[theme], RAMPS[spec["ramp"]][theme]
    colors = [th["nodata"] if c < 0 else ramp[c] for c in classes]
    fig = plt.figure(figsize=(FIG_W, FIG_H), dpi=DPI, facecolor=th["surface"])
    ax = fig.add_axes([0.03, 0.075, 0.94, 0.79])
    ax.set_facecolor(th["surface"])
    # No-data polygons first, valued polygons on top (never paint grey over a value);
    # valued polygons in ascending ``order`` so overlapping duplicates show the better-supported one.
    nodata = classes < 0
    for mask, z in ((nodata, 1), (~nodata, 2)):
        if mask.any():
            idx = np.flatnonzero(mask)
            if order is not None and z == 2:
                idx = idx[np.argsort(order.to_numpy()[idx], kind="stable")]
            districts_p.iloc[idx].plot(ax=ax, color=[colors[k] for k in idx],
                                       edgecolor=th["surface"], linewidth=0.07, zorder=z)
    states_p.plot(ax=ax, facecolor="none", edgecolor=to_rgba(th["muted"], 0.6), linewidth=0.35, zorder=3)
    xmin, ymin, xmax, ymax = districts_p.total_bounds
    padx, pady = (xmax - xmin) * 0.01, (ymax - ymin) * 0.01
    ax.set_xlim(xmin - padx, xmax + padx)
    ax.set_ylim(ymin - pady, ymax + pady)
    ax.set_aspect("equal")
    ax.set_axis_off()

    handles = [Patch(facecolor=ramp[i], edgecolor=th["surface"], label=lab)
               for i, lab in enumerate(spec["labels"])]
    if (classes < 0).any():
        handles.append(Patch(facecolor=th["nodata"], edgecolor=th["surface"], label=spec["nodata_label"]))
    leg = ax.legend(handles=handles, title=spec["legend_title"], loc="lower left",
                    bbox_to_anchor=(0.035, 0.07), bbox_transform=fig.transFigure, frameon=False, fontsize=9, title_fontsize=9,
                    handlelength=1.6, handleheight=1.1, labelspacing=0.45, alignment="left")
    for t in leg.get_texts():
        t.set_color(th["text"])
    leg.get_title().set_color(th["text"])
    leg.get_title().set_fontweight("bold")

    fig.text(0.05, 0.955, spec["title"], ha="left", va="center", fontsize=14,
             fontweight="bold", color=th["text"])
    fig.text(0.05, 0.923, spec["subtitle"], ha="left", va="center", fontsize=8.5, color=th["muted"])
    for k, line in enumerate(FOOTER_LINES):
        fig.text(0.05, 0.036 - 0.018 * k, line, ha="left", va="center", fontsize=6.6, color=th["muted"])

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=DPI, facecolor=th["surface"],
                metadata={"Software": None},
                pil_kwargs={"optimize": True})
    plt.close(fig)


def social_counts(districts: gpd.GeoDataFrame) -> list[tuple[str, str, str]]:
    """(value, label, colour) of the card's tiles, read from the committed layers."""
    summary = pd.read_csv(DATA_DIR / "analysis" / "india_district_access_summary.csv", usecols=["district", "villages"])
    villages = int(summary.loc[summary["district"] != "__STATE__", "villages"].sum())
    roads = pd.read_parquet(DATA_DIR / "roads" / "india_nh_network.parquet", columns=["gap_fill"])
    segments = len(national_highways_only(roads))  # without the gap_fill routing links
    return [
        (f"{len(districts):,}", "LGD districts · all 36 States/UTs", "#efc562"),
        (f"{villages:,}", "Survey of India village polygons", "#7fb8c4"),
        (f"{segments:,}", "National Highway segments", "#df8a70"),
        ("Python · API · MCP", "SDK, CLI, REST and AI agent tools", "#efc562"),
    ]


def render_social(districts_p: gpd.GeoDataFrame, classes: np.ndarray, order: pd.Series,
                  tiles: list[tuple[str, str, str]], out_path: Path) -> None:
    """The 1280 x 640 card. Positions are in pixels from the top left."""
    from matplotlib.patches import FancyBboxPatch, Rectangle

    w, h = 1280, 640
    th, ramp = THEMES["dark"], RAMPS["gopalpur_sea"]["dark"]
    fig = plt.figure(figsize=(w / 100, h / 100), dpi=100, facecolor=th["surface"])
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, w)
    ax.set_ylim(h, 0)
    ax.set_axis_off()

    def px(points: float) -> float:
        return points * 0.72  # font size in px -> pt at 100 dpi

    def box(x, y, bw, bh, face, edge, radius):
        ax.add_patch(FancyBboxPatch((x, y), bw, bh, boxstyle=f"round,pad=0,rounding_size={radius}",
                                    facecolor=face, edgecolor=edge, linewidth=1))

    strip = np.linspace(0, 1, 256).reshape(-1, 1)
    cmap = matplotlib.colors.LinearSegmentedColormap.from_list("strip", ["#b5423c", "#d99a3a", "#2e788e"])
    ax.imshow(strip, extent=(0, 9, h, 0), cmap=cmap, aspect="auto", zorder=1)

    box(68, 66, 426, 34, "#2a201a", "#d99a3a", 17)
    ax.text(281, 84, "OPEN GEOSPATIAL & LOGISTICS PLATFORM · INDIA", ha="center", va="center",
            fontsize=px(15), fontweight="bold", color="#efc562")
    ax.text(68, 168, "GISIndia4Logistics", ha="left", va="center", fontsize=px(60), fontweight="bold", color=th["text"])
    for k, line in enumerate(("LGD-coded boundaries, geodesic highway routing,",
                              "intermodal freight cost & port-catchment models.")):
        ax.text(68, 224 + 32 * k, line, ha="left", va="center", fontsize=px(23), color=th["muted"])
    for k, (value, label, colour) in enumerate(tiles):
        x, y = 68 + 304 * (k % 2), 304 + 102 * (k // 2)
        box(x, y, 287, 86, "#201c1a", "#3a332d", 10)
        ax.text(x + 18, y + 35, value, ha="left", va="center", fontsize=px(29 if value[0].isdigit() else 24),
                fontweight="bold", color=colour)
        ax.text(x + 18, y + 66, label, ha="left", va="center", fontsize=px(15), color=th["muted"])
    ax.plot([68, 659], [545, 545], color="#3a332d", linewidth=1)
    ax.text(68, 569, "github.com/subhams07/gisindia4logistics · MIT code, mixed data licences", ha="left", va="center",
            fontsize=px(15), color=th["muted"])
    ax.text(68, 594, "Boundaries indicative (Survey of India ABDB), not authoritative. Map data © OpenStreetMap contributors, DataMeet.", ha="left",
            va="center", fontsize=px(12), color=th["muted"])

    m = fig.add_axes([700 / w, 1 - 600 / h, 560 / w, 570 / h])
    idx = np.flatnonzero(classes >= 0)
    idx = idx[np.argsort(order.to_numpy()[idx], kind="stable")]
    nodata = np.flatnonzero(classes < 0)
    for part, colors in ((nodata, th["nodata"]), (idx, [ramp[c] for c in classes[idx]])):
        if len(part):
            districts_p.iloc[part].plot(ax=m, color=colors, edgecolor=th["surface"], linewidth=0.15)
    m.set_aspect("equal")
    m.set_axis_off()

    top = fig.add_axes([0, 0, 1, 1])
    top.set_xlim(0, w)
    top.set_ylim(h, 0)
    top.set_axis_off()
    top.text(975, 452, "Nearest railway station", ha="left", va="center", fontsize=px(14), fontweight="bold", color=th["text"])
    top.text(975, 470, "Median over a district's villages", ha="left", va="center", fontsize=px(11.5), color=th["muted"])
    for k, label in enumerate(SOCIAL_BINS):
        top.add_patch(Rectangle((975, 484 + 20 * k), 18, 13, facecolor=ramp[k], edgecolor="#55717a", linewidth=0.5))
        top.text(1002, 491 + 20 * k, label, ha="left", va="center", fontsize=px(13), color=th["text"])

    logo = plt.imread(DEFAULT_OUT / "logo" / "icon-512.png")
    lax = fig.add_axes([1140 / w, 1 - 140 / h, 122 / w, 122 / h])
    lax.imshow(logo)
    lax.set_axis_off()
    fig.savefig(out_path, dpi=100, facecolor=th["surface"], metadata={"Software": None}, pil_kwargs={"optimize": True})
    plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUT,
                    help="output directory (default: docs/img)")
    args = ap.parse_args()
    out_dir = args.out_dir if args.out_dir.is_absolute() else (Path.cwd() / args.out_dir)

    districts, states, travel = load_data()
    sys.stdout.reconfigure(errors="replace")  # a Windows console cannot print every label
    print(f"[load] districts={len(districts)} states={len(states)} travel={len(travel)}")
    rail, rail_villages = join_access(districts)
    values = {"rail_access": rail, "icd_drive": join_travel(districts, travel)}
    orders = {"rail_access": rail_villages, "icd_drive": None}
    districts_p = districts.to_crs(PROJ_EPSG)
    states_p = states.to_crs(PROJ_EPSG)

    written = []
    print("\n[summary]")
    for key, spec in MAPS.items():
        v = values[key]
        cls = classify(v, spec["bins"])
        counts = [int((cls == i).sum()) for i in range(5)]
        nodata = int((cls < 0).sum())
        print(f"  {spec['title']}")
        for lab, n in zip(spec["labels"], counts):
            print(f"    {lab:>7}: {n}")
        print(f"    {spec['nodata_label']}: {nodata}   (total {sum(counts) + nodata})")
        print(f"    national median of district values (unweighted, n={int(v.notna().sum())}): {v.median():.2f}")
        for theme in ("light", "dark"):
            path = out_dir / f"{spec['stem']}_{theme}.png"
            render(districts_p, states_p, cls, spec, theme, path, order=orders[key])
            written.append(path)
    social = out_dir / "social_preview.png"
    tiles = social_counts(districts)
    print("  social card:", " | ".join(value for value, _, _ in tiles))
    render_social(districts_p, classify(rail, MAPS["rail_access"]["bins"]), rail_villages, tiles, social)
    written.append(social)
    print("\n[files]")
    for p in written:
        print(f"  {p}  {p.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main()
