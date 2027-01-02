"""
plot_districts.py — District choropleth of one registered metric, for a state or all India.

The metric comes from the district metric registry
(server/services/logistics_insights.py); boundaries are the Survey of India
ABDB district layer (India's official depiction), labelled indicative. Shares
the village map's render lock: matplotlib's pyplot is not thread-safe.

    python -m scripts.analyze.plot_districts --metric port_drive_time_hours --state Gujarat
"""
from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

FOOTER_LINES = (
    "Boundaries: Survey of India ABDB, indicative; not an authoritative depiction of India's boundaries.",
    "Source: GISIndia4Logistics. Road-derived metrics use OpenStreetMap data © OpenStreetMap contributors (ODbL).",
)
# Koraput x Ganjam ramps (light): index 0 = smallest values.
RAMP_LOWER_IS_BETTER = ["#f4e8dc", "#dfaa8f", "#c15b47", "#8f2d27", "#4d1716"]   # far / slow = dark red
RAMP_HIGHER_IS_BETTER = ["#dcecef", "#8cc1cc", "#2e788e", "#1e5468", "#10313e"]  # high share = dark blue
NODATA, SURFACE, TEXT, MUTED = "#dcd3c6", "#faf6ee", "#1b1917", "#6b6158"


def legend_decimals(edges, unit: str) -> int:
    """One number format per legend, chosen from its largest edge."""
    top = max((abs(float(e)) for e in edges), default=0.0)
    if unit.startswith("persons") or top >= 1000:
        return 0
    return 1 if top >= 10 else 2


def _format(value: float, decimals: int) -> str:
    return f"{value:,.{decimals}f}"


def class_breaks(values: np.ndarray, classes: int = 5) -> np.ndarray:
    """Quantile class edges (inner breaks only), de-duplicated."""
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return np.array([])
    edges = np.unique(np.quantile(finite, np.linspace(0, 1, classes + 1)[1:-1]))
    return edges[(edges > finite.min()) & (edges <= finite.max())]


