# GISIndia4Logistics — Complete User Manual

Welcome to **GISIndia4Logistics**, a strategic analytics platform under development for freight, supply chain, and spatial infrastructure analysis in India. Models are not operational route or tariff guarantees. Data has mixed source terms and unresolved redistribution conditions; see [DATA_LICENSE.md](../DATA_LICENSE.md).

This manual provides end-to-end guidance for data scientists, logistics professionals, software engineers, and AI developers.

---

## Table of Contents

1. [Architecture & Core Standards](#1-architecture--core-standards)
2. [Installation & Setup](#2-installation--setup)
3. [Working with Data in Python (GeoPandas & DuckDB)](#3-working-with-data-in-python-geopandas--duckdb)
4. [Analytical & Simulation Engines](#4-analytical--simulation-engines)
   - [4.1 Multi-Modal Freight Cost Optimizer](#41-multi-modal-freight-cost-optimizer)
   - [4.2 Highway Routes and Toll Estimate](#42-highway-routes-and-toll-estimate)
   - [4.3 Port Hinterland Gravity & Catchment Model](#43-port-hinterland-gravity--catchment-model)
   - [4.4 Village Accessibility Analysis](#44-village-accessibility-analysis)
   - [4.5 Drive-Time Isochrone Generation](#45-drive-time-isochrone-generation)
   - [4.6 Planning Studies](#46-planning-studies)
   - [4.7 The Atlas in the Browser](#47-the-atlas-in-the-browser)
5. [Interactive Village Mapping & Cartography](#5-interactive-village-mapping--cartography)
6. [Deploying the FastAPI REST Service & Docker](#6-deploying-the-fastapi-rest-service--docker)
7. [AI Agent & MCP Plugin Integration (Antigravity, Codex, Claude)](#7-ai-agent--mcp-plugin-integration)
8. [Importing into Desktop GIS (QGIS & ArcGIS)](#8-importing-into-desktop-gis-qgis--arcgis)
9. [Legal Compliance & Attribution](#9-legal-compliance--attribution)

---

## 1. Architecture & Core Standards

GISIndia4Logistics adheres strictly to national Indian spatial standards:

* **Coordinate Reference Systems (CRS)**:
  * **Canonical Storage**: `EPSG:4326` (WGS 84, Longitude/Latitude degrees).
  * **Distances and Areas**: Geodesic on the WGS 84 ellipsoid (`pyproj.Geod` / `graph_builder.geodesic_m`) for distances and lengths; Asia South Albers equal-area (`ESRI:102028`) for areas.
  * **Spatial Indexing & Display**: `EPSG:7755` (India National System Framework LCC) is used only for spatial indexing, snapping, and display geometry — never to report km or km².
* **Join Keys & Standardization**:
  * **Administrative Layers** use Local Government Directory (LGD) state and district codes where available. Four current districts lack a code, so keep state and district name together. Survey of India assigns its own numbers to newer sub-districts. Check the state and place before linking a sub-district to LGD. Village codes are text and can repeat within a state. See [join keys](data_standards.md#join-keys).
  * **Demographics**: Census 2011 residents of the 780 current districts, summed from unchanged districts, 2011 sub-districts or villages. The total, 1,210,854,977, and every state's total are those of the Census; `method` says how each district got its figure (see [model assumptions](model_assumptions.md), section 5).
  * **Railways**: Indian Railways alpha codes (`station_code`).
* **Hybrid Storage Architecture**:
  * Small layers stored in plain-text **GeoJSON & CSV** for human inspectability and web rendering.
  * Heavy layers (the highway network, 658k villages, 6.6k sub-districts) stored in **OGC GeoParquet** (`.parquet`), which reads about 10 times faster.

---

## 2. Installation & Setup

### Prerequisites
* Python 3.11 (the only version tested; `requires-python` allows 3.10+)
* Git

### Step-by-Step Setup
```bash
# 1. Clone the repository
git clone https://github.com/subhams07/gisindia4logistics.git
cd gisindia4logistics

# 2. Create and activate a virtual environment
python -m venv venv
# On Windows:
.\venv\Scripts\activate
# On Linux/macOS:
source venv/bin/activate

# 3. Install the package with development extras
pip install -e ".[dev]"

# 4. Optional: the checks that take seconds (writes docs/audit_report_fast.md); without --fast, the full audit
python scripts/audit/audit_all.py --fast

# 5. Run Python SDK and server verification test suites with pytest
python -m pytest tests/test_package.py tests/test_server.py
```

### Data location

**Data location.** The ~480 MB data directory ships with the Git repository, not with the Python package. If you install non-editably (a wheel, `pip install .`, or `pip install git+https://github.com/subhams07/gisindia4logistics`), also clone the repository and point the package at its data before starting Python, the CLI, the API server or the MCP server: `export GIS4LOGISTICS_DATA_PATH=/path/to/gisindia4logistics/data` (Windows: `set GIS4LOGISTICS_DATA_PATH=C:\path\to\gisindia4logistics\data`). The variable is read once, at import time. An editable install from the clone (`pip install -e .`) finds `data/` automatically. If the data cannot be found, the SDK raises `gisindia4logistics.sdk.DataNotFoundError` (a `DataIntegrityError`), the CLI prints `error: GISIndia4Logistics data not found at <path> ...` and exits 1, and MCP tools return `isError` with code `data_not_found`.

The CLI `serve` command (also the Docker entrypoint) checks for the data and refuses to start without it, while running `uvicorn server.app:app` directly does not perform that check. The MCP server (`gisindia4logistics mcp`) starts without data, prints a warning on stderr, and answers `initialize` and `tools/list` normally; only tool calls fail.

Two other locations are configurable the same way and, in a non-editable install, default to folders next to the installed `server` package (inside `site-packages`), which is often read-only or unwanted: `GIS4LOGISTICS_OUTPUT_PATH` (generated maps and reports; default `outputs/`) and `GIS4LOGISTICS_CACHE_PATH` (highway-graph cache; default `outputs/cache/`). Set both to writable directories of your choice.

---

## 3. Working with Data in Python (GeoPandas & DuckDB)

### 3.1 Loading Administrative Boundaries
```python
import geopandas as gpd
import pandas as pd

# Load 780 Current LGD Districts (GeoParquet or GeoJSON)
districts_gdf = gpd.read_parquet("data/administrative/india_districts_lgd.parquet")
# or: districts_gdf = gpd.read_file("data/administrative/india_districts_lgd.geojson")

# Load 6,636 LGD Sub-districts (Talukas/Tehsils)
subdistricts_gdf = gpd.read_parquet("data/administrative/india_subdistricts_lgd.parquet")

# Load Village Polygons for a State (e.g. Haryana)
haryana_villages_gdf = gpd.read_parquet("data/administrative/villages_parquet/haryana_soi_villages.parquet")

# A GeoJSON copy, for tools that do not read GeoParquet
haryana_villages_gdf.to_file("haryana_villages.geojson")
```

### 3.2 Loading Highway Network & Toll Plazas
```python
# Load 141,382 National Highway segments (641 NH and NE routes); rows with gap_fill are routing-only
# additions (links of real roads that join the graph, corridor shortcuts)
nh_gdf = gpd.read_parquet("data/roads/india_nh_network.parquet")
nh_gdf = nh_gdf[nh_gdf["gap_fill"].ne(True)]

# Filter NH-48 (Delhi-Mumbai-Chennai Golden Quadrilateral corridor)
nh48_gdf = nh_gdf[nh_gdf["ref"].str.contains("NH48", na=False)]

# Load 1,585 Clustered Toll Plazas
tolls_df = pd.read_parquet("data/roads/toll_plazas.parquet")
```

### 3.3 Querying Multi-Modal Logistics Hubs with DuckDB
DuckDB is optional and not a project dependency: install it with `pip install duckdb`.
```python
import duckdb

# Query major ports (no throughput threshold is applied here)
con = duckdb.connect()
res = con.execute("""
    SELECT name, state, city, latitude, longitude, capacity_notes
    FROM 'data/logistics_hubs/ports.csv'
    WHERE hub_type = 'major_port'
""").df()
print(res)
```

---

## 4. Analytical & Simulation Engines

The published outputs in `data/analysis/` are one manifest-validated set
(`producer_manifest.json`); regenerate them together with
`python -m scripts.analyze.stage4_generate` and publish them with `python -m scripts.analyze.stage4_publication`. Run on their own, the producer scripts
below write to `$GIS4LOGISTICS_OUTPUT_PATH` (default `outputs/`) and refuse to write
into a directory holding `producer_manifest.json` unless given `--allow-manifest-dir`.

### 4.1 Multi-Modal Freight Cost Optimizer
Compare generalized freight cost (₹/tonne) and transit time across **Road Trucking**, **Conventional Rail**, and **Dedicated Freight Corridor (DFC)**.

```bash
# Run simulation with default rates for all 780 districts
python scripts/analyze/intermodal_cost_engine.py

# Run with custom economic parameter overrides
python scripts/analyze/intermodal_cost_engine.py \
  --road-linehaul-rate 3.80 \
  --toll-cost-per-plaza 400.0 \
  --rail-base-rate 1.40 \
  --dfc-linehaul-rate 1.05 \
  --inventory-holding-rate 8.50 \
  --output-csv outputs/custom_freight_modal_split.csv
```

#### Python API Usage:
```python
import gisindia4logistics as gis

# Public SDK; payload_tons is shipment weight, not truck capacity.
result = gis.calculate_freight_cost(
    origin_district="Indore", payload_tons=24.0,
    road_linehaul_rate=3.80, toll_cost_per_plaza=400.0,
    dfc_linehaul_rate=1.05,
)
print(f"Optimal Mode: {result['optimal_mode']}")
print(f"Cost Road: ₹{result['road']['cost_per_ton_inr']:.2f}/t")
if result.get("dfc_rail") is not None:
    print(f"Cost DFC: ₹{result['dfc_rail']['cost_per_ton_inr']:.2f}/t")
print(f"Savings vs Road: {result['modal_shift_savings_pct']:.1f}%")
```

- Omit `target_port` to use the fastest of the 22 commercial ports by modelled road time.
- The DFC is priced only if a corridor station lies within 150 km of the origin and the port is JNPT, Mumbai, Kandla, Mundra, Pipavav, Hazira or Dahej. The model estimates the truck leg to the station at 1.4 times the straight-line distance. The Eastern DFC does not reach Kolkata, so no DFC cost is given there.
- `break_even_distance_km` is the first distance where rail or the DFC costs no more than road. A value of `0` means one of them already meets this condition at the origin. A value of `null` means neither ever does.
- Between two inland places (`POST /simulate/freight-cost/od`), rail and DFC also pay the truck leg at the destination; `truck_legs_km` lists them.
- **CO2 emissions**: Both freight-cost endpoints, SDK functions (`calculate_freight_cost`, `calculate_od_freight_cost`) and `gis_calculate_intermodal_freight_cost` report per-tonne and total CO2 (`co2_kg_per_ton`, `total_co2_kg`, `co2_savings_kg_per_ton`, `co2_savings_total_kg`, `co2_savings_pct`) using NITI Aayog & RMI (June 2021) factors for road and rail (`road_co2_g_per_tkm=101.0`, `rail_co2_g_per_tkm=11.5`). The DFC value (`dfc_co2_g_per_tkm=9.5`) is a model assumption. Override them via `custom_parameters` or the corresponding SDK/MCP keyword arguments.

---

### 4.2 Highway Routes and Toll Estimate
Strategic distance, driving hours and a modelled toll outlay on the National Highway network. Snapping, synthetic connectivity and source coverage limit accuracy.

```python
import gisindia4logistics as gis

route = gis.plan_highway_route(
    origin=(18.5204, 73.8567),                                       # a (latitude, longitude) pair
    destination={"type": "hub", "hub_type": "port", "name": "JNPT"}, # or a location reference
    vehicle_type="MAV_20T",
)
print(f"{route['distance_km']:.1f} km, {route['drive_time_formatted']}")
print(route["toll_estimate"]["plaza_count"], route["toll_estimate"]["cost_inr"])
print(route["route_quality"]["warnings"])
```

There is one route operation in each interface, and all of them call the same service: SDK `plan_highway_route`, REST `POST /api/v1/route/highway`, CLI `route` (add `--json` for the full result), MCP `gis_plan_highway_route`.

- **Ends**: a district (`{"type": "district", "district_code": 490}`, which resolves to a representative point, not necessarily the city centre), a hub, or a coordinate (`{"type": "coordinate", "latitude": ..., "longitude": ...}`). The SDK also takes `(latitude, longitude)` pairs and the CLI `lat,lon`.
- **Tolls**: `toll_estimate` is one plaza per 65 km (none under 40 km) at a modelled rate for the vehicle class. It is not the plazas on the route (use the MCP tool `gis_route_toll_plazas` for those) and not a FASTag tariff.
- **Route line**: `geometry_detail` is `none` by default; `simplified` or `full` adds GeoJSON with `[longitude, latitude]` coordinates.
- **Limits**: read `route_quality` and `metadata["limitations"]`; synthetic junction links, straight feeder legs to the network and ignored one-way rules mean this is not navigation.

---

### 4.3 Port Hinterland Gravity & Catchment Model
Models market capture probability $P_{ij}$ and contestability across all 22 commercial ports by default (`scope="commercial"`: 12 IPA major + 10 non-major; pass `scope="major"` for the legacy 12 IPA major ports only) using the Huff/Reilly gravity formulation:
$$P_{ij} = \frac{S_j^\alpha \cdot T_{ij}^{-\beta}}{\sum_{k} S_k^\alpha \cdot T_{ik}^{-\beta}}$$

```bash
# Run simulation with custom sensitivity exponents
python scripts/analyze/port_hinterland_model.py --alpha 0.90 --beta 1.70 --scope commercial
```

### 4.3b Multi-Hub Warehouse / DC Site Selection
Chooses 1–10 logistics hub locations over India's National Highway graph with a greedy start and Teitz-Bart swaps: a good set, not a proven best one (`p_median` or `max_coverage`, weighted by `pop_2026_projected`, `pop_2011`, or `uniform`):
- **REST:** `POST /api/v1/simulate/hub-locations` (supports `include_assignments=true` for per-district rows)
- **SDK:** `gis.optimize_hub_locations(num_hubs=3, candidate_pools=["mmlps", "icds"], objective="p_median")`
- **CLI:** `gisindia4logistics optimize-hubs --num-hubs 3 --pools mmlps,icds --objective p_median`
- **MCP:** `gis_optimize_hub_locations` (always compact: omits per-district assignments)

`custom_candidates` are sites of your own (name, latitude, longitude; REST, SDK and MCP). Given alone, only they are compared; name `candidate_pools` as well to add the facilities of these pools. `fixed_hubs` names candidates that belong to the solution in any case, such as a depot you already have ("Dadri ICD" finds "ICD Dadri"). A site of your own outside India is refused with its place in the list (latitude and longitude are often swapped), and `notes` names a site that no road reaches.

The first question takes up to a minute, half of it to load the highway network. Later questions about the same sites take about a second. The 318 industrial estates need one to two minutes the first time.

### 4.3c Route, Isochrone and Port Catchment PNG Maps
Static cartographic PNG maps on Survey of India indicative boundaries (areas measured in `ESRI:102028`, capped under 1 MB for inline MCP delivery):
- **Route map** (NH route with optional OSM toll plaza and DFC overlays + India inset):
  - REST `POST /api/v1/insights/maps/route`, SDK `gis.plot_route_map(...)`, CLI `gisindia4logistics plot-route`, MCP `gis_plot_route_map`
- **Hub network map** (the hubs of 4.3b with the districts each serves): SDK `gis.plot_hub_network_map(result)`, CLI `gisindia4logistics optimize-hubs --map hubs.png`
- **Catchment map** (`mode="isochrone"` for any of 22 ports or 20 MMLPs, or `mode="hinterland"` for live 22/12-port Huff gravity maps with optional state filter):
  - REST `POST /api/v1/insights/maps/catchment`, SDK `gis.plot_catchment_map(...)`, CLI `gisindia4logistics plot-catchment`, MCP `gis_plot_catchment_map`

---

### 4.4 Village Accessibility Analysis
Village access tables calculate geodesic straight-line proximity to infrastructure. District highway travel-time tables are separate network outputs; village proximity must not be presented as a verified road journey.

```bash
# Run accessibility for a specific state
python scripts/analyze/nearest_facility.py --state Haryana

# Run accessibility across all 36 States and UTs
python scripts/analyze/nearest_facility.py --all
```

---

### 4.5 Drive-Time Isochrone Generation
Generates drive-time vector catchment polygons, clipped to land, at 4, 8, 12 and 24 hours around the 22 commercial ports and at 4, 8 and 12 hours around the 20 MMLPs.

```bash
# Generate isochrones for 22 ports and 20 MMLPs
python scripts/analyze/generate_isochrones.py
```
Outputs are saved to `outputs/major_ports_isochrones.geojson` and `outputs/mmlp_isochrones.geojson` (or `--output-dir`); the published isochrones in `data/analysis/` come from the full Stage 4 run.

---

### 4.6 Planning Studies
Four kinds of question, asked of the published data and of what you enter. They run on your own computer: nothing you enter is sent anywhere, and nothing is written unless you ask for it.

| Question | Command | SDK | You bring |
| :--- | :--- | :--- | :--- |
| Which ports and modes should quote for this freight? | `plan freight` | `gis.compare_freight` | A district and tonnes a month; optionally your own rates |
| Which one to three warehouse sites reach the most demand in time? | `plan warehouses` | `gis.plan_warehouses` | Up to 20 sites and 200 customers with weights |
| What changes if a port, warehouse or road closes, or a terminal or expressway opens? | `plan resilience` | `gis.assess_resilience` | A saved study, your own records, or all 780 districts |
| Should this month's network change, and which warehouses should open? | `plan network` | `gis.plan_network` | A folder of CSV files: places, shipments, lanes, rates |

```bash
# Ports and modes for 500 tonnes a month from Indore; --save writes a folder with tables and a page to print
gisindia4logistics plan freight --origin Indore --state "Madhya Pradesh" --tonnes 500 --save studies/indore --yes

# The same shipment if Dahej closes
gisindia4logistics plan resilience --baseline studies/indore --close PRT-016

# Two warehouses for your customers. `plan templates` writes blank files with the right columns
gisindia4logistics plan templates blank
gisindia4logistics plan warehouses --sites sites.csv --demand customers.csv --unit tonnes_per_month --open 2 --max-hours 4

# A small made-up network, then its least-cost plan
gisindia4logistics plan network --example example
gisindia4logistics plan network example
```

```python
import gisindia4logistics as gis

study = gis.compare_freight(
    origin={"type": "district", "state": "Madhya Pradesh", "district": "Indore"},
    tonnes_per_month=500, cargo="container",
    scenarios=[                                       # up to five, each changed from the same baseline
        {"case_id": "truck_up_15", "custom_parameters": {"road_linehaul_rate": 3.795}, "rate_note": "15% stress test, 2026-12-30"},
        {"case_id": "whole_truck_leg", "feeder_policy": "listed_distance"},
    ])
for case in study["cases"]:
    best = case["totals"]["shortlist"][0]
    print(case["case_id"], best["port_name"], best["mode"], round(best["cost_inr_per_tonne"], 2))

closed = gis.assess_resilience(
    records=[{"record_id": "ajmer", "location": {"type": "district", "state": "Rajasthan", "district": "Ajmer"},
              "weight": 300, "assigned_facility_id": "PRT-013"}],
    facilities=[{"facility_id": "PRT-013"}, {"facility_id": "PRT-003"}],      # Mundra, JNPT
    allocation_basis="user_assigned",
    scenarios=[{"case_id": "mundra_closed", "event": {"type": "facility_closed", "facility_id": "PRT-013"}}])
print(closed["cases"][1]["totals"]["diverted_to"])
```

`gis.planning_options()` lists port codes, rate names with their defaults, units and limits. Over REST the same studies are under `/api/v1/planning` (section 6.3); `/docs` shows every field.

**Reading a result.** Every study has the same shape: `cases[]` starts with `baseline`, each other case lists what it changed, and `warnings[]` says what was found, what it means for the decision and what to check. `status` is `complete`, `partial` (something could not be calculated) or `unavailable`. A missing figure is empty, never zero.

- **Freight.** The baseline equals the published freight table. An `unconfirmed_dfc_station` warning identifies prices based on a station missing from the July 2025 DFCCIL list. Check its name, location and feeder distance before relying on the ranking. Freight simulations return these warnings in `dfc_station_warnings`. When DFC wins, savings rankings, comparisons, state profiles and atlas figures also flag affected districts. The atlas filter “Leave out weak evidence” hides affected cost, mode and emissions figures in the district list and map. Rail and DFC show what public documents say about the terminal (`data/rail/terminal_evidence.csv`); at present none covers cargo, access and destination, so they stay "verify service". `--documented` leaves such services out. `feeder_policy` sets the truck leg to the rail terminal: `published` (at most 100 km), `listed_distance` (the whole way) or `user_distance`. Modes less than ₹1 a tonne apart are called a near tie, with the gap; a second port within 5% of the first is pointed out, because a quote can turn the order around.
- **Warehouses.** All combinations are checked. A result is certified only when unknown travel times cannot change the winner, including ties on coverage. Only routes between public district representatives are reused across studies. A customer counts once, within `--max-hours` inclusive. To compare candidates among hundreds of hubs for the whole population, use the hub optimizer (4.3b).
- **Resilience.** Events: `facility_closed`, `road_closed`, `road_slowed`, `terminal_opened`, `expressway_opened`. Choose road sections with `plan sections --near "17.05,74.27" --radius-km 5`; section numbers are valid only for the network they were listed from. Closing a section also closes the other carriageway of the same road; a road with another number beside it stays open, and the study says so. A new expressway counts only for trips that drive on it, and can be limited to some vehicles (`allowed_vehicles`). Every record ends in one class: no change, faster, slower, newly served, loses service, no service before or after, no road link before or after, or not known. Diversions have no capacity limit.
- **Network.** The recorded assignment is replayed first and has to add up. Then the plan is solved (120 seconds a case by default, `--seconds`): "best plan, proven", or the best found so far with its gap. A plan that serves less than today is never shown as a saving. The page also shows what limits the plan, the tonnes by mode and port, and which of today's flows each change touches before anything moves. Limits: 2,000 shipments, 200 places with 25 warehouses, 5,000 lanes and 10 MiB of files. Each case allows up to 20,000 eligible shipment and path combinations. The first 20,000 excluded combinations have individual explanations. Counts by shipment and first failed rule cover all exclusions. Use one node per registered port. A transfer may include handling on one lane or at the warehouse, only once, including in a changed case.

**Keeping and sharing.** `--save FOLDER` (`gis.export_study`) writes `run.json` with every input, tables for a spreadsheet and `brief.html` to print. It holds everything you entered, so it asks first (`--yes` answers). `--share` writes only a few totals, without names, places or rates; for a freight study no port is named, costs are given in steps (up to 5%, 5 to 20%, over 20%) and the changed cases in one line, because more would lead to the district in the published tables. `plan open FOLDER` shows a saved study and says whether data or software changed since; `plan rerun FOLDER` asks the question again of today's data.

The CLI and SDK include a file manifest in each saved folder. `--overwrite` replaces an intact export only. If you edited the files, added anything or saved the folder with an older version without a manifest, choose a new folder.

What the studies assume is in [model assumptions](model_assumptions.md), section 6.

---

### 4.7 The Atlas in the Browser
```bash
gisindia4logistics serve --port 8000      # then open http://localhost:8000/atlas/
```
A map with a table beside it, for people who do not write code. All figures come from the published files; nothing is loaded from other servers.

| Page | What it is for |
| :--- | :--- |
| Districts | Any of 50 figures for a state or India; find a district, station, sub-district, port or park; details of the selected place with sources and gaps |
| Compare | Two to five districts side by side, with weights you can change |
| Industrial estates | Estates near or far from a station, cargo terminal, National Highway or a facility you choose, by distance or drive time |
| Villages | All villages of a district on the map and in a list, by their straight-line distance to one of 12 kinds of facility; those beyond a limit you set |
| Reach and routes | Districts within 4 to 24 hours of a port or 4 to 12 hours of a logistics park, plus a route between two places |
| Port choice | The gravity model, with its settings |
| Hub sites | Choose one to ten of the 20 parks by drive time or coverage. The search improves a starting set by swapping sites and can miss a better combination. |
| Plan a study | The studies of 4.6 as forms. A result has a map of each case, where every place says its figures, and can be saved, printed, opened again and shared |
| Sources | Where each layer comes from, its date and its limits |

Everything works with the keyboard, on a phone and in light or dark. The address holds the public choices (page, state, metric, districts), so it can be sent to a colleague; private inputs never appear in it. Tables can be saved as CSV and pages printed. A list of up to 20 districts, facilities or estates has a button that makes them the possible sites of a warehouse study; up to 200 districts can also become its demand, with their residents of 2011 as weights.

The folder `docs/explorer/` also works from any plain web server. Routes, villages and studies then need the API. The Docker image has the atlas too, at `/atlas/`, unless `GIS4LOGISTICS_MCP_ONLY=true`. A container refuses studies until `GIS4LOGISTICS_PLANNING_API=on`, because every request reaches it from outside ([settings](#62-docker-laptop-and-google-cloud-run)). After a change of the data, `python scripts/analyze/export_explorer_data.py` writes its files again.

---

## 5. Interactive Village Mapping & Cartography

Generate interactive Leaflet web maps or 300 DPI publication maps for any district (to look at one in the browser, use the page "Villages" of the [atlas](#47-the-atlas-in-the-browser)):

```bash
# 1. Interactive Leaflet HTML Map
python scripts/analyze/plot_villages.py --state Haryana --district Ambala --metric dist_rail_station_km --format html

# 2. Publication-Quality Static PNG Map
python scripts/analyze/plot_villages.py --state Maharashtra --district Pune --metric dist_nh_km --format png

# 3. Both Formats
python scripts/analyze/plot_villages.py --state Gujarat --district Surat --metric dist_icd_km --format both
```

The CLI, `gis.plot_villages(...)` and the MCP tool `gis_plot_villages_map` share one implementation. Maps go to `$GIS4LOGISTICS_OUTPUT_PATH/maps/<state>_<district>_village_<metric>_map.html` / `.png` (default `outputs/maps/`), and the result is `{"status", "state", "district", "metric", "villages_count", "outputs": {"html_map_path", "png_map_path"}}`. A custom `output_path` (`--output`) must end in `.html` or `.png` for the format requested; with `both`, the other file takes the same name with the other suffix.

### Visual Metrics Available:
* `dist_rail_station_km`: Distance to closest railway station.
* `dist_nh_km`: Distance to closest National Highway.
* `dist_icd_km`: Distance to closest Inland Container Depot.
* `dist_freight_terminal_km`: Distance to closest Gati Shakti Cargo Terminal (GCT).
* `dist_port_km`: Distance to closest commercial port.
* `dist_air_cargo_km` measures distance to the nearest air cargo facility.
* `dist_mmlp_km` measures distance to the nearest multi-modal logistics park.
* `dist_toll_plaza_km`: Projected straight-line distance to the closest clustered OSM toll location; FASTag status and official tariffs are not verified.

---

## 6. Deploying the FastAPI REST Service & Docker

### 6.1 Direct Local Launch
```bash
gisindia4logistics serve            # host/port from GIS4LOGISTICS_HOST / GIS4LOGISTICS_PORT (default 0.0.0.0:8000)
gisindia4logistics serve --port 8080 --reload
# or, without the data check: uvicorn server.app:app --host 0.0.0.0 --port 8000 --reload
```
The Docker image runs `uvicorn server.app:app` on `$PORT` (default 8080; Cloud Run sets it).
* **Interactive OpenAPI/Swagger Docs**: [`http://localhost:8000/docs`](http://localhost:8000/docs)
* **ReDoc Documentation**: [`http://localhost:8000/redoc`](http://localhost:8000/redoc)

### 6.2 Docker (laptop and Google Cloud Run)
One image serves the REST API and MCP over HTTP on a laptop or on Cloud Run. The image includes the highway, state, district and subdistrict layers as Parquet and omits their larger duplicate files. The build converts village access tables to Parquet and prepares the highway graph cache. At runtime the server writes only to `/tmp`.
```bash
cp .env.example .env            # put your own token(s) in .env; never commit it
docker compose up --build       # http://localhost:8080 (REST) and http://localhost:8080/mcp
docker compose logs -f
docker compose down
```
Without cloning the repository, run a published release image (linux/amd64, about 480 MB to download). As of 2026-12-22 no image is on GHCR yet, because the publishing workflow has not been able to run; build from the `Dockerfile` until it has:
```bash
docker run -p 8080:8080 --read-only --tmpfs /tmp \
  -e GIS4LOGISTICS_MCP_API_KEYS=me:<a-long-random-token> -e GIS4LOGISTICS_MCP_REQUIRE_AUTH=true \
  ghcr.io/subhams07/gisindia4logistics:latest      # or a release's version number
```
The workflow `.github/workflows/release-container.yml` builds the image for each `v*` tag, runs `scripts/audit/smoke_mcp_http.py` against it and pushes it to GHCR (the version, its `major.minor`, and `latest` for the newest release only). A tag made before the workflow existed is built by running the workflow by hand with the tag.

`docker-compose.yml` applies Cloud Run-like limits: a read-only root filesystem, `/tmp` in memory, 2 GiB and 2 vCPUs. Behind a TLS-inspecting proxy, pass its CA bundle as a build secret: `docker build --secret id=extra_ca,src=/path/to/ca.pem .`

Settings (environment variables, see `.env.example`):

| Variable | Effect |
| :--- | :--- |
| `GIS4LOGISTICS_MCP_API_KEYS` | `label:token` pairs, comma-separated (16+ characters each); one per colleague, so one can be revoked alone |
| `GIS4LOGISTICS_MCP_REQUIRE_AUTH` | `true`: refuse to start without a key (set on any shared deployment) |
| `GIS4LOGISTICS_MCP_ONLY` | `true`: only `/mcp` and `/health/*` answer; the REST API and `/docs` return 404 |
| `GIS4LOGISTICS_MCP_ALLOWED_ORIGINS` | browser origins allowed to call `/mcp` (MCP clients send no `Origin`) |
| `GIS4LOGISTICS_MCP_RATE_LIMIT_PER_MINUTE` | requests per minute per token, per instance (default 120; 0 = off) |
| `GIS4LOGISTICS_PLANNING_API` | Who may send planning studies (`/api/v1/planning`): `local` (default) only this computer, `on` anyone who can reach the server, `off` nobody. Behind a reverse proxy on this computer set `off`: a proxy is recognised only by the header it adds. In a container every request comes from outside it, so set `on` there, and only if nobody else can reach the port |
| `GIS4LOGISTICS_WARM_START` | `true` (the image default): load data and the highway graph before taking traffic |
| `GIS4LOGISTICS_DATA_PATH` / `_CACHE_PATH` / `_OUTPUT_PATH` | where data is read, the graph cache is kept and maps are written |

Without Docker, the same settings load from the file with `gisindia4logistics serve --env-file .env --host 127.0.0.1 --port 8080` (variables already set in the environment take precedence).

Check a running server end to end (the same check works against a hosted URL; it never uses a proxy for `localhost`):
```bash
GIS4LOGISTICS_MCP_TOKEN=<token> python scripts/audit/smoke_mcp_http.py http://localhost:8080
```

### 6.3 REST API Endpoints Quick Reference

| Endpoint | Method | Params | Description |
| :--- | :--- | :--- | :--- |
| `/api/v1/admin/states` | `GET` | — | List 36 States/UTs with LGD codes and district counts |
| `/api/v1/admin/districts` | `GET` | `state`, `search` | List 780 current LGD districts with population estimates |
| `/api/v1/admin/districts/{name_or_code}` | `GET` | — | Comprehensive District Logistics Scorecard |
| `/api/v1/admin/villages/map.html` | `GET` | `state`, `district`, `metric` | Interactive Leaflet HTML Map |
| `/api/v1/admin/villages/geojson` | `GET` | `state`, `district` | Vector GeoJSON of district villages |
| `/api/v1/hubs` | `GET` | `hub_type`, `state` | Query multi-modal hubs |
| `/api/v1/hubs/nearest` | `GET` | `latitude`, `longitude`, `top_k` | Closest infrastructure across all categories |
| `/api/v1/hubs/rail/stations` | `GET` | `search`, `zone`, `category` | Query 9,924 railway stations |
| `/api/v1/hubs/rail/dfc` | `GET` | — | 3 corridors and 54 station and yard records, with coordinates for 52 |
| `/api/v1/hubs/roads/toll-plazas` | `GET` | `state`, `nh_number` | Query 1,585 toll plazas |
| `/api/v1/route/highway` | `POST` | `origin`, `destination` (location references), `vehicle_type`, `geometry_detail` | Highway route, toll estimate, quality and provenance |
| `/api/v1/simulate/freight-cost` | `POST` | `origin_district`, `custom_parameters` | Intermodal freight cost optimization |
| `/api/v1/simulate/freight-cost/od` | `POST` | `origin`, `destination` (location references), `custom_parameters` | Freight cost between any two places |
| `/api/v1/simulate/port-gravity` | `POST` | `scope`, `alpha`, `beta`, `custom_port_capacities` | National port hinterland gravity capture |
| `/api/v1/simulate/hub-locations` | `POST` | `num_hubs`, `candidate_pools`, `objective`, `weight_by` | 1-10 well-placed hubs (4.3b) |
| `/api/v1/insights/maps/route`, `/api/v1/insights/maps/catchment` | `POST` | See `/docs` | PNG maps (4.3c) |
| `/api/v1/planning/freight`, `/warehouses`, `/resilience`, `/network` | `POST` | See `/docs` | Planning studies (4.6), by default only from this computer. With `Accept: application/x-ndjson` the answer is one JSON object a line: progress, then the result |
| `/api/v1/planning/options`, `/templates` | `GET` | None | Ports, rates, units and limits; blank CSV files |
| `/api/v1/planning/places/preview`, `/network/preview`, `/roads/sections` | `POST` | File texts; a place or a route | Check files before a study; road sections to close |
| `/api/v1/planning/export`, `/open`, `/rerun` | `POST` | A study | Files of a study (`format`: `zip`, `page` to print, or `map` with the places of each case, for `kind` `private` only); what changed since; ask again |
| `/atlas/` | `GET` | None | The atlas (4.7) |

**Errors.** Every REST error has the same body: `{"detail": {"status": 404, "code": "not_found", "message": "..."}}`, with `candidates` added for an ambiguous location (409). Codes: `invalid_request` and the domain codes (`invalid_location`, `location_not_found`, `ambiguous_location`, `route_not_available`, `data_integrity`, `unsupported_scenario`), and for service errors `bad_request`, `forbidden`, `not_found`, `method_not_allowed`, `payload_too_large`, `unsupported_media_type`, `data_unavailable`, `http_error` and `internal_error`. The planning API returns `forbidden` when the caller is outside the permitted network. Validation errors never echo the input.

**Labels.** States use the LGD spellings ("Andaman and Nicobar Islands", "Jammu and Kashmir", "Dadra and Nagar Haveli and Daman and Diu"); spelling variants such as "Orissa" or "Andaman & Nicobar" are accepted. Major ports use the names in `data/logistics_hubs/ports.csv` (e.g. "Jawaharlal Nehru Port (JNPT/Navi Mumbai)"); the earlier gravity labels "Jawaharlal Nehru Port (JNPT)" and "Syama Prasad Mookerjee Port (Kolkata/Haldia)" are still accepted in requests. `/api/v1/simulate/port-gravity`, `gis.simulate_port_catchment(...)` and the MCP tool all take `custom_port_capacities` (MT by port name).

**Fields.** `/admin/states` and `/admin/districts` return `state_code` (LGD). Districts also return `area_sqkm` (equal-area ESRI:102028) and `subdistrict_count`. `/admin/villages` returns the latitude/longitude of the point distances are measured from, and `/hubs/rail/stations` returns the NSG `category` whenever the community roster has the station.

SDK `get_district(name_or_code)` returns a dictionary, not an object with attribute access. SDK `find_nearest(latitude, longitude, top_k=3)` returns category-keyed results and has no `facility_types` argument.


---

## 7. AI Agent & MCP Plugin Integration

GISIndia4Logistics includes a native **Model Context Protocol (MCP)** server enabling AI assistants in Antigravity, Codex, Cursor, and Claude Desktop to execute spatial tools directly. It runs two ways with the same tools.

### Local (stdio): the client starts the server
```json
{
  "mcpServers": {
    "gisindia4logistics": {
      "command": "python",
      "args": ["/path/to/gisindia4logistics/plugins/gisindia4logistics/launch_mcp.py"]
    }
  }
}
```
The launcher finds the repository's `.venv` and sets `GIS4LOGISTICS_DATA_PATH`. Inside an activated editable install, `gisindia4logistics mcp` does the same.

### Shared (HTTP): one server, many colleagues
Run the server (section 6) with a token per colleague, then point each client at `http(s)://<host>/mcp` with that colleague's token, for example in Claude Code:
```bash
claude mcp add --transport http gisindia4logistics https://<host>/mcp --header "Authorization: Bearer <token>"
```
Over HTTP, `gis_plot_villages_map` returns the map as an inline PNG image only (the default format there; HTML is refused) and keeps no files on the server.

Over HTTP, `gis_plot_district_map` also returns only an inline PNG.

Inline maps are reduced to at most 1,600 px and 256 colours, on both transports, to stay under Claude Desktop's reported limit of about 1 MB per answer. For a full-size map, run the server locally: the PNG file it saves keeps its full resolution.

### The 25 agent tools
Every tool has a display title and annotations (all read-only except the four map tools, which write a file over stdio). Planning studies (4.6) are not among them: they hold private figures, which should not pass through a chat.

**Find places**
1. `gis_search_places`: states, districts, sub-districts, villages (with a state), facilities, railway stations or toll plazas by name, part of a name, a district's Census 2011 name (Gurgaon finds GURUGRAM), an alias (Nhava Sheva, Kandla) or a code (LGD district, sub-district or village code, station, hub or toll code, UN/LOCODE). Use it first when a name may be misspelt: results carry the exact names and codes the other tools accept.
2. `gis_locate_point`: the state, district (LGD code), sub-district and nearest village for a coordinate.
3. `gis_list_facilities`: one of 15 facility types (port, icd, icp, air_cargo, mmlp, iw_terminal, fci_depot, industrial_node, industrial_estate, pm_mitra_park, cold_chain, enam_mandi, freight_terminal, rail_station, toll_plaza), filtered by state, text (name, code, town) or category (for toll plazas, the NH number), with paging.
4. `gis_find_nearest_facilities`: closest infrastructure of every type to a coordinate; `facility_types` (e.g. `["ports", "icds"]`) keeps only some groups.

**Districts and states**
5. `gis_get_district_scorecard`: full demographic, nearest NH, rail, ICD and port connectivity.
6. `gis_get_state_profile`: a state's population, districts, facility counts, village access (mean distances weighted by residents, shares of villages within 10 and 25 km) and best/worst districts.
7. `gis_rank_districts`: districts ranked by one of 47 registered metrics (resource `gis4l://metrics`), nationally or within a state, with national and state percentiles.
8. `gis_compare_districts`: the Phase 1 comparison contract: 2-50 districts, chosen metrics and weights, a missing-value policy; scores are national percentiles (100 = best), with strengths and gaps per district.
9. `gis_plot_district_map`: a PNG choropleth of one metric by district for a state or India (quantile classes, hatched districts without data, Survey of India boundaries with the indicative-boundary note).
10. `gis_get_subdistrict_profile`: sub-district access metrics with the LGD sub-district directory (keeps alphanumeric ABDB codes such as `05330N001`).
11. `gis_get_subdistrict_census`: Census 2011 sub-district PCA and Table A-01 indicators.

**Ports, freight and villages**
12. `gis_get_port_options`: the 22 commercial ports by drive time and road distance from a district (with straight-line distance), its gravity-model hinterland and the modelled road/rail/DFC cost to its target port.
13. `gis_get_facility_catchment`: districts and population within a drive time of a commercial port (Stage 4 matrix) or an MMLP (4, 8 or 12 h isochrone).
14. `gis_simulate_port_catchment`: port market contestability under the Huff gravity model, for 22 commercial ports or the 12 major ones.
15. `gis_calculate_intermodal_freight_cost`: Road vs Rail vs DFC cost, modal shift savings and CO2.
16. `gis_optimize_hub_locations`: 1-10 well-placed hubs from MMLPs, ICDs, ports or industrial estates, weighted by residents or evenly. A good set, not a proven best one.
17. `gis_plot_catchment_map`: a PNG of a port's or MMLP's drive-time area, or of the port hinterlands.
18. `gis_find_underserved_villages`: a district's villages farthest from a facility type, with the count and share beyond a distance.
19. `gis_plot_villages_map`: interactive Leaflet HTML or PNG village map for a district (with the boundary disclaimer).
20. `gis_get_freight_statistics`: annual rail loading, major-port throughput and road-length series.

**Routes**
21. `gis_plan_highway_route`: highway route between coordinates, districts or hubs, with a distance-based toll estimate (one plaza per 65 km, not a tariff), quality warnings, provenance and optional geometry.
22. `gis_route_toll_plazas`: the route plus the OpenStreetMap toll plazas within `buffer_m` (25-500 m, default 200) of it, in order, each at the modelled vehicle-class rate (the Phase 1 `TollSummary` contract; not NHAI tariffs). OSM often maps one plaza as several points; points within 1.5 km along the route count once (`also_matched`).
23. `gis_plot_route_map`: a PNG of a highway route, with toll plazas and DFC lines if asked.
24. `gis_distance_matrix`: drive time, road distance and straight-line distance for up to 10 x 10 origin-destination pairs (at most 50), with the nearest origin per destination; a pair that cannot be routed carries its own error.

**Sources**
25. `gis_get_dataset_info`: catalogue entries (source, licence, vintage, resolution, quality status).

Locations in route tools are objects: `{"type": "district", "district": "Pune", "state": "Maharashtra"}` (or `"district_code": 490`), `{"type": "hub", "hub_type": "port", "name": "JNPT"}` (or `"code": "INNSA"`), `{"type": "coordinate", "latitude": 18.52, "longitude": 73.86}`, or `{"type": "place", "query": "Chakan MIDC"}`.

A `place` must be the exact name, alias, former name or code of a district, sub-district, hub, estate or station. A district comes first: `Nagpur` is the district, whatever smaller places have its name. If other places share a name (Bandra is a sub-district of Bihar and a station of Mumbai), or if the query only resembles something, the call fails with `ambiguous_location` and lists the candidates with their coordinates; add `state` or pick one. It never routes from the closest match.

A `district` without a state is refused in the same way where two districts share the name today or had it before: Aurangabad is in Bihar and was in Maharashtra, and it is the same with Bijapur, Raigarh, and North, South, East and West (Delhi has these districts, Sikkim had them). Capitals, punctuation and the word "district" make no difference: `Pune District`, `Bengaluru Urban`. A `hub` accepts whole words in any order, as in `Nagpur MMLP` or `Tughlakabad ICD`. For a railway station or freight terminal, give all the words of its name or its code. Use `gis_search_places` for a partial name.

**Caveats in results.** A modelled road distance more than 3x the straight line and over 100 km longer carries a `caveat` (`long_detour: ...`), in rankings, comparisons, port options and the distance matrix. It marks hills, water, the Siliguri corridor, or a limit of the strategic graph (Kottayam to Cochin needs state roads); treat the figure as indicative. Every such route in the published tables is listed with a reason in `docs/review/nh_long_detours.csv`; 2.3.0 closed most of the graph's gaps (North Goa to Mormugao went from 546 km modelled to 51 km).

**Errors.** Every failure keeps the fixed contract in the first content block (`{"status", "code", "message"}`); when the server knows what to fix, a second block starts with `Hint:` (for example `districts: List should have at least 2 items` or `Unknown state or UT. Use gis_search_places to find the exact name or LGD code.`). Hints name fields and rules, never echo submitted values.

### Instructions, resources and prompts
- **Instructions**: `initialize` returns a short guide that clients add to the assistant's context (resolve names first, what the numbers are, attribution).
- **Resources**: `gis4l://metrics` (the metric registry), `gis4l://limitations`, `gis4l://catalog`, `gis4l://licence`, `gis4l://version`, and the template `gis4l://states/{state}` (a state profile). In Claude Code, attach one with `@gisindia4logistics:gis4l://metrics`.
- **Prompts**: `district_logistics_brief`, `port_selection`, `compare_districts`, `underserved_villages`, `route_check`. Claude Code lists them as `/mcp__gisindia4logistics__<name>`.

#### Example Agent Prompt:
> *"Compare the freight cost of shipping 25 tonnes of automotive parts from Pune to JNPT using Road trucking vs DFC Rail assuming a trucking rate of ₹3.80/tonne-km."*

---

## 8. Importing into Desktop GIS (QGIS & ArcGIS)

### 8.1 QGIS (3.28+)
1. **Adding GeoParquet / GPKG Layers**:
   - Drag and drop `data/administrative/india_districts_lgd.parquet` or `india_subdistricts_lgd.parquet` directly onto the QGIS canvas.
2. **Adding Highway Network**:
   - Open `data/roads/india_nh_network.parquet` or `data/roads/india_nh_network.geojson`.
3. **Styling by Attribute**:
   - Right-click Layer $\to$ *Properties* $\to$ *Symbology* $\to$ *Graduated* $\to$ Select `dist_rail_station_km` $\to$ Color ramp `RdYlGn_r`.

### 8.2 ArcGIS Pro
1. Use the **JSON To Features** tool for GeoJSON files or the **Parquet / Arrow** spatial connector in ArcGIS Pro 3.1+.
2. For SQLite/GPKG: Drag `data/administrative/india_subdistricts_lgd.gpkg` directly into the Contents pane.

---

## 9. Legal Compliance & Attribution

### Governing Framework
The **Department of Science and Technology (DST) Guidelines for Acquiring and Producing Geospatial Data and Geospatial Data Services including Maps (15 February 2021)** are a policy reference, not a certification of compliance or redistribution permission:
* **Intended Scope**: Civilian strategic logistics analytics under development; assess the specific dataset and intended use independently.
* **Source Terms**: MIT applies to code only. OSM-derived roads and toll booths are ODbL; other sources retain their own terms. Public access or simplified precision is not permission. See [DATA_LICENSE.md](../DATA_LICENSE.md) and [sources](sources.md).
* **Survey of India Posture & Unresolved Rights**: Survey of India administrative and village boundary products are treated as public government data available for redistribution under attribution, DST 2021 Geospatial Guidelines compliance, indicative-boundary disclaimers, and remove-on-request ([DATA_LICENSE.md](../DATA_LICENSE.md)). DataMeet railway station licensing remains flagged separately until replaced by an openly licensed station layer. No written permission is asserted.
* **Boundary Disclaimer**: Administrative boundaries are indicative analytical derivatives (DataMeet / Survey of India ABDB lineage) published for logistics and economic modeling, not official Survey of India boundary certifications.

### Required Citations
When using GISIndia4Logistics in research, reports, or commercial products, please cite:
```bibtex
@misc{gisindia4logistics_2026,
  author = {Sahu, Subham},
  title = {GISIndia4Logistics: Curated Geospatial Data and Analytics for Indian Logistics},
  year = {2026},
  publisher = {GitHub},
  url = {https://github.com/subhams07/gisindia4logistics}
}
```
