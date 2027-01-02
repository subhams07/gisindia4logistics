"""
scripts/analyze/plot_logistics_maps.py
Static cartographic PNG renderers for GISIndia4Logistics:

1. render_route_map         — Highway route with optional DFC & OSM toll plaza overlays + India inset
2. render_isochrone_map     — Drive-time isochrone bands for all 22 commercial ports & 20 MMLPs
3. render_port_catchment_map — District-level Huff gravity port catchment & contestability map
4. render_hub_network_map   — Hub-network assignment map with spider lines & 2026 pop share
5. render_study_map         — Places of a planning study by outcome, with the links between them

All outlines use Survey of India official political boundaries (india_states_lgd /
india_districts_lgd), labelled indicative. Display uses EPSG:7755; areas are measured
in ESRI:102028 (equal-area) and distances use WGS84 geodesic (pyproj.Geod).
Thread-safe: shares plot_villages.RENDER_LOCK and never imports matplotlib.pyplot.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
import functools
import hashlib
import io
import json
import math
from pathlib import Path
import re
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
from matplotlib import font_manager, rc_context
from matplotlib.lines import Line2D
from matplotlib.patches import Patch, Rectangle
from PIL import Image
from pyproj import Geod, Transformer
from shapely.geometry import LineString, Point, box

from scripts.analyze import producer_io
from scripts.analyze.plot_villages import RENDER_LOCK, map_figure, safe_filename_component, write_whole
from scripts.clean.name_words import named_by, words
from scripts.clean.port_names import port_label
from scripts.clean.standardize import DATA_DIR, clean_state_name

# --------------------------------------------------------------------------- #
# Koraput x Ganjam palette & shared cartographic constants
# --------------------------------------------------------------------------- #

SURFACE = "#faf6ee"
MAP_WATER = "#ebf0f1"
STATE_FILL = "#f1eadc"
STATE_EDGE = "#a89f94"
DISTRICT_EDGE = "#cfc5b5"
BORDER = "#5A5248"
TEXT = "#1b1917"
MUTED = "#6b6158"
NODATA = "#dcd3c6"

TEAL = "#1E5468"
MOSS = "#3E5C45"
GOLD = "#D99B38"
CLAY = "#C15B47"
MAROON = "#7D2434"

DISPLAY_CRS = "EPSG:7755"   # Display only; never measure distances or areas in EPSG:7755.
EQUAL_AREA_CRS = "ESRI:102028"
MAX_PNG_BYTES = 950_000

ISOCHRONE_STYLES: dict[float, dict[str, Any]] = {
    24.0: {"facecolor": "#C15B47", "edgecolor": "#8f3b2b", "alpha": 0.28, "lw": 0.9},
    12.0: {"facecolor": "#D99B38", "edgecolor": "#9c6b1c", "alpha": 0.36, "lw": 1.0},
    8.0: {"facecolor": "#3E5C45", "edgecolor": "#28402e", "alpha": 0.46, "lw": 1.1},
    4.0: {"facecolor": "#1E5468", "edgecolor": "#10313e", "alpha": 0.62, "lw": 1.2},
}

# Accessible categorical palette harmonised with Koraput x Ganjam (12 distinct + Other)
CATCHMENT_PALETTE = [
    "#1E5468",  # Gopalpur teal
    "#C15B47",  # Laterite clay
    "#3E5C45",  # Deomali moss
    "#D99B38",  # Kewda gold
    "#7D2434",  # Berhampur maroon
    "#2E788E",  # Coastal blue
    "#8B6B4E",  # Teak brown
    "#6F8E5B",  # Sage green
    "#B85A3A",  # Terracotta
    "#4B4E73",  # Indigo slate
    "#A3485A",  # Rose ochre
    "#4E8C7F",  # Estuary jade
]
OTHER_COLOR = "#9E9589"

SOI_FOOTER = (
    "Boundaries: Survey of India ABDB, indicative; not an authoritative depiction of India's boundaries."
)
OSM_FOOTER = (
    "Source: GISIndia4Logistics. Road-derived layers use OpenStreetMap data © OpenStreetMap contributors (ODbL)."
)

# Concise display labels for major & commercial ports on crowded national maps
SHORT_PORT_LABELS: dict[str, str] = {
    "Deendayal Port (Kandla)": "Kandla",
    "Mumbai Port": "Mumbai",
    "Jawaharlal Nehru Port (JNPT/Navi Mumbai)": "JNPT",
    "Mormugao Port": "Mormugao",
    "New Mangalore Port": "New Mangalore",
    "Cochin Port": "Cochin",
    "V.O. Chidambaranar Port (Tuticorin)": "Tuticorin",
    "Chennai Port": "Chennai",
    "Kamarajar Port (Ennore)": "Ennore",
    "Visakhapatnam Port": "Vizag",
    "Paradip Port": "Paradip",
    "Kolkata Port (Syama Prasad Mookerjee Port) incl. Haldia Dock Complex": "Kolkata/Haldia",
    "Mundra Port": "Mundra",
    "Pipavav Port": "Pipavav",
    "Hazira Port": "Hazira",
    "Dahej Port": "Dahej",
    "Dhamra Port": "Dhamra",
    "Gangavaram Port": "Gangavaram",
    "Krishnapatnam Port": "Krishnapatnam",
    "Karaikal Port": "Karaikal",
    "Vizhinjam International Seaport": "Vizhinjam",
    "Kattupalli Port": "Kattupalli",
}

_GEOD = Geod(ellps="WGS84")
_TO_DISPLAY = Transformer.from_crs("EPSG:4326", DISPLAY_CRS, always_xy=True)


# --------------------------------------------------------------------------- #
# Shared helpers
# --------------------------------------------------------------------------- #


def _data_dir(store: Any) -> Path:
    return Path(getattr(store, "data_dir", DATA_DIR))


def _norm_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").casefold())


def _district_key(state: Any, code: Any, name: Any) -> tuple:
    """(state, LGD code), or (state, name) for the few uncoded districts. Never name alone."""
    state_norm = str(state or "").strip().casefold()
    try:
        if code is not None and not isinstance(code, bool) and not pd.isna(code):
            return (state_norm, int(float(code)))
    except (TypeError, ValueError):
        pass
    return (state_norm, str(name or "").strip().casefold())


def _load_admin_layer(data_dir: Path, stem: str, columns: list[str] | None = None) -> gpd.GeoDataFrame:
    """Load Survey of India official LGD state or district boundaries."""
    admin_dir = data_dir / "administrative"
    pq = admin_dir / f"{stem}.parquet"
    if pq.is_file():
        cols = (columns + ["geometry"]) if columns else None
        gdf = gpd.read_parquet(pq, columns=cols)
    else:
        gj = admin_dir / f"{stem}.geojson"
        if not gj.is_file():
            raise FileNotFoundError(f"Missing Survey of India boundary layer: {pq}")
        gdf = gpd.read_file(gj)
        if columns:
            gdf = gdf[[c for c in columns if c in gdf.columns] + ["geometry"]]
    if gdf.crs is None:
        gdf = gdf.set_crs(4326)
    elif gdf.crs.to_epsg() != 4326:
        gdf = gdf.to_crs(4326)
    return gdf


def _read_table(data_dir: Path, rel_csv: str) -> pd.DataFrame | None:
    p_csv = data_dir / rel_csv
    p_pq = p_csv.with_suffix(".parquet")
    if p_pq.is_file() and (not p_csv.is_file() or p_pq.stat().st_mtime_ns >= p_csv.stat().st_mtime_ns):
        return pd.read_parquet(p_pq)
    if p_csv.is_file():
        return pd.read_csv(p_csv)
    return None


def _geodesic_km(lon1, lat1, lon2, lat2) -> np.ndarray:
    """WGS84 geodesic distance in km; accepts scalars or broadcastable arrays."""
    arrays = np.broadcast_arrays(*(np.asarray(a, dtype=float) for a in (lon1, lat1, lon2, lat2)))
    _, _, metres = _GEOD.inv(*(a.ravel() for a in arrays))
    return (np.asarray(metres, dtype=float) / 1000.0).reshape(arrays[0].shape)


def _add_footer(fig, lines: tuple[str, ...]) -> None:
    """Stamp the indicative-boundary note, the attribution and the date the map was drawn."""
    lines = (*lines[:-1], f"{lines[-1]} Drawn {date.today():%d %B %Y}.")
    for i, line in enumerate(lines):
        fig.text(
            0.015,
            0.012 + 0.017 * (len(lines) - 1 - i),
            line,
            fontsize=6.2,
            color=MUTED,
        )


def _save_under_limit(
    fig,
    output_path: Path,
    max_bytes: int = MAX_PNG_BYTES,
    *,
    facecolor: str = SURFACE,
    initial_dpi: int = 160,
) -> int:
    """Save a matplotlib Figure as PNG guaranteed to be <= ``max_bytes`` and clear it."""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    data = _png_under_limit(fig, max_bytes, facecolor=facecolor, initial_dpi=initial_dpi)
    write_whole(output_path, data)
    return len(data)


def _own_name(stem: str, settings: Any) -> str:
    """A file name for these settings alone, so that a what-if map does not overwrite the one it is compared with."""
    mark = hashlib.sha256(json.dumps(settings, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:8]
    return f"{stem}_{mark}.png"


def _slug(name: str) -> str:
    """What a place gives to the name of a file. A name without any Latin letter gives nothing."""
    try:
        return safe_filename_component(name)[:28]
    except ValueError:
        return "place"


@functools.lru_cache(maxsize=1)
def _letters() -> frozenset[int]:
    """The characters that the font of the maps has, in its normal and its bold cut."""
    cuts = [font_manager.get_font(font_manager.findfont(font_manager.FontProperties(weight=w))).get_charmap() for w in ("normal", "bold")]
    return frozenset(cuts[0]) & frozenset(cuts[1])


def _legible(name: str, otherwise: str, longest: int = 80) -> str:
    """Somebody's own name as a map can show it: on one line, cut if it is endless, and ``otherwise`` when the font lacks a letter of it.

    Names in Devanagari and other scripts would come out as a row of empty boxes.
    """
    name = " ".join(str(name).split())
    if not name or not _letters().issuperset(map(ord, name)):
        return otherwise
    return name if len(name) <= longest else name[:longest - 1].rstrip() + "…"


def _png_under_limit(fig, max_bytes: int = MAX_PNG_BYTES, *, facecolor: str = SURFACE, initial_dpi: int = 160) -> bytes:
    """The figure as PNG bytes; the figure is cleared.

    Steps DPI down gently if needed; falls back to PIL resize + palette quantization
    so every emitted map stays safely under the 1 MB client limit while remaining crisp.
    """
    try:
        dpi = initial_dpi
        data = b""
        while dpi >= 72:
            buf = io.BytesIO()
            fig.savefig(buf, format="png", bbox_inches="tight", facecolor=facecolor, dpi=dpi, pad_inches=0.18)
            data = buf.getvalue()
            if len(data) <= max_bytes:
                break
            dpi = int(round(dpi * 0.78)) if int(round(dpi * 0.78)) >= 72 else (71 if dpi > 72 else 0)
            if dpi == 0:
                break

        if len(data) > max_bytes:
            with Image.open(io.BytesIO(data)) as src:
                img = src.convert("RGB")
            for max_px, colors in ((1600, 256), (1400, 192), (1200, 128), (1000, 96)):
                candidate = img.copy()
                candidate.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                candidate.quantize(colors=colors, method=Image.Quantize.MEDIANCUT).save(
                    buf, format="PNG", optimize=True
                )
                data = buf.getvalue()
                if len(data) <= max_bytes:
                    break

        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise RuntimeError("Rendered output is not a valid PNG")
        if len(data) > max_bytes:
            raise RuntimeError(f"Unable to compress PNG below {max_bytes:,} bytes (got {len(data):,})")
        return data
    finally:
        fig.clear()


# The frame for all of India in DISPLAY_CRS: 68.09 to 97.42 E and 6.75 to 37.08 N, with 60 km around it.
INDIA_VIEW = (2_758_000.0, 2_117_000.0, 5_739_000.0, 5_505_000.0)


def _viewport_display_bounds(
    minx: float, miny: float, maxx: float, maxy: float, pad_fraction: float = 0.16, min_pad_deg: float = 0.65
) -> tuple[float, float, float, float]:
    """Compute padded viewport bounds in EPSG:7755 from a WGS84 bounding box.

    A frame with more than 60% of India's width or height becomes ``INDIA_VIEW``: such a map reads as a map of India, and
    must not leave out the north of Ladakh or the north-east.
    """
    dx = max(maxx - minx, 0.2)
    dy = max(maxy - miny, 0.2)
    pad_x = max(min_pad_deg, dx * pad_fraction)
    pad_y = max(min_pad_deg, dy * pad_fraction)
    b_wgs = box(minx - pad_x, miny - pad_y, maxx + pad_x, maxy + pad_y)
    corners = list(b_wgs.exterior.coords)
    xs, ys = _TO_DISPLAY.transform([c[0] for c in corners], [c[1] for c in corners])
    x0, y0, x1, y1 = float(min(xs)), float(min(ys)), float(max(xs)), float(max(ys))
    west, south, east, north = INDIA_VIEW
    if max((x1 - x0) / (east - west), (y1 - y0) / (north - south)) > 0.6:
        return INDIA_VIEW
    return x0, y0, x1, y1


def _legend_corner(view: tuple[float, float, float, float], otherwise: str) -> str:
    """In a map of India only the upper right corner has neither land nor islands that a legend would hide."""
    return "upper right" if view == INDIA_VIEW else otherwise


def _short_port_name(full_name: str) -> str:
    if full_name in SHORT_PORT_LABELS:
        return SHORT_PORT_LABELS[full_name]
    cleaned = re.sub(r"\s*Port\b.*", "", full_name).strip()
    return cleaned or full_name[:18]


def _coerce_location_ref(store: Any, ref: Any) -> dict[str, Any]:
    """Normalize a string, dict, or Pydantic LocationReference for routing_facade."""
    from server.services import logistics_insights as li

    if hasattr(ref, "model_dump"):
        ref = ref.model_dump(mode="python")
    if isinstance(ref, str):
        text = ref.strip()
        if not text:
            raise ValueError("Location string must be non-empty")
        return {"type": "place", "query": text}
    if isinstance(ref, dict):
        if ref.get("type") == "district" and isinstance(ref.get("district"), str):
            return li.canonical_location(store, ref)
        return dict(ref)
    raise ValueError(f"Unsupported location reference type: {type(ref).__name__}")


def _match_tolls_within_m(
    route_coords: list[list[float]], toll_df: pd.DataFrame | None, max_distance_m: float = 1000.0
) -> pd.DataFrame:
    """Return OSM toll plazas within ``max_distance_m`` (local AEQD) of a WGS84 polyline."""
    if toll_df is None or len(route_coords) < 2:
        return pd.DataFrame(columns=["name", "latitude", "longitude", "distance_m"])
    if not {"latitude", "longitude"}.issubset(toll_df.columns):
        return pd.DataFrame(columns=["name", "latitude", "longitude", "distance_m"])

    pts = toll_df.dropna(subset=["latitude", "longitude"]).copy()
    if pts.empty:
        return pd.DataFrame(columns=["name", "latitude", "longitude", "distance_m"])

    lons = np.array([c[0] for c in route_coords], dtype=float)
    lats = np.array([c[1] for c in route_coords], dtype=float)
    pad_deg = max_distance_m / 90_000.0 + 0.02
    cand = pts[
        pts["longitude"].astype(float).between(lons.min() - pad_deg, lons.max() + pad_deg)
        & pts["latitude"].astype(float).between(lats.min() - pad_deg, lats.max() + pad_deg)
    ].copy()
    if cand.empty:
        return cand

    # Local azimuthal equidistant projection centered on route midpoint gives <0.01% error
    mid_lon, mid_lat = float(lons.mean()), float(lats.mean())
    aeqd = f"+proj=aeqd +lat_0={mid_lat:.6f} +lon_0={mid_lon:.6f} +datum=WGS84 +units=m +no_defs"
    to_local = Transformer.from_crs("EPSG:4326", aeqd, always_xy=True)
    line_local = gpd.GeoSeries([LineString(route_coords)], crs=4326).to_crs(aeqd).iloc[0]
    cx, cy = to_local.transform(cand["longitude"].to_numpy(dtype=float), cand["latitude"].to_numpy(dtype=float))
    dists = np.array([line_local.distance(Point(x, y)) for x, y in zip(cx, cy)], dtype=float)
    cand["distance_m"] = dists
    return cand[cand["distance_m"] <= max_distance_m].sort_values("distance_m")


# --------------------------------------------------------------------------- #
# 1. Highway Route Map
# --------------------------------------------------------------------------- #


def render_route_map(
    store: Any,
    origin: Any,
    destination: Any,
    *,
    include_tolls: bool = True,
    include_dfc: bool = True,
    output_dir: Path,
    output_path: Path | None = None,
) -> dict[str, Any]:
    """Render a strategic NH route PNG with optional DFC alignment, tolls, and SoI India inset."""
    from server.models.phase1 import HighwayRoutePlanRequest
    from server.services import logistics_insights as li
    from server.services.routing_facade import plan_highway_route

    orig_ref = _coerce_location_ref(store, origin)
    dest_ref = _coerce_location_ref(store, destination)
    request = HighwayRoutePlanRequest(origin=orig_ref, destination=dest_ref, geometry_detail="full")
    route = plan_highway_route(request, store=store)

    orig = route.origin
    dest = route.destination
    coords = (route.route_geometry or {}).get("coordinates") or [
        [orig.longitude, orig.latitude],
        [dest.longitude, dest.latitude],
    ]
    route_line_wgs = LineString(coords)

    # Detour & confidence caveat check
    straight_km = float(_geodesic_km(orig.longitude, orig.latitude, dest.longitude, dest.latitude))
    caveats: list[str] = []
    if route.distance_km > li.DETOUR_RATIO * straight_km and (route.distance_km - straight_km) > li.DETOUR_MIN_EXTRA_KM:
        caveats.append(
            f"Modelled road route ({route.distance_km:,.1f} km) is >{li.DETOUR_RATIO:g}x "
            f"straight-line distance ({straight_km:,.1f} km)."
        )
    if route.route_quality.quality == "low_confidence":
        caveats.append("Route quality is low_confidence; inspect snap distances and bridges.")
    route_quality_caveat = " ".join(caveats) if caveats else None

    data_dir = _data_dir(store)
    states_wgs = _load_admin_layer(data_dir, "india_states_lgd", ["state"])
    states_disp = states_wgs.to_crs(DISPLAY_CRS)

    # Match OSM toll plazas within ~1 km of route
    toll_df = getattr(store, "toll_plazas_df", None)
    if include_tolls and toll_df is None:
        toll_df = _read_table(data_dir, "roads/toll_plazas.csv")
    matched_tolls = _match_tolls_within_m(coords, toll_df, max_distance_m=1000.0) if include_tolls else pd.DataFrame()

    # Optional DFC corridors
    dfc_disp = None
    dfc_path = data_dir / "rail" / "dfc_network.geojson"
    if include_dfc and dfc_path.is_file():
        dfc_wgs = gpd.read_file(dfc_path)
        if dfc_wgs.crs is None:
            dfc_wgs = dfc_wgs.set_crs(4326)
        elif dfc_wgs.crs.to_epsg() != 4326:
            dfc_wgs = dfc_wgs.to_crs(4326)
        dfc_disp = dfc_wgs.to_crs(DISPLAY_CRS)

    # Viewport bounding box around route + endpoints
    minx, miny, maxx, maxy = route_line_wgs.bounds
    minx = min(minx, orig.longitude, dest.longitude)
    miny = min(miny, orig.latitude, dest.latitude)
    maxx = max(maxx, orig.longitude, dest.longitude)
    maxy = max(maxy, orig.latitude, dest.latitude)
    vx0, vy0, vx1, vy1 = view = _viewport_display_bounds(minx, miny, maxx, maxy, pad_fraction=0.25, min_pad_deg=0.75)

    route_gdf_disp = gpd.GeoDataFrame(geometry=[route_line_wgs], crs=4326).to_crs(DISPLAY_CRS)
    pts_disp = gpd.GeoDataFrame(
        {"role": ["origin", "destination"]},
        geometry=[Point(orig.longitude, orig.latitude), Point(dest.longitude, dest.latitude)],
        crs=4326,
    ).to_crs(DISPLAY_CRS)
    snapped_disp = gpd.GeoDataFrame(
        geometry=[
            Point(route.origin_snapped.longitude, route.origin_snapped.latitude),
            Point(route.destination_snapped.longitude, route.destination_snapped.latitude),
        ],
        crs=4326,
    ).to_crs(DISPLAY_CRS)

    output_dir = Path(output_dir)
    if output_path is None:
        output_path = output_dir / _own_name(f"route_{_slug(orig.canonical_name)}_to_{_slug(dest.canonical_name)}", [
            orig.canonical_name, orig.latitude, orig.longitude, dest.canonical_name, dest.latitude, dest.longitude, include_tolls, include_dfc])
    else:
        output_path = Path(output_path)
    name_o, name_d = (_legible(p.canonical_name, f"{p.latitude:.4f}, {p.longitude:.4f}") for p in (orig, dest))

    with RENDER_LOCK, rc_context({"text.parse_math": False}):       # a $ in somebody's own label is not a formula
        fig, ax = map_figure(figsize=(9.5, 8.2), dpi=160)
        fig.patch.set_facecolor(SURFACE)
        ax.set_facecolor(MAP_WATER)

        states_disp.plot(ax=ax, facecolor=STATE_FILL, edgecolor=STATE_EDGE, linewidth=0.7, zorder=1)

        legend_handles: list[Any] = [
            Line2D([0], [0], color=TEAL, lw=3.0, label="Modelled NH route"),
        ]

        # Subtle DFC alignment overlay
        dfc_drawn = False
        if dfc_disp is not None and not dfc_disp.empty:
            view_poly = box(vx0, vy0, vx1, vy1)
            dfc_clip = dfc_disp[dfc_disp.intersects(view_poly)]
            if not dfc_clip.empty:
                dfc_clip.plot(ax=ax, color=MAROON, linewidth=1.6, linestyle="--", alpha=0.82, zorder=2.5)
                legend_handles.append(
                    Line2D([0], [0], color=MAROON, lw=1.6, linestyle="--", label="DFC rail corridor")
                )
                dfc_drawn = True

        # Feeder lines if snapped significantly away from endpoint
        for idx, acc_km in ((0, route.origin_access_distance_km), (1, route.destination_access_distance_km)):
            if acc_km >= 0.5:
                p_end = pts_disp.geometry.iloc[idx]
                p_snap = snapped_disp.geometry.iloc[idx]
                ax.plot([p_end.x, p_snap.x], [p_end.y, p_snap.y], color=MUTED, lw=1.2, ls=":", zorder=3.5)

        # Route line with subtle pale casing for contrast against state borders & DFC
        route_gdf_disp.plot(ax=ax, color=SURFACE, linewidth=5.0, capstyle="round", zorder=3.8)
        route_gdf_disp.plot(ax=ax, color=TEAL, linewidth=3.0, capstyle="round", zorder=4.0)

        # Toll plazas within ~1 km
        if include_tolls and not matched_tolls.empty:
            tolls_disp = gpd.GeoDataFrame(
                matched_tolls,
                geometry=gpd.points_from_xy(matched_tolls["longitude"], matched_tolls["latitude"]),
                crs=4326,
            ).to_crs(DISPLAY_CRS)
            ax.scatter(
                tolls_disp.geometry.x,
                tolls_disp.geometry.y,
                s=34,
                facecolor=GOLD,
                edgecolor=TEXT,
                linewidth=0.55,
                zorder=5.0,
            )
            legend_handles.append(
                Line2D(
                    [0], [0], marker="o", color="none", markerfacecolor=GOLD,
                    markeredgecolor=TEXT, markersize=6.5, markeredgewidth=0.6,
                    label=f"OSM toll plazas ≤1 km ({len(matched_tolls)})",
                )
            )

        # Origin & Destination markers + halo labels
        o_pt, d_pt = pts_disp.geometry.iloc[0], pts_disp.geometry.iloc[1]
        ax.scatter([o_pt.x], [o_pt.y], s=140, facecolor=MOSS, edgecolor=SURFACE, linewidth=1.8, zorder=6.0)
        ax.scatter([d_pt.x], [d_pt.y], s=145, marker="D", facecolor=CLAY, edgecolor=SURFACE, linewidth=1.6, zorder=6.0)
        legend_handles.extend([
            Line2D([0], [0], marker="o", color="none", markerfacecolor=MOSS, markeredgecolor=SURFACE,
                   markersize=8.5, label=f"Origin: {SHORT_PORT_LABELS.get(name_o, name_o)}"),
            Line2D([0], [0], marker="D", color="none", markerfacecolor=CLAY, markeredgecolor=SURFACE,
                   markersize=8.0, label=f"Dest: {SHORT_PORT_LABELS.get(name_d, name_d)}"),
        ])

        span_x = max(vx1 - vx0, 1.0)
        span_y = max(vy1 - vy0, 1.0)
        for pt, label_text, color in (
            (o_pt, name_o, MOSS),
            (d_pt, name_d, CLAY),
        ):
            dx = 0.024 * span_x if pt.x <= (vx0 + vx1) / 2 else -0.024 * span_x
            ha = "left" if dx > 0 else "right"
            dy = 0.022 * span_y if pt.y <= (vy0 + vy1) / 2 else -0.028 * span_y
            ax.text(
                pt.x + dx,
                pt.y + dy,
                SHORT_PORT_LABELS.get(label_text, label_text),
                fontsize=8.5,
                fontweight="bold",
                color=color,
                ha=ha,
                va="center",
                bbox={"boxstyle": "round,pad=0.22", "facecolor": SURFACE, "edgecolor": color, "alpha": 0.92, "lw": 0.7},
                zorder=7.0,
            )

        ax.set_xlim(vx0, vx1)
        ax.set_ylim(vy0, vy1)
        ax.set_aspect("equal")
        ax.set_xticks([])
        ax.set_yticks([])
        ax.set_xlabel("")
        ax.set_ylabel("")
        for spine in ax.spines.values():
            spine.set_edgecolor(BORDER)
            spine.set_linewidth(0.75)

        toll_note = f"Est. toll ₹{route.toll_estimate.cost_inr:,.0f} ({route.toll_estimate.plaza_count} plazas, modelled)"
        if include_tolls:
            toll_note += f" · {len(matched_tolls)} OSM plazas ≤1 km"
        if include_dfc and not dfc_drawn:
            toll_note += " · no DFC in viewport"

        fig.suptitle(
            f"{name_o} → {name_d}",
            y=0.962,
            fontsize=12.5,
            fontweight="bold",
            color=TEXT,
        )
        fig.text(
            0.5,
            0.922,
            f"{route.distance_km:,.1f} km NH route  ·  {route.drive_time_formatted}  ·  {toll_note}",
            fontsize=8.2,
            color=MUTED,
            ha="center",
        )
        ax.legend(
            handles=legend_handles,
            loc=_legend_corner(view, "lower left"),
            fontsize=7.3,
            frameon=True,
            facecolor=SURFACE,
            edgecolor=BORDER,
            framealpha=0.94,
        )

        # Survey of India full-India location inset (bottom-right), unless the map shows India itself
        if view != INDIA_VIEW:
            inset = fig.add_axes([0.74, 0.11, 0.18, 0.24])
            inset.set_facecolor(MAP_WATER)
            states_disp.plot(ax=inset, facecolor=STATE_FILL, edgecolor=STATE_EDGE, linewidth=0.25)
            route_gdf_disp.plot(ax=inset, color=CLAY, linewidth=1.6, zorder=4)
            rect = Rectangle((vx0, vy0), vx1 - vx0, vy1 - vy0, fill=False, edgecolor=TEAL, linewidth=1.0, zorder=5)
            inset.add_patch(rect)
            inset.set_xticks([])
            inset.set_yticks([])
            inset.set_xlabel("")
            inset.set_ylabel("")
            inset.set_title("India context", fontsize=6.4, color=MUTED, pad=2)
            for spine in inset.spines.values():
                spine.set_edgecolor(BORDER)
                spine.set_linewidth(0.6)

        footer = (SOI_FOOTER, OSM_FOOTER)
        if route_quality_caveat:
            footer = (f"Caveat: {route_quality_caveat}",) + footer
        _add_footer(fig, footer)
        fig.subplots_adjust(left=0.04, right=0.96, top=0.89, bottom=0.09)
        nbytes = _save_under_limit(fig, output_path, facecolor=SURFACE, initial_dpi=160)

    return {
        "status": "success",
        "output_path": str(output_path),
        "bytes": nbytes,
        "origin": orig.canonical_name,
        "destination": dest.canonical_name,
        "distance_km": round(float(route.distance_km), 2),
        "drive_time_hours": round(float(route.drive_time_hours), 2),
        "toll_plazas_on_route": int(len(matched_tolls)),
        "route_quality_caveat": route_quality_caveat,
    }


# --------------------------------------------------------------------------- #
# 2. Port & MMLP Drive-Time Isochrone Map
# --------------------------------------------------------------------------- #


def _load_isochrone_catalog(data_dir: Path, hub_kind: str) -> pd.DataFrame:
    frames: list[gpd.GeoDataFrame] = []
    if hub_kind in ("auto", "port"):
        p_port = data_dir / "analysis" / "major_ports_isochrones.geojson"
        if p_port.is_file():
            g = gpd.read_file(p_port)
            g["_hub_kind"] = "port"
            frames.append(g)
    if hub_kind in ("auto", "mmlp"):
        p_mmlp = data_dir / "analysis" / "mmlp_isochrones.geojson"
        if p_mmlp.is_file():
            g = gpd.read_file(p_mmlp)
            g["_hub_kind"] = "mmlp"
            frames.append(g)
    if not frames:
        raise FileNotFoundError(f"No isochrone GeoJSON found for hub_kind='{hub_kind}' in {data_dir / 'analysis'}")
    combined = pd.concat(frames, ignore_index=True)
    if combined.crs is None:
        combined = combined.set_crs(4326)
    elif combined.crs.to_epsg() != 4326:
        combined = combined.to_crs(4326)
    return combined


def _resolve_isochrone_hub(gdf: gpd.GeoDataFrame, hub_name: str, data_dir: Path) -> tuple[str, str, gpd.GeoDataFrame]:
    """Resolve a hub by code, UN/LOCODE, alias, exact name or its city. Part of a name only gives candidates."""
    if not isinstance(hub_name, str) or not hub_name.strip():
        raise ValueError("hub_name must be a non-empty string")
    raw = hub_name.strip()
    aliased = port_label(raw, data_dir)
    query_keys = {_norm_key(raw), _norm_key(aliased)}
    query_keys.discard("")

    meta_cols = [c for c in ("_hub_kind", "hub_code", "unlocode", "name", "hub_name", "city", "state") if c in gdf.columns]
    hubs = gdf[meta_cols].drop_duplicates(subset=["_hub_kind", "name"]).reset_index(drop=True)

    def _matches_exact(row, keys) -> bool:
        return any(col in row and pd.notna(row[col]) and _norm_key(row[col]) in keys for col in ("hub_code", "unlocode", "name", "hub_name"))

    exact_hits = hubs[hubs.apply(_matches_exact, axis=1, keys={_norm_key(raw)} - {""})]
    if exact_hits.empty:
        # A town can have a port and a logistics park: "Kolkata", "Surat". Neither is the obvious one.
        wanted = words(raw)
        exact_hits = hubs[hubs.apply(_matches_exact, axis=1, keys=query_keys)]
        in_town = hubs.apply(lambda row: bool(wanted) and (wanted <= words(row["name"]) or wanted <= words(row.get("city"))), axis=1)
        meant = hubs[in_town | hubs.index.isin(exact_hits.index)]
        if meant["_hub_kind"].nunique() > 1:
            raise ValueError(f"Ambiguous hub. Specify hub_kind or the full name: {_candidates(meant)}")
    if len(exact_hits) == 1:
        hit = exact_hits.iloc[0]
        return str(hit["name"]), str(hit["_hub_kind"]), gdf[(gdf["name"] == hit["name"]) & (gdf["_hub_kind"] == hit["_hub_kind"])].copy()
    if len(exact_hits) > 1:
        raise ValueError(f"Ambiguous hub. Candidates: {_candidates(exact_hits)}")

    # City exact match
    if "city" in hubs.columns:
        city_hits = hubs[hubs["city"].apply(lambda v: pd.notna(v) and _norm_key(v) in query_keys)]
        if len(city_hits) == 1:
            hit = city_hits.iloc[0]
            return str(hit["name"]), str(hit["_hub_kind"]), gdf[(gdf["name"] == hit["name"]) & (gdf["_hub_kind"] == hit["_hub_kind"])].copy()
        if len(city_hits) > 1:
            raise ValueError(f"Ambiguous hub. Specify hub_kind or the full name: {_candidates(city_hits)}")

    # Whole words of one hub's official name identify it ("Nagpur logistics park" for "MMLP Nagpur (Sindi)").
    named = hubs.iloc[named_by(raw, hubs["name"]) or named_by(aliased, hubs["name"])]
    if len(named) == 1:
        hit = named.iloc[0]
        return str(hit["name"]), str(hit["_hub_kind"]), gdf[(gdf["name"] == hit["name"]) & (gdf["_hub_kind"] == hit["_hub_kind"])].copy()
    if len(named) > 1:
        raise ValueError(f"Ambiguous hub. Use one of these full names or codes: {_candidates(named.head(12))}")

    # Part of a word can belong to another place, so it is a suggestion and never the answer.
    def _matches_sub(row) -> bool:
        for qk in query_keys:
            for col in ("name", "hub_name", "city"):
                if col in row and pd.notna(row[col]) and qk in _norm_key(row[col]):
                    return True
        return False

    sub_hits = hubs[hubs.apply(_matches_sub, axis=1)]
    if len(sub_hits):
        raise ValueError(f"Hub not found under that name. Use one of these full names or codes: {_candidates(sub_hits.head(12))}")
    raise ValueError(f"Hub not found. Drive-time bands exist for: {_candidates(hubs)}")


def _candidates(hubs: pd.DataFrame) -> str:
    return ", ".join(f"{row['name']} [{row['_hub_kind']}]" for _, row in hubs.iterrows())


def render_isochrone_map(
    store: Any,
    hub_name: str,
    *,
    hub_kind: str = "auto",
    output_dir: Path,
    output_path: Path | None = None,
) -> dict[str, Any]:
    """Render nested drive-time isochrone bands for any of the 22 ports or 20 MMLPs."""
    if hub_kind not in ("auto", "port", "mmlp"):
        raise ValueError("hub_kind must be one of: 'auto', 'port', 'mmlp'")

    data_dir = _data_dir(store)
    catalog = _load_isochrone_catalog(data_dir, hub_kind)
    canonical_name, resolved_kind, bands_wgs = _resolve_isochrone_hub(catalog, hub_name, data_dir)
    bands_wgs = bands_wgs.dropna(subset=["geometry"]).copy()
    if bands_wgs.empty:
        raise ValueError(f"No valid isochrone geometries found for '{canonical_name}'")

    # Measure areas strictly in ESRI:102028 equal-area projection (NEVER EPSG:7755)
    bands_ea = bands_wgs.to_crs(EQUAL_AREA_CRS)
    bands_wgs["_area_sqkm"] = (bands_ea.geometry.area / 1e6).round(1)
    bands_wgs["_hours"] = bands_wgs["time_threshold_hours"].astype(float)

    # Sort descending so largest outer band renders underneath smaller inner bands
    bands_plot_order = bands_wgs.sort_values("_hours", ascending=False).reset_index(drop=True)
    bands_disp = bands_plot_order.to_crs(DISPLAY_CRS)

    states_wgs = _load_admin_layer(data_dir, "india_states_lgd", ["state"])
    states_disp = states_wgs.to_crs(DISPLAY_CRS)

    hub_row = bands_plot_order.iloc[0]
    hub_lon = float(hub_row["longitude"])
    hub_lat = float(hub_row["latitude"])
    hub_state = str(hub_row.get("state") or "")
    hub_code = str(hub_row.get("hub_code") or "")
    unlocode = str(hub_row.get("unlocode") or "") if pd.notna(hub_row.get("unlocode")) else ""

    hx, hy = _TO_DISPLAY.transform(hub_lon, hub_lat)
    minx, miny, maxx, maxy = bands_plot_order.total_bounds
    minx, miny = min(minx, hub_lon), min(miny, hub_lat)
    maxx, maxy = max(maxx, hub_lon), max(maxy, hub_lat)
    vx0, vy0, vx1, vy1 = view = _viewport_display_bounds(minx, miny, maxx, maxy, pad_fraction=0.14, min_pad_deg=0.7)

    output_dir = Path(output_dir)
    if output_path is None:
        slug = safe_filename_component(canonical_name)[:48]
        output_path = output_dir / f"isochrone_{resolved_kind}_{slug}.png"
    else:
        output_path = Path(output_path)

    kind_label = "Commercial Port" if resolved_kind == "port" else "MMLP"
    fallback_colors = [CLAY, GOLD, MOSS, TEAL]

    with RENDER_LOCK:
        fig, ax = map_figure(figsize=(9.0, 8.2), dpi=160)
        fig.patch.set_facecolor(SURFACE)
        ax.set_facecolor(MAP_WATER)

        states_disp.plot(ax=ax, facecolor=STATE_FILL, edgecolor=STATE_EDGE, linewidth=0.65, zorder=1)

        legend_handles: list[Any] = []
        bands_summary: list[dict[str, float]] = []
        for idx, row in bands_disp.iterrows():
            hrs = float(row["_hours"])
            area = float(row["_area_sqkm"])
            style = ISOCHRONE_STYLES.get(
                hrs,
                {"facecolor": fallback_colors[idx % len(fallback_colors)], "edgecolor": BORDER, "alpha": 0.4, "lw": 1.0},
            )
            gpd.GeoSeries([row.geometry], crs=DISPLAY_CRS).plot(
                ax=ax,
                facecolor=style["facecolor"],
                edgecolor=style["edgecolor"],
                alpha=style["alpha"],
                linewidth=style["lw"],
                zorder=2.0 + idx * 0.2,
            )
            gpd.GeoSeries([row.geometry], crs=DISPLAY_CRS).boundary.plot(
                ax=ax, color=style["edgecolor"], linewidth=style["lw"], alpha=0.85, zorder=2.1 + idx * 0.2
            )
            bands_summary.append({"hours": hrs, "area_sqkm": area})

        # Legend sorted ascending (4h -> 8h -> 12h -> 24h)
        for item in sorted(bands_summary, key=lambda b: b["hours"]):
            hrs = item["hours"]
            style = ISOCHRONE_STYLES.get(hrs, {"facecolor": TEAL, "edgecolor": BORDER, "alpha": 0.5})
            legend_handles.append(
                Patch(
                    facecolor=style["facecolor"],
                    edgecolor=style["edgecolor"],
                    alpha=min(0.85, style["alpha"] + 0.15),
                    label=f"{hrs:g} h drive — {item['area_sqkm']:,.0f} km²",
                )
            )

        # Hub star marker & label
        ax.scatter(
            [hx], [hy], s=240, marker="*", facecolor=MAROON, edgecolor=SURFACE, linewidth=1.2, zorder=6.0
        )
        legend_handles.append(
            Line2D([0], [0], marker="*", color="none", markerfacecolor=MAROON,
                   markeredgecolor=SURFACE, markersize=11, label=f"{canonical_name}")
        )
        span_y = max(vy1 - vy0, 1.0)
        ax.text(
            hx,
            hy + 0.028 * span_y,
            _short_port_name(canonical_name) if resolved_kind == "port" else canonical_name,
            fontsize=8.6,
            fontweight="bold",
            color=MAROON,
            ha="center",
            va="bottom",
            bbox={"boxstyle": "round,pad=0.22", "facecolor": SURFACE, "edgecolor": MAROON, "alpha": 0.92, "lw": 0.7},
            zorder=7.0,
        )

        ax.set_xlim(vx0, vx1)
        ax.set_ylim(vy0, vy1)
        ax.set_aspect("equal")
        ax.set_xticks([])
        ax.set_yticks([])
        ax.set_xlabel("")
        ax.set_ylabel("")
        for spine in ax.spines.values():
            spine.set_edgecolor(BORDER)
            spine.set_linewidth(0.75)

        code_bits = " · ".join(b for b in (kind_label, hub_state, hub_code, unlocode) if b)
        fig.suptitle(
            f"{canonical_name} — Drive-Time Isochrones",
            y=0.962,
            fontsize=12.2,
            fontweight="bold",
            color=TEXT,
        )
        fig.text(
            0.5,
            0.922,
            f"{code_bits}  ·  Areas measured in ESRI:102028 equal-area projection",
            fontsize=8.0,
            color=MUTED,
            ha="center",
        )
        ax.legend(
            handles=legend_handles,
            title="Reachable catchment area",
            title_fontsize=7.8,
            loc=_legend_corner(view, "lower left"),
            fontsize=7.4,
            frameon=True,
            facecolor=SURFACE,
            edgecolor=BORDER,
            framealpha=0.94,
        )

        _add_footer(fig, (SOI_FOOTER, OSM_FOOTER))
        fig.subplots_adjust(left=0.04, right=0.96, top=0.89, bottom=0.09)
        nbytes = _save_under_limit(fig, output_path, facecolor=SURFACE, initial_dpi=160)

    return {
        "status": "success",
        "output_path": str(output_path),
        "bytes": nbytes,
        "hub_name": canonical_name,
        "hub_kind": resolved_kind,
        "bands": sorted(bands_summary, key=lambda b: b["hours"]),
    }


# --------------------------------------------------------------------------- #
# 3. Port Catchment & Contestability Map
# --------------------------------------------------------------------------- #


def _compute_port_catchments(
    matrix_df: pd.DataFrame,
    pop_df: pd.DataFrame,
    *,
    scope: str,
    alpha: float,
    beta: float,
    custom_port_capacities: dict[str, float] | None,
) -> tuple[pd.DataFrame, str]:
    """The published gravity model with the caller's settings, and a label for the ports it covers."""
    from scripts.analyze import port_hinterland_model as phm

    ports = phm.port_matrix_for_scope(scope)
    overrides = None
    if custom_port_capacities is not None:
        if not isinstance(custom_port_capacities, dict):
            raise ValueError("custom_port_capacities must be a mapping of port to capacity")
        columns = {name: column for column, (name, _) in ports.items()}
        named = phm.canonical_port_capacities(custom_port_capacities)
        if set(named) - set(columns):
            raise ValueError(f"Unknown port capacity key: use the names, aliases or UN/LOCODEs of the {len(ports)} ports in scope")
        overrides = {columns[name]: capacity for name, capacity in named.items()}
    frame = phm.build_port_hinterland(matrix_df, pop_df, overrides, alpha, beta, scope=scope)
    return frame, f"{len(ports)} {'commercial' if scope == 'commercial' else 'major'} ports"


