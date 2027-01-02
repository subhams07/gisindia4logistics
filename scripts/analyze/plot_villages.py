"""
scripts/analyze/plot_villages.py
Interactive and Static Map Plotting Engine for India's 658,248 villages.

Generates:
1. Interactive Leaflet HTML maps with choropleth village polygons, popups, and facility overlays.
2. High-resolution cartographic static PNG maps.
"""

import sys
import threading
import time
import io
import json
import html
import os
import re
import argparse
from pathlib import Path
from typing import Any
import pandas as pd
import geopandas as gpd
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.figure import Figure

sys.path.insert(0, ".")
from scripts.clean.standardize import DATA_DIR

# Koraput x Ganjam (South Odisha) accessibility palette
KORAPUT_GANJAM_COLORS = [
    "#1E5468",  # < 5 km (Excellent) — Gopalpur Sea
    "#3E5C45",  # 5-10 km (Good) — Deomali Moss
    "#D99B38",  # 10-25 km (Moderate) — Kewda / Alasi Gold
    "#C15B47",  # 25-50 km (Distant) — Laterite Clay
    "#7D2434",  # > 50 km (Isolated) — Berhampur Maroon
]
KORAPUT_GANJAM_NODATA = "#A89F94"  # Eastern Ghats Stone

METRIC_LABELS = {
    "dist_rail_station_km": "Distance to Nearest Railway Station (km)",
    "dist_nh_km": "Distance to Nearest National Highway (km)",
    "dist_icd_km": "Distance to Nearest Inland Container Depot (km)",
    "dist_freight_terminal_km": "Distance to Nearest Freight Terminal (GCT) (km)",
    "dist_port_km": "Distance to Nearest Commercial Sea Port (km)",
    "dist_air_cargo_km": "Distance to Nearest Air Cargo Terminal (km)",
    "dist_mmlp_km": "Distance to Nearest Multimodal Logistics Park (km)",
    "dist_toll_plaza_km": "Distance to Nearest Toll Plaza (km)"
}


def safe_filename_component(value: str) -> str:
    """Convert a geography name to a safe output filename component."""
    component = re.sub(r"[^a-z0-9_-]+", "_", value.strip().lower()).strip("_-")
    if not component:
        raise ValueError("A non-empty state or district name is required")
    return component


def write_whole(path: Path, data: bytes) -> None:
    """Put a finished picture in place in one step: another program drawing the same map must not read half of it."""
    part = Path(path).with_name(f"{Path(path).name}.{os.getpid()}.part")
    part.write_bytes(data)
    try:
        for wait in (0.02, 0.05, 0.1, 0.2, 0.5, 1.0):
            try:
                os.replace(part, path)
                return
            except PermissionError:  # Windows, while somebody reads the picture that is there
                time.sleep(wait)
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)


def validate_metric(metric: str) -> str:
    if metric not in METRIC_LABELS:
        supported = ", ".join(sorted(METRIC_LABELS))
        raise ValueError(f"Unsupported accessibility metric '{metric}'. Supported values: {supported}")
    return metric


def _json_for_script(value: Any) -> str:
    """Serialize JSON without allowing embedded data to terminate a script tag."""
    return json.dumps(value, ensure_ascii=False).replace("</", "<\\/")