def render_district_map(store, metric: str, state: str | None = None, *, output_dir: Path,
                        output_path: Path | None = None) -> dict:
    """Write a PNG choropleth of `metric` for a state (or India); returns a summary with the file path."""
    from matplotlib.patches import Patch

    from scripts.analyze.plot_villages import RENDER_LOCK, map_figure, safe_filename_component, write_whole
    from server.services import logistics_insights as li

    definition = li.metric_registry().get(metric)
    if definition is None:
        raise li.ToolInputError(f"Unknown metric. Registered metrics: {', '.join(li.metric_registry())}")
    canon = li.canonical_state(state)
    path = Path(store.data_dir) / "administrative" / "india_districts_lgd.parquet"
    polygons = li._polygons_cached(str(path), li._mtime(path), ("state", "district", "district_code")).copy()
    if canon:
        polygons = polygons[polygons["state"] == canon]
        if polygons.empty:
            raise li.PlaceNotFoundError(f"No districts found for '{canon}'.")
    table = li.district_table(store)
    values = dict(zip(table["_key"], li._metric_values(table, definition)))
    polygons["_value"] = [values.get(li._district_key(s, c, d), np.nan)
                          for s, c, d in zip(polygons["state"], polygons["district_code"], polygons["district"])]
    polygons["geometry"] = polygons.geometry.simplify(0.01 if canon is None else 0.002, preserve_topology=True)
    polygons = polygons.to_crs(7755)  # display only; nothing is measured in this projection

    vals = polygons["_value"].to_numpy(dtype=float)
    breaks = class_breaks(vals)
    ramp = RAMP_HIGHER_IS_BETTER if definition["direction"] == "higher_is_better" else RAMP_LOWER_IS_BETTER
    n_classes = len(breaks) + 1
    colors = [ramp[round(i * (len(ramp) - 1) / max(n_classes - 1, 1))] for i in range(n_classes)]
    klass = np.searchsorted(breaks, vals, side="left")
    fills = [colors[k] if np.isfinite(v) else NODATA for k, v in zip(klass, vals)]
    finite = vals[np.isfinite(vals)]
    edges = [finite.min(), *breaks, finite.max()] if finite.size else []
    decimals = legend_decimals(edges, definition["unit"])
    legend = []
    for i in range(n_classes if finite.size else 0):
        label = f"{_format(edges[i], decimals)} – {_format(edges[i + 1], decimals)}"
        legend.append({"range": label, "color": colors[i]})
    caveats = dict(zip(table["_key"], li._metric_caveats(store, table, definition)))
    warnings = [caveats.get(li._district_key(s, c, d))
                for s, c, d in zip(polygons["state"], polygons["district_code"], polygons["district"])]
    flagged = {f"{d} ({s})": text for s, d, text in zip(polygons["state"], polygons["district"], warnings) if text}
    dfc = metric == "modal_shift_savings_pct" and bool(flagged)
    summary = {}
    if dfc:
        summary = {"unconfirmed_dfc_districts": len(flagged), "station_warnings": flagged,
                   "note": "Dotted districts rely on an unconfirmed DFC station. Verify access before using these savings."}
    elif flagged:
        summary = {"long_detour_districts": len(flagged), "examples": list(flagged)[:10],
                   "note": f"Modelled road route over {li.DETOUR_RATIO:g}x the straight line; gis_rank_districts shows "
                           "each district's caveat."}

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    scope_name = canon or "India"
    output_path = Path(output_path) if output_path else (
        output_dir / f"{safe_filename_component(scope_name)}_districts_{metric}.png")
    with RENDER_LOCK:
        fig, ax = map_figure(figsize=(8, 9), dpi=150)
        fig.patch.set_facecolor(SURFACE)
        width = 0.25 if canon is None else 0.5
        has_data = np.isfinite(vals)
        if has_data.any():
            polygons[has_data].plot(ax=ax, color=[f for f, ok in zip(fills, has_data) if ok], edgecolor="#5A5248",
                                    linewidth=width)
        if (~has_data).any():  # hatched, so "no data" never reads as the lightest class
            polygons[~has_data].plot(ax=ax, facecolor=NODATA, edgecolor="#8a7f72", hatch="////", linewidth=width)
        if dfc:
            polygons[np.array([bool(w) for w in warnings])].plot(ax=ax, facecolor="none", edgecolor="#d18634",
                                                               hatch="...", linewidth=width)
        ax.set_axis_off()
        ax.set_title(f"{definition['label']}\n{scope_name}, by district", fontsize=12, fontweight="bold", color=TEXT)
        handles = [Patch(facecolor=item["color"], edgecolor="#5A5248", label=item["range"]) for item in legend]
        if (~has_data).any():
            handles.append(Patch(facecolor=NODATA, edgecolor="#8a7f72", hatch="////", label="No data"))
        if dfc:
            handles.append(Patch(facecolor=SURFACE, edgecolor="#d18634", hatch="...", label="Unconfirmed DFC station"))
        ax.legend(handles=handles, title=definition["unit"], loc="upper right" if canon is None else "lower left", fontsize=7, title_fontsize=8,
                  frameon=False)
        for i, line in enumerate(FOOTER_LINES):
            fig.text(0.01, 0.012 + 0.016 * (len(FOOTER_LINES) - 1 - i), line, fontsize=6, color=MUTED)
        picture = io.BytesIO()
        fig.savefig(picture, format=output_path.suffix[1:] or "png", bbox_inches="tight", facecolor=SURFACE)
        write_whole(output_path, picture.getvalue())
        fig.clear()
    return {
        "status": "success", "metric": metric, "metric_label": definition["label"], "unit": definition["unit"],
        "direction": definition["direction"], "scope": scope_name,
        "districts_mapped": int(np.isfinite(vals).sum()), "districts_without_data": int((~np.isfinite(vals)).sum()),
        "classes": legend, "outputs": {"png_map_path": str(output_path)},
        **({"caveats": summary} if summary else {}),
    }


def main():
    from server.dependencies import DataStore
    from scripts.analyze.producer_io import standalone_output_dir

    parser = argparse.ArgumentParser(description="District choropleth of a registered metric")
    parser.add_argument("--metric", required=True)
    parser.add_argument("--state", default=None, help="state or UT; omit for all India")
    parser.add_argument("--output", default=None, help="PNG path (default: outputs/maps/)")
    args = parser.parse_args()
    result = render_district_map(DataStore.get_instance(), args.metric, args.state,
                                 output_dir=standalone_output_dir() / "maps", output_path=args.output)
    print(f"Wrote {result['outputs']['png_map_path']} ({result['districts_mapped']} districts)")


if __name__ == "__main__":
    main()