def render_port_catchment_map(
    store: Any,
    *,
    scope: str = "commercial",
    alpha: float = 0.85,
    beta: float = 1.65,
    custom_port_capacities: dict[str, float] | None = None,
    state: str | None = None,
    output_dir: Path,
    output_path: Path | None = None,
) -> dict[str, Any]:
    """Render district-level winning port catchment map with contestability intensity."""
    if scope not in ("commercial", "major"):
        raise ValueError("scope must be 'commercial' or 'major'")
    if not (isinstance(alpha, (int, float)) and not isinstance(alpha, bool) and math.isfinite(alpha) and alpha >= 0):
        raise ValueError("alpha must be a finite non-negative number")
    if not (isinstance(beta, (int, float)) and not isinstance(beta, bool) and math.isfinite(beta) and beta >= 0):
        raise ValueError("beta must be a finite non-negative number")

    canon_state: str | None = None
    if state is not None and str(state).strip():
        canon_state = clean_state_name(str(state).strip())
        if canon_state is None:
            raise ValueError("Unknown state or UT. Use the name of an Indian state or union territory.")

    data_dir = _data_dir(store)
    matrix_df = getattr(store, "port_matrix_df", None)
    if matrix_df is None:
        matrix_df = _read_table(data_dir, "analysis/nh_district_port_matrix.csv")
    if matrix_df is None:
        raise FileNotFoundError(f"Missing district-to-port matrix under {data_dir / 'analysis'}")

    pop_df = getattr(store, "districts_df", None)
    if pop_df is None or "pop_2011" not in pop_df.columns:
        pop_df = _read_table(data_dir, "demographic/district_population_estimates.csv")
    if pop_df is None:
        raise FileNotFoundError(f"Missing district population table under {data_dir / 'demographic'}")

    catch_df, scope_note = _compute_port_catchments(
        matrix_df, pop_df, scope=scope, alpha=float(alpha), beta=float(beta),
        custom_port_capacities=custom_port_capacities,
    )
    catch_map = {
        _district_key(r["state"], r["district_code"], r["district"]): r
        for r in catch_df.to_dict("records")
    }

    districts = _load_admin_layer(data_dir, "india_districts_lgd", ["state", "district", "district_code"])
    states = _load_admin_layer(data_dir, "india_states_lgd", ["state"])
    if canon_state is not None:
        districts = districts[districts["state"] == canon_state].copy()
        if districts.empty:
            raise ValueError(f"No districts found for state '{canon_state}'")
        states_view = states[states["state"] == canon_state].copy()
    else:
        states_view = states

    districts["geometry"] = districts.geometry.simplify(0.01 if canon_state is None else 0.002, preserve_topology=True)
    districts_disp = districts.to_crs(DISPLAY_CRS)
    states_disp = states_view.to_crs(DISPLAY_CRS)

    primary_ports: list[str] = []
    probs: list[float] = []
    is_valid_winner: list[bool] = []
    for s, c, d in zip(districts_disp["state"], districts_disp["district_code"], districts_disp["district"]):
        row = catch_map.get(_district_key(s, c, d))
        p = str(row["primary_port"]) if row is not None and pd.notna(row.get("primary_port")) else "N/A"
        valid = p not in ("N/A", "N/A (Island)", "None", "")
        primary_ports.append(p)
        probs.append(float(row["primary_port_probability"]) if (row is not None and pd.notna(row.get("primary_port_probability"))) else np.nan)
        is_valid_winner.append(valid)

    districts_disp["_primary_port"] = primary_ports
    districts_disp["_prob"] = probs
    districts_disp["_valid"] = is_valid_winner

    port_counts = Counter(p for p, ok in zip(primary_ports, is_valid_winner) if ok)
    top_n = 12
    ranked_ports = [p for p, _ in port_counts.most_common()]
    palette_ports = ranked_ports[:top_n]
    color_map = {p: CATCHMENT_PALETTE[i] for i, p in enumerate(palette_ports)}
    has_other = len(ranked_ports) > top_n

    def _bucket_color(port_name: str) -> str:
        return color_map.get(port_name, OTHER_COLOR)

    def _alpha_for_prob(prob: float) -> float:
        if not np.isfinite(prob):
            return 0.72
        if prob >= 75.0:
            return 0.92
        if prob >= 50.0:
            return 0.72
        return 0.46

    ports_df = None
    if isinstance(getattr(store, "hubs_dict", None), dict):
        ports_df = store.hubs_dict.get("ports")
    if ports_df is None:
        ports_df = _read_table(data_dir, "logistics_hubs/ports.csv")

    output_dir = Path(output_dir)
    if output_path is None:
        scope_slug = safe_filename_component(canon_state or "india")
        stem = f"{scope_slug}_port_catchment_{scope}"
        published = (alpha, beta) == (0.85, 1.65) and not custom_port_capacities
        output_path = output_dir / (f"{stem}.png" if published else _own_name(stem, [alpha, beta, custom_port_capacities]))
    else:
        output_path = Path(output_path)

    minx, miny, maxx, maxy = districts.total_bounds
    vx0, vy0, vx1, vy1 = view = _viewport_display_bounds(
        minx, miny, maxx, maxy,
        pad_fraction=0.06 if canon_state is None else 0.14,
        min_pad_deg=0.4 if canon_state else 0.8,
    )

    with RENDER_LOCK:
        fig, ax = map_figure(figsize=(9.5, 9.2) if canon_state is None else (8.8, 8.2), dpi=155)
        fig.patch.set_facecolor(SURFACE)
        ax.set_facecolor(MAP_WATER if canon_state else SURFACE)

        if canon_state is not None:
            states.to_crs(DISPLAY_CRS).plot(ax=ax, facecolor="#ede6da", edgecolor="#c5bbb0", linewidth=0.5, zorder=0.5)

        valid_mask = districts_disp["_valid"].to_numpy()
        lw_dist = 0.18 if canon_state is None else 0.42
        if valid_mask.any():
            sub = districts_disp[valid_mask]
            for (color_hex, alpha_val), grp in sub.groupby(
                [sub["_primary_port"].map(_bucket_color), sub["_prob"].map(_alpha_for_prob)]
            ):
                grp.plot(ax=ax, facecolor=color_hex, alpha=float(alpha_val), edgecolor=SURFACE, linewidth=lw_dist, zorder=1.5)
        if (~valid_mask).any():
            districts_disp[~valid_mask].plot(
                ax=ax, facecolor=NODATA, edgecolor="#8a7f72", hatch="////", linewidth=lw_dist, zorder=1.5
            )

        states_disp.boundary.plot(ax=ax, color="#3a3530", linewidth=0.55 if canon_state is None else 0.9, zorder=2.5)

        # Plot winning port star markers
        if ports_df is not None and {"name", "latitude", "longitude"}.issubset(ports_df.columns):
            winners_set = set(ranked_ports)
            p_sub = ports_df[ports_df["name"].isin(winners_set)].dropna(subset=["latitude", "longitude"]).copy()
            if not p_sub.empty:
                px, py = _TO_DISPLAY.transform(
                    p_sub["longitude"].to_numpy(dtype=float), p_sub["latitude"].to_numpy(dtype=float)
                )
                p_sub["_x"] = px
                p_sub["_y"] = py
                in_view = p_sub[
                    p_sub["_x"].between(vx0, vx1) & p_sub["_y"].between(vy0, vy1)
                ]
                for _, pr in in_view.iterrows():
                    pname = str(pr["name"])
                    ax.scatter(
                        [pr["_x"]], [pr["_y"]], s=140, marker="*",
                        facecolor=_bucket_color(pname), edgecolor=SURFACE, linewidth=0.8, zorder=5.0,
                    )
                    if pname in palette_ports[:10] or canon_state is not None:
                        ax.text(
                            pr["_x"], pr["_y"], f"  {_short_port_name(pname)}",
                            fontsize=6.2 if canon_state is None else 7.2,
                            fontweight="bold", color=TEXT, ha="left", va="center",
                            bbox={"boxstyle": "round,pad=0.12", "facecolor": SURFACE, "edgecolor": "none", "alpha": 0.78},
                            zorder=6.0,
                        )

        ax.set_xlim(vx0, vx1)
        ax.set_ylim(vy0, vy1)
        ax.set_aspect("equal")
        ax.set_axis_off()

        handles = [
            Patch(
                facecolor=color_map[p], edgecolor=BORDER, linewidth=0.4,
                label=f"{_short_port_name(p)} ({port_counts[p]})",
            )
            for p in palette_ports
        ]
        if has_other:
            other_cnt = sum(port_counts[p] for p in ranked_ports[top_n:])
            handles.append(Patch(facecolor=OTHER_COLOR, edgecolor=BORDER, linewidth=0.4, label=f"Other ({other_cnt})"))
        if (~valid_mask).any():
            handles.append(Patch(facecolor=NODATA, edgecolor="#8a7f72", hatch="////", label="Island / No data"))

        # Compact contestability opacity key
        intensity_handles = [
            Patch(facecolor=TEAL, alpha=0.92, edgecolor=BORDER, lw=0.4, label="Captive (≥75% share)"),
            Patch(facecolor=TEAL, alpha=0.72, edgecolor=BORDER, lw=0.4, label="Dominant (50–75%)"),
            Patch(facecolor=TEAL, alpha=0.46, edgecolor=BORDER, lw=0.4, label="Contested (<50%)"),
        ]
        ax.legend(
            handles=intensity_handles,
            title="Share intensity",
            title_fontsize=7.2,
            loc=_legend_corner(view, "lower right"),
            fontsize=6.6,
            frameon=True,
            facecolor=SURFACE,
            edgecolor=BORDER,
            framealpha=0.93,
        )
        # Primary port legend in a clean strip below the map so Kerala/TN stay unobstructed
        fig.legend(
            handles=handles,
            title="Primary port (districts)",
            title_fontsize=7.4,
            loc="lower center",
            bbox_to_anchor=(0.5, 0.068),
            fontsize=6.6,
            frameon=True,
            facecolor=SURFACE,
            edgecolor=BORDER,
            framealpha=0.95,
            ncol=min(4, max(1, len(handles))),
            columnspacing=1.1,
            handlelength=1.2,
        )

        area_label = canon_state or "India"
        fig.suptitle(
            f"Port Hinterland Catchments — {area_label}",
            y=0.962,
            fontsize=12.6,
            fontweight="bold",
            color=TEXT,
        )
        fig.text(
            0.5,
            0.924,
            f"Uncalibrated Huff gravity model (α={alpha:g}, β={beta:g})  ·  {scope_note}",
            fontsize=8.0,
            color=MUTED,
            ha="center",
        )
        _add_footer(
            fig,
            (
                SOI_FOOTER,
                f"Model note: Uncalibrated Huff gravity allocation (α={alpha:g}, β={beta:g}); not observed port cargo shares.",
                OSM_FOOTER,
            ),
        )
        fig.subplots_adjust(left=0.02, right=0.98, top=0.90, bottom=0.165)
        nbytes = _save_under_limit(fig, output_path, facecolor=SURFACE, initial_dpi=155)

    return {
        "status": "success",
        "output_path": str(output_path),
        "bytes": nbytes,
        "scope": scope,
        "alpha": float(alpha),
        "beta": float(beta),
        "state": canon_state,
        "ports_winning_count": int(len(port_counts)),
        "top_ports": [{"port_name": p, "districts": int(c)} for p, c in port_counts.most_common()],
    }