def load_district_villages_gdf(state: str, district: str, *, data_dir: Path | None = None) -> gpd.GeoDataFrame:
    """Loads village geometries for a district and merges pre-computed accessibility metrics."""
    slug = safe_filename_component(state)
    root = Path(data_dir) if data_dir is not None else DATA_DIR
    admin_dir = (root / "administrative").resolve()
    
    p_poly = (admin_dir / "villages_parquet" / f"{slug}_soi_villages.parquet").resolve()
    if not p_poly.is_relative_to(admin_dir):
        raise ValueError(f"Invalid state path traversal attempt: '{state}'")
    if not p_poly.exists():
        raise FileNotFoundError(f"No village geometry file found for state '{state}'")
    gdf = gpd.read_parquet(p_poly)

    # Filter district
    d_col = "district" if "district" in gdf.columns else ("dtname" if "dtname" in gdf.columns else None)
    if not d_col:
        raise ValueError("Could not find district column in village dataset")

    from scripts.analyze.village_access_io import read_village_access, resolve_village_access_path

    p_acc = resolve_village_access_path(root / "analysis" / f"{slug}_village_access.csv")
    acc_df = read_village_access(p_acc) if p_acc.is_file() else None
    wanted = district.lower()
    source_sel = (gdf[d_col].astype("string").str.lower() == wanted).fillna(False).to_numpy()

    # 2. Access metrics table. nearest_facility writes one row per geometry row,
    # in file order, carrying the CURRENT LGD district (village files keep the
    # older SoI names/codes), so align by position and accept either name.
    # village_code is not unique within a state and is not a safe join key.
    if acc_df is not None and len(acc_df) == len(gdf) and "district" in acc_df.columns:
        acc_df.index = gdf.index
        sel = (acc_df["district"].astype("string").str.lower() == wanted).fillna(False).to_numpy()
        if not sel.any():
            sel = source_sel
        if not sel.any():
            raise ValueError(f"District '{district}' not found in state '{state}' village dataset")
        return gdf[sel].join(acc_df[sel], rsuffix="_acc")

    gdf_dist = gdf[source_sel].copy()
    if gdf_dist.empty:
        raise ValueError(f"District '{district}' not found in state '{state}' village dataset")

    if acc_df is not None:
        # Match by village_code or village name
        acc_dist = acc_df[acc_df.district.astype("string").str.lower() == wanted]
        if not acc_dist.empty:
            if "village_code" in gdf_dist.columns and "village_code" in acc_dist.columns:
                gdf_dist["vcode_str"] = gdf_dist["village_code"].astype("string")
                acc_dist["vcode_str"] = acc_dist["village_code"].astype("string")
                merged = gdf_dist.merge(acc_dist, on="vcode_str", how="left", suffixes=("", "_acc"))
                if not merged.empty:
                    gdf_dist = merged
            elif "village" in gdf_dist.columns and "village" in acc_dist.columns:
                merged = gdf_dist.merge(acc_dist, on="village", how="left", suffixes=("", "_acc"))
                if not merged.empty:
                    gdf_dist = merged

    return gdf_dist


METRIC_OVERLAY_SPECS = {
    "dist_rail_station_km": ("rail/railway_stations.csv", "station_name", "station_code", "Rail Station", "R", "#2563eb"),
    "dist_freight_terminal_km": ("rail/freight_terminals.csv", "name", "station_code", "GCT Terminal", "GCT", "#0f766e"),
    "dist_icd_km": ("logistics_hubs/icds.csv", "name", "hub_code", "ICD / CFS", "ICD", "#7c3aed"),
    "dist_port_km": ("logistics_hubs/ports.csv", "name", "hub_code", "Sea Port", "PORT", "#0369a1"),
    "dist_air_cargo_km": ("logistics_hubs/air_cargo.csv", "name", "hub_code", "Air Cargo", "AIR", "#0284c7"),
    "dist_mmlp_km": ("logistics_hubs/mmlps.csv", "name", "hub_code", "MMLP", "MMLP", "#b45309"),
    "dist_toll_plaza_km": ("roads/toll_plazas.csv", "name", "toll_id", "Toll Plaza", "TOLL", "#dc2626"),
    "dist_nh_km": ("roads/toll_plazas.csv", "name", "toll_id", "NH Toll Plaza", "NH", "#dc2626"),
}


def generate_leaflet_html(
    gdf: gpd.GeoDataFrame,
    state: str,
    district: str,
    metric: str = "dist_rail_station_km",
    *,
    data_dir: Path | None = None,
) -> str:
    """Generates a standalone, responsive Leaflet.js interactive HTML map."""
    validate_metric(metric)
    root = Path(data_dir) if data_dir is not None else DATA_DIR
    centroid = gdf.geometry.union_all().centroid
    center_lat, center_lon = centroid.y, centroid.x
    metric_title = METRIC_LABELS[metric]
    state_html = html.escape(state)
    district_html = html.escape(district)
    district_upper_html = html.escape(district.upper())
    metric_title_html = html.escape(metric_title)

    # Convert to GeoJSON dict
    geojson_data = json.loads(gdf.to_json())

    # Overlay facilities matching the selected metric (within padded district bounds)
    facilities = []
    rel_path, name_col, code_col, fac_label, badge_text, badge_color = METRIC_OVERLAY_SPECS.get(
        metric, METRIC_OVERLAY_SPECS["dist_rail_station_km"]
    )
    p_fac = root / rel_path
    if p_fac.exists():
        fac_df = pd.read_csv(p_fac)
        if {"latitude", "longitude"}.issubset(fac_df.columns):
            fac_df = fac_df.dropna(subset=["latitude", "longitude"])
            bounds = gdf.total_bounds  # [minx, miny, maxx, maxy]
            pad = 0.25 if metric in {"dist_icd_km", "dist_port_km", "dist_air_cargo_km", "dist_mmlp_km"} else 0.15
            nearby = fac_df[
                fac_df.longitude.between(bounds[0] - pad, bounds[2] + pad)
                & fac_df.latitude.between(bounds[1] - pad, bounds[3] + pad)
            ]
            for _, r in nearby.iterrows():
                facilities.append({
                    "name": str(r.get(name_col) or r.get("name") or fac_label),
                    "type": fac_label,
                    "code": "" if pd.isna(r.get(code_col)) else str(r.get(code_col, "")),
                    "lat": float(r["latitude"]),
                    "lon": float(r["longitude"]),
                    "badge": badge_text,
                    "color": badge_color,
                })

    html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>GIS4Logistics — {district_html} Village Map ({metric_title_html})</title>
    <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
    <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
    <style>
        body, html {{ margin: 0; padding: 0; height: 100%; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; }}
        #map {{ width: 100%; height: 100%; }}
        .info-panel {{
            position: absolute; top: 10px; right: 10px; z-index: 1000;
            background: white; padding: 14px 18px; border-radius: 8px;
            box-shadow: 0 2px 10px rgba(0,0,0,0.2); max-width: 320px;
        }}
        .legend {{
            position: absolute; bottom: 25px; right: 10px; z-index: 1000;
            background: white; padding: 10px 14px; border-radius: 6px;
            box-shadow: 0 2px 8px rgba(0,0,0,0.2); font-size: 12px; line-height: 18px;
        }}
        .legend i {{ width: 16px; height: 16px; float: left; margin-right: 8px; opacity: 0.85; border-radius: 3px; }}
        .header-title {{ font-size: 16px; font-weight: 700; margin-bottom: 4px; color: #1e293b; }}
        .header-subtitle {{ font-size: 12px; color: #64748b; margin-bottom: 8px; }}
    </style>
</head>
<body>
    <div id="map"></div>
    <div class="info-panel">
        <div class="header-title">{district_upper_html} ({state_html})</div>
        <div class="header-subtitle">{len(gdf):,} Villages</div>
        <div style="font-size: 13px; font-weight: 600; color: #0284c7;">{metric_title_html}</div>
        <div id="village-detail" style="margin-top: 8px; font-size: 12px; color: #334155;">
            Hover or click on any village to inspect accessibility metrics.
        </div>
    </div>
    <div class="legend">
        <b>{metric_title_html}</b><br>
        <i style="background: #1E5468"></i> &lt; 5 km (Excellent)<br>
        <i style="background: #3E5C45"></i> 5 &ndash; 10 km (Good)<br>
        <i style="background: #D99B38"></i> 10 &ndash; 25 km (Moderate)<br>
        <i style="background: #C15B47"></i> 25 &ndash; 50 km (Distant)<br>
        <i style="background: #7D2434"></i> &gt; 50 km (Isolated)<br>
        <i style="background: #A89F94"></i> No data
    </div>

    <script>
        const map = L.map('map').setView([{center_lat}, {center_lon}], 10);
        
        // CartoDB Positron Basemap
        L.tileLayer('https://{{s}}.basemaps.cartocdn.com/light_all/{{z}}/{{x}}/{{y}}{{r}}.png', {{
            attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OSM</a>, &copy; <a href="https://carto.com/">CARTO</a> | Survey of India / GIS4Logistics',
            maxZoom: 19
        }}).addTo(map);

        const villageData = {_json_for_script(geojson_data)};
        const metricKey = {_json_for_script(metric)};

        function escapeHtml(value) {{
            return String(value ?? 'N/A')
                .replaceAll('&', '&amp;')
                .replaceAll('<', '&lt;')
                .replaceAll('>', '&gt;')
                .replaceAll('"', '&quot;')
                .replaceAll("'", '&#039;');
        }}

        function getColor(d) {{
            if (d === undefined || d === null || isNaN(d)) return '#A89F94';
            return d <= 5  ? '#1E5468' :
                   d <= 10 ? '#3E5C45' :
                   d <= 25 ? '#D99B38' :
                   d <= 50 ? '#C15B47' :
                             '#7D2434';
        }}

        function style(feature) {{
            const val = feature.properties[metricKey];
            return {{
                fillColor: getColor(val),
                weight: 1,
                opacity: 0.8,
                color: '#5A5248',
                fillOpacity: 0.7
            }};
        }}

        function highlightFeature(e) {{
            const layer = e.target;
            layer.setStyle({{ weight: 3, color: '#0f172a', fillOpacity: 0.9 }});
            layer.bringToFront();
            const p = layer.feature.properties;
            const val = p[metricKey] !== undefined ? p[metricKey] + ' km' : 'N/A';
            document.getElementById('village-detail').innerHTML = `
                <b>${{escapeHtml(p.village || p.name || 'Village')}}</b><br>
                Sub-district: ${{escapeHtml(p.sub_district)}}<br>
                LGD Code: ${{escapeHtml(p.village_code)}}<br>
                <b>${{escapeHtml(metricKey.replace(/_/g, ' '))}}:</b> <span style="color:#0284c7; font-weight:700;">${{escapeHtml(val)}}</span><br>
                Nearest Rail: ${{escapeHtml(p.nearest_rail_station)}}<br>
                Nearest ICD: ${{escapeHtml(p.nearest_icd)}}
            `;
        }}

        function resetHighlight(e) {{
            geojsonLayer.resetStyle(e.target);
        }}

        const geojsonLayer = L.geoJson(villageData, {{
            style: style,
            onEachFeature: function(feature, layer) {{
                layer.on({{
                    mouseover: highlightFeature,
                    mouseout: resetHighlight,
                    click: highlightFeature
                }});
            }}
        }}).addTo(map);

        // Fit map to layer bounds
        map.fitBounds(geojsonLayer.getBounds());

        // Overlay facilities matching the selected metric
        const facilities = {_json_for_script(facilities)};
        facilities.forEach(f => {{
            const icon = L.divIcon({{
                className: 'custom-icon',
                html: `<div style="background:${{escapeHtml(f.color || '#2563eb')}}; color:white; font-size:9px; font-weight:700; padding:2px 5px; border-radius:4px; border:1px solid white; white-space:nowrap;">${{escapeHtml(f.badge || 'HUB')}}</div>`,
                iconSize: [28, 18]
            }});
            const codeText = f.code ? ` (${{escapeHtml(f.code)}})` : '';
            L.marker([f.lat, f.lon], {{ icon }})
             .bindPopup(`<b>${{escapeHtml(f.name)}}</b>${{codeText}}<br>${{escapeHtml(f.type)}}`)
             .addTo(map);
        }});
    </script>
</body>
</html>
"""
    return html_content


def map_figure(*, figsize, dpi):
    """Render in HTTP workers without creating a GUI or changing the caller's pyplot backend."""
    figure = Figure(figsize=figsize, dpi=dpi)
    FigureCanvasAgg(figure)
    return figure, figure.subplots()


def plot_villages_static(gdf: gpd.GeoDataFrame, state: str, district: str, metric: str = "dist_rail_station_km", output_png: Path = None):
    """Renders a publication-quality static PNG map of district villages using Matplotlib."""
    validate_metric(metric)
    if output_png is None:
        output_png = DATA_DIR / "analysis" / f"{safe_filename_component(district)}_{metric}.png"

    fig, ax = map_figure(figsize=(10, 10), dpi=300)
    metric_title = METRIC_LABELS.get(metric, metric)

    # Plot choropleth using Koraput x Ganjam (South Odisha) accessibility ramp
    cmap = LinearSegmentedColormap.from_list("koraput_ganjam", KORAPUT_GANJAM_COLORS)
    gdf.plot(
        column=metric,
        ax=ax,
        cmap=cmap,
        missing_kwds={"color": KORAPUT_GANJAM_NODATA},
        legend=True,
        legend_kwds={"label": metric_title, "orientation": "horizontal", "shrink": 0.6, "pad": 0.05},
        edgecolor="#5A5248",
        linewidth=0.4
    )

    ax.set_title(f"{district.upper()} ({state.title()}) — Village Accessibility\n{metric_title}", fontsize=14, fontweight="bold", pad=12)
    ax.axis("off")
    fig.text(0.01, 0.01, MAP_FOOTER, fontsize=7, color="#6b6158")
    fig.tight_layout()
    picture = io.BytesIO()
    fig.savefig(picture, format="png", bbox_inches="tight")
    write_whole(output_png, picture.getvalue())
    fig.clear()
    return output_png


OUTPUT_FORMATS = {"html": (".html",), "png": (".png",), "both": (".html", ".png")}


def village_map_paths(state: str, district: str, metric: str, output_format: str,
                      output_dir: Path, output_path=None) -> dict:
    """Destination per output kind ("html", "png").

    Default: ``<output_dir>/<state>_<district>_village_<metric>_map.<ext>``. A given
    ``output_path`` must end in .html or .png; with ``output_format="both"`` the other
    file takes the same name with the other suffix. Any other suffix, or a suffix the
    format does not produce, is an error rather than being ignored.
    """
    if output_format not in OUTPUT_FORMATS:
        raise ValueError("output_format must be one of: html, png, both")
    suffixes = OUTPUT_FORMATS[output_format]
    if output_path is None:
        stem = Path(output_dir) / (f"{safe_filename_component(state)}_{safe_filename_component(district)}"
                                   f"_village_{metric}_map")
    else:
        given = Path(output_path)
        if given.suffix.lower() not in suffixes:
            allowed = " or ".join(suffixes)
            raise ValueError(f"output_path must end in {allowed} for output_format '{output_format}'")
        stem = given.with_suffix("")
    return {suffix[1:]: stem.with_suffix(suffix) for suffix in suffixes}


_RENDER_LOCK = threading.Lock()
RENDER_LOCK = _RENDER_LOCK  # shared with plot_districts: one matplotlib map at a time per process
MAP_FOOTER = ("Boundaries: Survey of India, indicative; not an authoritative depiction of India's boundaries. "
              "Distances: GISIndia4Logistics village access (straight line).")


def render_village_map(state: str, district: str, metric: str = "dist_rail_station_km",
                       output_format: str = "html", *, output_dir: Path, output_path=None,
                       data_dir: Path | None = None) -> dict:
    """Write a district's village accessibility map; the one implementation behind SDK, MCP and CLI.

    ``state`` must already be canonical and its paths validated by the caller.
    Returns {"status", "state", "district", "metric", "villages_count",
    "outputs": {"html_map_path"?, "png_map_path"?}}.

    One map at a time per process: matplotlib's pyplot state is not thread-safe,
    and a large district holds several hundred MB while it renders.
    """
    with _RENDER_LOCK:
        return _render_village_map(state, district, metric, output_format,
                                   output_dir=output_dir, output_path=output_path, data_dir=data_dir)


def _render_village_map(state, district, metric, output_format, *, output_dir, output_path, data_dir=None):
    validate_metric(metric)
    paths = village_map_paths(state, district, metric, output_format, output_dir, output_path)
    gdf = load_district_villages_gdf(state=state, district=district, data_dir=data_dir)
    outputs = {}
    for kind, path in paths.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        if kind == "html":
            path.write_text(
                generate_leaflet_html(gdf=gdf, state=state, district=district, metric=metric, data_dir=data_dir),
                encoding="utf-8",
            )
        else:
            plot_villages_static(gdf=gdf, state=state, district=district, metric=metric, output_png=path)
        outputs[f"{kind}_map_path"] = str(path)
    return {"status": "success", "state": state, "district": district, "metric": metric,
            "villages_count": len(gdf), "outputs": outputs}


def main():
    from scripts.analyze.producer_io import standalone_output_dir
    from scripts.clean.standardize import clean_state_name

    parser = argparse.ArgumentParser(description="GIS4Logistics Village Plotting Engine")
    parser.add_argument("--state", type=str, required=True, help="State name (e.g. 'Haryana', 'Maharashtra')")
    parser.add_argument("--district", type=str, required=True, help="District name (e.g. 'Ambala', 'Pune')")
    parser.add_argument("--metric", type=str, default="dist_rail_station_km", help="Accessibility metric column")
    parser.add_argument("--format", type=str, choices=["html", "png", "both"], default="both", help="Output format")
    parser.add_argument("--output", type=str, help="Output file (.html or .png); default: outputs/maps/")
    args = parser.parse_args()

    state = clean_state_name(args.state)
    if state is None:
        raise SystemExit(f"Unknown state '{args.state}'")
    result = render_village_map(state, args.district, args.metric, args.format,
                                output_dir=standalone_output_dir() / "maps", output_path=args.output)
    print(f"Mapped {result['villages_count']} villages for {args.district}, {state}")
    for path in result["outputs"].values():
        print(f"Wrote {path}")


if __name__ == "__main__":
    main()