# --------------------------------------------------------------------------- #
# 4. Optimal Hub-Network Map
# --------------------------------------------------------------------------- #


def _extract_hubs(optimization_result: dict[str, Any]) -> list[dict[str, Any]]:
    raw_hubs = optimization_result.get("selected_hubs")
    if raw_hubs is None:
        raw_hubs = optimization_result.get("hubs")
    if not isinstance(raw_hubs, list) or not raw_hubs:
        raise ValueError("optimization_result must include a non-empty 'selected_hubs' (or 'hubs') list")

    hubs: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_hubs, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Hub entry #{idx} must be a dict")
        lat = item.get("latitude", item.get("lat"))
        lon = item.get("longitude", item.get("lon"))
        if lat is None or lon is None or not math.isfinite(float(lat)) or not math.isfinite(float(lon)):
            raise ValueError(f"Hub entry #{idx} is missing finite latitude/longitude")
        name = str(item.get("name") or item.get("hub_name") or item.get("district") or item.get("label") or f"Hub {idx}")
        hubs.append({
            "rank": int(item.get("rank", idx)),
            "id": item.get("hub_id", item.get("id", name)),
            "name": name,
            "state": str(item.get("state") or ""),
            "latitude": float(lat),
            "longitude": float(lon),
            "color": CATCHMENT_PALETTE[(idx - 1) % len(CATCHMENT_PALETTE)],
        })
    return hubs


def render_hub_network_map(
    store: Any,
    optimization_result: dict[str, Any],
    *,
    output_dir: Path,
    output_path: Path | None = None,
) -> dict[str, Any]:
    """Render selected logistics hubs with district assignments, spider lines, and 2026 pop share."""
    if not isinstance(optimization_result, dict):
        raise ValueError("optimization_result must be a dict")
    hubs = _extract_hubs(optimization_result)
    data_dir = _data_dir(store)

    districts = _load_admin_layer(data_dir, "india_districts_lgd", ["state", "district", "district_code"])
    states = _load_admin_layer(data_dir, "india_states_lgd", ["state"])

    # Representative points in EPSG:7755 projected back to WGS84 (matches Stage 4)
    districts_disp = districts.to_crs(DISPLAY_CRS)
    rep_disp = districts_disp.geometry.representative_point()
    rep_wgs = gpd.GeoSeries(rep_disp, crs=DISPLAY_CRS).to_crs(4326)
    districts_disp["_rep_x"] = rep_disp.x.to_numpy()
    districts_disp["_rep_y"] = rep_disp.y.to_numpy()
    districts_disp["_lon"] = rep_wgs.x.to_numpy()
    districts_disp["_lat"] = rep_wgs.y.to_numpy()
    districts_disp["_key"] = [
        _district_key(s, c, d)
        for s, c, d in zip(districts_disp["state"], districts_disp["district_code"], districts_disp["district"])
    ]
    districts_disp["_is_island"] = [producer_io.is_island_state(s) for s in districts_disp["state"]]
    districts_disp["geometry"] = districts.geometry.simplify(0.01, preserve_topology=True).to_crs(DISPLAY_CRS)

    # Load 2026 population projections keyed by district_key
    pop_df = getattr(store, "districts_df", None)
    if pop_df is None or "pop_2026_projected" not in pop_df.columns:
        pop_df = _read_table(data_dir, "demographic/district_population_estimates.csv")
    pop_col = None
    pop_map: dict[tuple, float] = {}
    if pop_df is not None:
        if "pop_2026_projected" in pop_df.columns:
            pop_col = "pop_2026_projected"
        elif "pop_2011" in pop_df.columns:
            pop_col = "pop_2011"
        if pop_col is not None:
            for r in pop_df.to_dict("records"):
                val = r.get(pop_col)
                if val is not None and not pd.isna(val):
                    pop_map[_district_key(r["state"], r.get("district_code"), r["district"])] = float(val)
    districts_disp["_pop"] = [pop_map.get(k, 0.0) for k in districts_disp["_key"]]
    total_mainland_pop = float(districts_disp.loc[~districts_disp["_is_island"], "_pop"].sum()) or 1.0

    # Resolve district -> hub index (0-based into `hubs`)
    hub_lookup: dict[str, int] = {}
    for i, h in enumerate(hubs):
        hub_lookup[_norm_key(h["name"])] = i
        hub_lookup[_norm_key(h["id"])] = i

    assigned_idx = np.full(len(districts_disp), -1, dtype=int)
    raw_assignments = optimization_result.get("assignments")
    assignment_method = "assigned from optimization_result"

    if isinstance(raw_assignments, list) and raw_assignments:
        key_to_row = {k: idx for idx, k in enumerate(districts_disp["_key"])}
        for rec in raw_assignments:
            if not isinstance(rec, dict):
                continue
            d_key = _district_key(rec.get("state"), rec.get("district_code"), rec.get("district"))
            r_idx = key_to_row.get(d_key)
            if r_idx is None:
                continue
            h_idx: int | None = None
            raw_idx = rec.get("assigned_hub_index")
            if raw_idx is None:
                raw_idx = rec.get("hub_index")
            if raw_idx is not None:
                cand = int(raw_idx)
                if 0 <= cand < len(hubs):
                    h_idx = cand
            if h_idx is None:
                for ref_col in ("assigned_hub_name", "assigned_hub", "hub_id", "hub_name", "hub"):
                    val = rec.get(ref_col)
                    if val is not None and _norm_key(val) in hub_lookup:
                        h_idx = hub_lookup[_norm_key(val)]
                        break
            if h_idx is not None:
                assigned_idx[r_idx] = h_idx
    else:
        assignment_method = "assigned to nearest straight-line hub"
        hub_lons = np.array([h["longitude"] for h in hubs], dtype=float)
        hub_lats = np.array([h["latitude"] for h in hubs], dtype=float)
        mainland_rows = np.flatnonzero(~districts_disp["_is_island"].to_numpy())
        for r_idx in mainland_rows:
            dists = _geodesic_km(
                districts_disp["_lon"].iat[r_idx],
                districts_disp["_lat"].iat[r_idx],
                hub_lons,
                hub_lats,
            )
            assigned_idx[r_idx] = int(np.argmin(dists))

    districts_disp["_hub_idx"] = assigned_idx
    states_disp = states.to_crs(DISPLAY_CRS)

    hx_all, hy_all = _TO_DISPLAY.transform(
        [h["longitude"] for h in hubs], [h["latitude"] for h in hubs]
    )
    for h, hx, hy in zip(hubs, hx_all, hy_all):
        h["_x"], h["_y"] = float(hx), float(hy)

    output_dir = Path(output_dir)
    output_path = Path(output_path) if output_path else output_dir / _own_name(f"hub_network_{len(hubs)}_hubs", optimization_result)

    minx, miny, maxx, maxy = districts.total_bounds
    vx0, vy0, vx1, vy1 = view = _viewport_display_bounds(minx, miny, maxx, maxy, pad_fraction=0.05, min_pad_deg=0.6)

    with RENDER_LOCK, rc_context({"text.parse_math": False}):
        fig, ax = map_figure(figsize=(9.6, 9.2), dpi=155)
        fig.patch.set_facecolor(SURFACE)
        ax.set_facecolor(SURFACE)

        # Light district fills by assigned hub
        unassigned = districts_disp["_hub_idx"] < 0
        for i, h in enumerate(hubs):
            mask = districts_disp["_hub_idx"] == i
            if mask.any():
                districts_disp[mask].plot(
                    ax=ax, facecolor=h["color"], alpha=0.22, edgecolor=DISTRICT_EDGE, linewidth=0.18, zorder=1.0
                )
        if unassigned.any():
            districts_disp[unassigned].plot(
                ax=ax, facecolor=NODATA, edgecolor="#8a7f72", hatch="////", linewidth=0.18, zorder=1.0
            )

        states_disp.boundary.plot(ax=ax, color=BORDER, linewidth=0.52, zorder=2.0)

        # Spider lines from assigned district centroids to hubs (skip extreme outliers)
        for i, h in enumerate(hubs):
            mask = (districts_disp["_hub_idx"] == i) & (~districts_disp["_is_island"])
            sub = districts_disp[mask]
            if sub.empty:
                continue
            dists_km = _geodesic_km(
                sub["_lon"].to_numpy(dtype=float), sub["_lat"].to_numpy(dtype=float),
                h["longitude"], h["latitude"],
            )
            for rx, ry, d_km in zip(sub["_rep_x"], sub["_rep_y"], dists_km):
                if d_km <= 1800.0:
                    ax.plot([rx, h["_x"]], [ry, h["_y"]], color=h["color"], linewidth=0.42, alpha=0.30, zorder=2.5)

        # Hub markers & numbered labels + legend stats
        hubs_plotted: list[dict[str, Any]] = []
        handles: list[Any] = []
        for i, h in enumerate(hubs):
            mask = districts_disp["_hub_idx"] == i
            n_dist = int(mask.sum())
            pop_val = float(districts_disp.loc[mask, "_pop"].sum())
            pop_share = round(100.0 * pop_val / total_mainland_pop, 1)

            written = f"{h['rank']}. {_legible(h['name'], 'Own site')}"

            ax.scatter(
                [h["_x"]], [h["_y"]], s=320, marker="*",
                facecolor=h["color"], edgecolor=SURFACE, linewidth=1.2, zorder=5.5,
            )
            ax.text(
                h["_x"], h["_y"], str(h["rank"]),
                fontsize=6.5, fontweight="bold", color=SURFACE,
                ha="center", va="center", zorder=6.0,
            )
            ax.text(
                h["_x"], h["_y"] + 85_000, written,
                fontsize=7.0, fontweight="bold", color=TEXT, ha="center", va="bottom",
                bbox={"boxstyle": "round,pad=0.16", "facecolor": SURFACE, "edgecolor": h["color"], "alpha": 0.9, "lw": 0.7},
                zorder=6.2,
            )
            handles.append(
                Line2D(
                    [0], [0], marker="*", color="none", markerfacecolor=h["color"],
                    markeredgecolor=SURFACE, markersize=10,
                    label=f"{written} ({n_dist} dist., {pop_share:.1f}% pop)",
                )
            )
            hubs_plotted.append({
                "rank": h["rank"],
                "name": h["name"],
                "state": h["state"],
                "latitude": h["latitude"],
                "longitude": h["longitude"],
                "assigned_districts": n_dist,
                "pop_2026_share_pct": pop_share,
            })

        ax.set_xlim(vx0, vx1)
        ax.set_ylim(vy0, vy1)
        ax.set_aspect("equal")
        ax.set_axis_off()

        usual = f"Selected {len(hubs)}-Hub Logistics Network"
        title = _legible(optimization_result.get("title") or usual, usual)
        fig.suptitle(title, y=0.962, fontsize=12.6, fontweight="bold", color=TEXT)
        total_assigned = int((districts_disp["_hub_idx"] >= 0).sum())
        pop_label = "2026 est. pop" if pop_col == "pop_2026_projected" else "pop"
        fig.text(
            0.5,
            0.924,
            f"{len(hubs)} hubs  ·  {total_assigned} districts ({assignment_method})  ·  Share of mainland {pop_label}",
            fontsize=8.0,
            color=MUTED,
            ha="center",
        )
        ax.legend(
            handles=handles,
            title="Selected hubs",
            title_fontsize=7.6,
            loc=_legend_corner(view, "lower left"),
            fontsize=6.6,
            frameon=True,
            facecolor=SURFACE,
            edgecolor=BORDER,
            framealpha=0.94,
            ncol=1 if len(handles) <= 11 else 2,       # two columns would reach Ladakh
        )

        _add_footer(fig, (SOI_FOOTER, OSM_FOOTER))
        fig.subplots_adjust(left=0.02, right=0.98, top=0.895, bottom=0.085)
        nbytes = _save_under_limit(fig, output_path, facecolor=SURFACE, initial_dpi=155)

    return {
        "status": "success",
        "output_path": str(output_path),
        "bytes": nbytes,
        "num_hubs": len(hubs_plotted),
        "hubs_plotted": hubs_plotted,
    }


# --------------------------------------------------------------------------- #
# 5. Places of a planning study
# --------------------------------------------------------------------------- #

# One blue and one clay pole with neutral greys between them; the marker says the same as the colour.
BETTER, WORSE, NEUTRAL, DARK = "#1B6CA8", "#B5442E", "#7d766c", "#2b2723"


@dataclass(frozen=True)
class MapGroup:
    """Places drawn alike, with their line in the legend."""
    label: str
    points: Sequence[tuple[float, float]]        # (latitude, longitude)
    color: str = NEUTRAL
    marker: str = "o"
    size: float = 34.0
    hollow: bool = False
    names: Sequence[str] = ()                    # written beside the points when given, blank for none


@functools.lru_cache(maxsize=2)
def _study_outline(path: str, mtime_ns: int) -> gpd.GeoDataFrame:
    """State outlines ready to draw. 500 m of simplification is under a pixel at the scale of these maps."""
    states = _load_admin_layer(Path(path), "india_states_lgd", ["state"])
    return gpd.GeoDataFrame({"state": states.state}, geometry=states.geometry.simplify(0.005, preserve_topology=True), crs=4326).to_crs(DISPLAY_CRS)


def render_study_map(data_dir: Path, *, title: str, subtitle: str, groups: Sequence[MapGroup],
                     links: Sequence[tuple[tuple[float, float], tuple[float, float], float]] = ()) -> bytes:
    """PNG bytes. ``links`` are (from, to, share of the thickest line); straight lines, not routes."""
    places = [p for g in groups for p in g.points]
    if not places:
        raise ValueError("A study map needs at least one place")
    stamp = next(p.stat().st_mtime_ns for p in (data_dir / "administrative" / f"india_states_lgd.{e}" for e in ("parquet", "geojson")) if p.is_file())
    states = _study_outline(str(data_dir), stamp)
    lats, lons = zip(*places)
    x0, y0, x1, y1 = view = _viewport_display_bounds(min(lons), min(lats), max(lons), max(lats), pad_fraction=0.05, min_pad_deg=0.9)
    width, height = x1 - x0, y1 - y0
    visible = states.clip((x0, y0, x1, y1))
    visible = visible[visible.area > 0.02 * width * height]

    def shown(point: tuple[float, float]) -> tuple[float, float]:
        return _TO_DISPLAY.transform(point[1], point[0])

    with RENDER_LOCK, rc_context({"text.parse_math": False}):       # names are the user's: a $ in them is not a formula
        fig, ax = map_figure(figsize=(8.6, max(5.4, min(9.6, 8.6 * height / width + 1.5))), dpi=140)
        fig.patch.set_facecolor(SURFACE)
        states.plot(ax=ax, facecolor=STATE_FILL, edgecolor=STATE_EDGE, linewidth=0.7, zorder=1)
        if view != INDIA_VIEW and len(visible) <= 8:                      # a national map needs no state names, and they would hide the places
            for name, inside in zip(visible.state, visible.geometry.representative_point()):
                ax.text(inside.x, inside.y, name.upper(), fontsize=6.6, color=STATE_EDGE, ha="center", va="center", zorder=1.5)
        for start, end, share in links:
            (ax0, ay0), (ax1, ay1) = shown(start), shown(end)
            ax.plot([ax0, ax1], [ay0, ay1], color=NEUTRAL, linewidth=0.5 + 2.6 * float(share), alpha=0.5, solid_capstyle="round", zorder=2)
        handles = []
        for order, g in enumerate(groups):
            if not g.points:
                continue
            line = g.marker in "xX+"
            style = {"marker": g.marker, "facecolor": "none" if g.hollow else g.color, "edgecolor": g.color if g.hollow else SURFACE,
                     "linewidth": 1.3 if g.hollow else 0.8}
            xs, ys = zip(*(shown(p) for p in g.points))
            ax.scatter(xs, ys, s=g.size, zorder=4 + order * 0.1, **style)
            for x, y, name in zip(xs, ys, g.names):
                if not (name := _legible(name, "")):
                    continue
                ax.annotate(name, (x, y), xytext=(6, 5), textcoords="offset points", fontsize=7.4, color=TEXT, zorder=7,
                            bbox={"boxstyle": "round,pad=0.18", "facecolor": SURFACE, "edgecolor": "none", "alpha": 0.86})
            handles.append(Line2D([0], [0], linestyle="none", marker=g.marker, markersize=10 if g.marker == "*" else 7, markeredgewidth=style["linewidth"],
                                  markerfacecolor=style["facecolor"], markeredgecolor=g.color if g.hollow or line else SURFACE,
                                  label=f"{g.label} ({len(g.points):,})"))
        ax.set_xlim(x0, x1)
        ax.set_ylim(y0, y1)
        ax.set_aspect("equal")
        ax.set_axis_off()
        fig.suptitle(_legible(title, "Map of this case"), y=0.975, fontsize=11.5, fontweight="bold", color=TEXT)
        fig.text(0.5, 0.925, subtitle, fontsize=8.0, color=MUTED, ha="center")
        fig.legend(handles=handles, loc="lower center", bbox_to_anchor=(0.5, 0.062), ncol=min(3, len(handles)), fontsize=7.6, frameon=False,
                   handletextpad=0.4, columnspacing=1.6)
        _add_footer(fig, (SOI_FOOTER, OSM_FOOTER))
        rows = -(-len(handles) // 3)
        fig.subplots_adjust(left=0.02, right=0.98, top=0.905, bottom=0.075 + 0.032 * rows)
        return _png_under_limit(fig, initial_dpi=140)
