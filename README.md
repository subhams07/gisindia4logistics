<p align="center"><img src="docs/img/logo/logo.png" alt="GISIndia4Logistics logo" width="120"></p>

# 🇮🇳 GISIndia4Logistics

[![Version](https://img.shields.io/github/v/tag/subhams07/gisindia4logistics?sort=semver&label=version&color=blue)](CHANGELOG.md)
[![Hobby project](https://img.shields.io/badge/project-hobby%20%C2%B7%20as--is-lightgrey.svg)](#about-this-project)
[![Python](https://img.shields.io/badge/python-3.11%20tested-blue.svg?logo=python)](pyproject.toml)
[![Code License: MIT](https://img.shields.io/badge/Code%20License-MIT-green.svg)](LICENSE)
[![Data Licensing](https://img.shields.io/badge/Data%20Licensing-Mixed%20%2F%20Review%20Required-yellow.svg)](DATA_LICENSE.md)

> **India's open geospatial, multimodal routing, and freight analytics platform.**
> 780 LGD-coded districts, 658,248 Survey of India village polygons across all 36 States/UTs, 141,382 National Highway segments, 8,697 rail stations, and ~300 ports and logistics hubs — paired with geodesic routing, intermodal freight-cost, port-catchment, and isochrone models via **Python, CLI, REST API, or MCP for AI agents**.

> [!NOTE]
> **This is a personal hobby project**, built and maintained in spare time and shared as-is. There is no support commitment, and pull requests and outside contributions are not being accepted. You're welcome to use and fork it under the licences below.

<p align="center">
  <img src="docs/img/social_preview.png" alt="GISIndia4Logistics — Open Geospatial & Logistics Platform for India (780 LGD Districts, 658,248 Survey of India Villages, 141,382 National Highway Segments, Python/CLI/API/MCP)" width="820">
</p>

---

## 🌟 Why GISIndia4Logistics?

Logistics analysis in India usually starts with weeks of data plumbing: fragmented shapefiles, district names that never match, Census boundaries from 2011, and hub lists scattered across ministry PDFs. This project does that plumbing once, in the open, and publishes the evidence alongside the data.

- **One join key for everything.** States, districts, sub-districts and villages carry [Local Government Directory (LGD)](https://lgdirectory.gov.in) codes, so every layer joins cleanly. Coordinates are in EPSG:4326; distances and lengths are geodesic on the WGS84 ellipsoid (EPSG:7755 is used only for indexing and snapping).
- **National coverage.** 780 current districts and 658,248 Survey of India village polygons in all 36 States/UTs, each with a precomputed accessibility profile. The 9 border/NE States/UTs that SoI's village portal does not publish come from SoI's own files on the National Water Data Portal.
- **Models, not just maps.** Highway routing and drive times, road vs rail vs DFC freight cost, port hinterland gravity, and drive-time isochrones.
- **Reproducible and audited.** Analysis outputs are produced by committed scripts, and the core routing, cost, gravity and isochrone outputs carry a manifest of input and code hashes. The current tree passes a 5,551-check national audit with 0 failures.
- **Honest about its limits.** Known limitations and licensing conditions are published, not buried; see [Known Limitations](#known-limitations).

---

## 📊 India at a Glance

Headline figures computed from the committed national outputs:

| Indicator | Value |
|---|---|
| Median distance from a village to the nearest National Highway | **6.5 km** (66.7% within 10 km) |
| Median distance from a village to the nearest railway station | **13.4 km** (39.5% within 10 km) |
| Median district drive time to the nearest Gati Shakti cargo terminal | **2.4 h** |
| Median district drive time to the nearest ICD / CFS | **2.9 h** |
| Median district drive time to the nearest major port | **10.5 h** |
| Districts captive to a single major port (gravity model) | **20 of 780** (691 are contested between ports) |

Village figures are geodesic straight-line distances over all 658,248 villages. Drive times run over the National Highway network for the 776 mainland districts, with geodesic edge lengths. The gravity model uses uncalibrated parameters (α = 0.85, β = 1.65).

---

## 💡 What Questions Can It Answer?

| Domain | Example question | Capability |
|---|---|---|
| 🛣️ **Highway transit** | *"What is the highway distance and free-flow drive time from Pune to JNPT for a 20-tonne truck?"* | **Strategic highway router.** Speed-weighted, component-aware shortest paths on 141,382 NH segments plus routing links, with route-quality warnings. Tolls are modelled estimates, not FASTag/NHAI tariffs. |
| 🚂 **Modal choice** | *"For 24 tonnes from Ludhiana, is rail or DFC cheaper than road, and by how much?"* | **Intermodal cost engine.** Linehaul, first/last-mile, terminal handling and inventory cost for road, conventional rail and (for origins near the corridors) DFC, with your own rate overrides. |
| 🚢 **Port hinterlands** | *"Which districts are captive to Paradip, and which are contested between ports?"* | **Huff gravity model.** Market-share probabilities and contestability for the 776 mainland districts (4 island districts flagged) across the 12 major ports, with α/β you can tune. |
| 🏭 **Site screening** | *"How far does an 8-hour drive reach from JNPT or the Nagpur MMLP?"* | **Isochrones.** Drive-time catchments at 4, 8, 12 and 24 h around 12 major ports and at 4, 8 and 12 h around 20 MMLPs. |
| 🌾 **Rural reach** | *"What share of villages in a district are within 10 km of a railway station?"* | **Village access engine.** Nearest NH, expressway, station, terminal, port, ICD, ICP, air cargo, MMLP, waterway terminal, FCI depot and toll plaza for every settlement. |
| 📋 **District scorecards** | *"How does Pune compare on highway, rail and port access?"* | **District profiles.** Access, drive times, nearest hubs and population for all 780 LGD districts. |

---

## 👥 Who Might Find It Useful

- 🚚 **Logistics and supply-chain people** sketching corridor or modal scenarios.
- 🏢 **Site and warehouse analysts** comparing highway, rail and port access across locations.
- 🏛️ **Policy and infrastructure watchers** looking for connectivity gaps between districts.
- 🔬 **Researchers, students and data scientists** who want clean, LGD-joined Indian layers.
- 🤖 **AI builders** giving Claude, Cursor or another MCP client India-specific spatial tools.

Outputs are strategic estimates — verify routes, tariffs and transit times independently before any operational or commercial decision.

---

## 🧭 How It Fits Together

```mermaid
flowchart LR
    A["Curated data<br/>boundaries · villages · NH · rail · hubs · Census"] --> B["Reviewed producers<br/>routing · cost · gravity · isochrones"]
    B --> C["Analysis outputs<br/>+ manifest & limitations"]
    C --> D["Python SDK"]
    C --> E["CLI"]
    C --> F["REST API"]
    C --> G["MCP tools for AI agents"]
    H["National audit<br/>5,551 checks"] -.verifies.-> A
    H -.verifies.-> C
```

---

## 📦 Data Catalog

Spatial layers use **EPSG:4326**. Distances and lengths are measured geodesically (WGS84) and areas in an equal-area projection (ESRI:102028); EPSG:7755 is used only for spatial indexing, snapping and display geometry. Administrative joins use **LGD codes**. The machine-readable inventory, with source, licence, vintage and quality status for every dataset, is [`catalog.yaml`](catalog.yaml).

The licence column is an inventory, not a grant. [DATA_LICENSE.md](DATA_LICENSE.md) records mixed terms and unresolved redistribution conditions; MIT covers the code only.

| Layer | Contents | Count | Source | Licence / conditions |
|---|---|---|---|---|
| 🏛️ **States** | State/UT boundaries (name only; no state code) | **36** | Survey of India ABDB | Survey of India public data (attributed; indicative) |
| 🏛️ **Districts** | 2024–25 administrative polygons | **780** | Survey of India ABDB | Survey of India public data (attributed; indicative) |
| 🏛️ **Sub-districts** | Taluka/tehsil polygons | **6,636** | Survey of India ABDB | Survey of India public data (attributed; indicative) |
| 🏡 **Villages** | LGD-coded village polygons | **658,248** in all 36 States/UTs (72,097 of them in the 9 border/NE States/UTs, via the National Water Data Portal) | Survey of India | Survey of India public data (attributed; indicative; NWDP files: government open data) |
| 🛣️ **National Highways** | NH and National Expressway network from the 2026-12 OSM extract, real junctions kept, plus `gap_fill` routing rows (links and corridor shortcuts on real roads) | **141,382 segments** + 62,579 routing rows | OpenStreetMap | ODbL |
| 🏷️ **Toll plazas** | Clustered OSM toll points (`toll_id`, `osm_node_id`, per-row OSM URL); not an NHAI register | **1,585** | OpenStreetMap | ODbL |
| 🚂 **Railway stations** | 2016 base with zone/division enrichment & OSM coordinate cleanup (8,695 in India + 2 international) | **8,697** (5,938 category records) | DataMeet + community classification | Unclear; redistribution unresolved |
| ⚡ **Dedicated Freight Corridors** | Surveyed OSM alignments for WDFC, EDFC and the Dadri–Khurja link (GeoJSON + GeoParquet) | **3 corridors, 54 stations** | OpenStreetMap / DFCCIL | ODbL / GODL-India |
| 🏗️ **Gati Shakti cargo terminals** | 2023 identified GCT roster, not all commissioned (all 84 geocoded, 0 pending) | **84** | Ministry of Railways / PIB | GODL-India |
| 🚢 **Ports** | Major and non-major cargo ports (22/22 UN/LOCODEs, official URLs, 17/22 `site`) | **22** | IPA / port authorities & operators | Mixed; per-row terms |
| 📦 **ICDs / CFSs** | Dry ports and freight stations | **44** | CBIC / CONCOR / public sources | Mixed; per-row terms |
| 🏬 **MMLPs** | Awarded and planned multimodal logistics parks | **20** | NHLML / PIB | Mixed; per-row terms |
| ✈️ **Air cargo** | Cargo-handling airports (25/25 `site`, official URLs) | **25** | AAI / airport operators | Mixed; per-row terms |
| 🛂 **Land border ICPs** | Integrated check posts | **19** | LPAI | Mixed; per-row terms |
| ⛴️ **Inland waterway terminals** | NW-1/2/3/4/5/16 terminals | **40** | IWAI | Mixed; per-row terms |
| 🌾 **Agri and storage** | FCI depots, e-NAM mandis, cold-chain hubs | **77 + 16 + 15** | FCI / e-NAM / NCCD | Mixed; per-row terms |
| 🏭 **Industrial clusters** | NICDC nodes and PM MITRA parks | **20 + 7** | DPIIT / Ministry of Textiles | GODL-India |
| 👥 **Population** | Census 2011, allocated to 780 current districts | **1.21 billion conserved** | ORGI | GODL-India |
| 📈 **Freight series** | Reconciled rail freight (FY20–FY25), major port throughput (FY20–FY24), road network | **142 annual records** | Economic Survey / MoPSW / MoRTH | GODL-India |

**Analysis outputs** (in `data/analysis/`):
- Geodesic Stage 4 outputs with a provenance manifest (`producer_manifest.json`):
  - the district travel-time summary and the district × port drive-time matrix;
  - freight modal split and port hinterland catchment;
  - port and MMLP isochrones.
- Village access for all 658,248 villages across all 36 States/UTs (geodesic straight-line, assigned to current LGD districts), with sub-district, district and national summaries.

---

## 🗺️ Maps

<table>
  <tr>
    <td align="center" width="50%">
      <picture>
        <source media="(prefers-color-scheme: dark)" srcset="docs/img/readme_rail_access_dark.png">
        <img src="docs/img/readme_rail_access_light.png" alt="Map of India's districts shaded by the median distance from villages to the nearest railway station" width="100%">
      </picture>
    </td>
    <td align="center" width="50%">
      <picture>
        <source media="(prefers-color-scheme: dark)" srcset="docs/img/readme_icd_drive_dark.png">
        <img src="docs/img/readme_icd_drive_light.png" alt="Map of India's districts shaded by highway drive time to the nearest inland container depot" width="100%">
      </picture>
    </td>
  </tr>
</table>

The two national maps and the banner come from `scripts/analyze/make_readme_figures.py`, styled in a South Odisha (**Koraput × Ganjam**) cartographic palette — *Kotpad Aal* madder for rail access and *Gopalpur Sea* teal for ICD drive time. You can draw village-level maps for any district too:

```bash
python scripts/analyze/plot_villages.py --state Haryana --district Ambala --metric dist_rail_station_km --format both
```

With the API running, maps are also available at `http://localhost:8000/api/v1/admin/villages/map.html?state=Haryana&district=Ambala`.


---

## 🛡️ Quality You Can Check

**Current verification.** The national audit (`scripts/audit/audit_all.py --national`) runs **5,551 checks** (with freight reconciliation promoted from `WARN` to `FAIL`, leaving **13 WARN** and **0 FAIL** on Linux), and the test suite passes **more than 3,800 tests with 0 failures**. Committed report snapshot: [`docs/audit_report.md`](docs/audit_report.md).

**What the audit checks:**
- ✅ **Boundaries.** 36 states and 780 districts, official political-map reference points, valid geometries on re-read, GeoParquet twin parity across all 36 village files, and LGD joins across layers.
- ✅ **Population.** 1,210,854,974 people across the 780 current districts: the Census 2011 total to rounding.
- ✅ **Provenance.** The seven core analysis outputs are hash-matched to the inputs and code recorded in `producer_manifest.json`.
- ✅ **Independent recomputation.** Graph, route, isochrone and coverage oracles, and freight and hinterland results, are recomputed and compared.

**The 13 warnings:**
- 12 are disclosed source issues (blank village names in SoI files, revenue-vs-census village counts for Delhi and Chandigarh).
- 1 is the national-profile note that full code-closure verification runs in `--full` mode.

Passing checks are not proof of operational routing accuracy, data freshness or legal clearance.

**Geospatial guidelines.** The project follows the DST Geospatial Guidelines (2021) as a policy reference for civilian logistics analytics. All boundaries are indicative, not authoritative Survey of India certifications. See [`docs/legal_compliance.md`](docs/legal_compliance.md).

---

## 🚀 Quickstart

### 1. Install (from source)

```bash
git clone https://github.com/subhams07/gisindia4logistics.git
cd gisindia4logistics
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e .
```

The data ships with the repository, so no downloads or API keys are needed; a full checkout is about 1.3 GB (use `git clone --depth 1` for a faster checkout, or browse lightweight tables like [`data/analysis/india_district_access_summary.csv`](data/analysis/india_district_access_summary.csv) and [`data/logistics_hubs/ports.csv`](data/logistics_hubs/ports.csv) directly on GitHub). The project is installed from source only (it is not published on PyPI) and supports Python 3.10+.

**Data location.** The ~1 GB `data/` directory ships with the Git repository, not with the Python package. If you install non-editably (a wheel, `pip install .`, or `pip install git+https://github.com/subhams07/gisindia4logistics`), also clone the repository and set the variable below before starting Python, the CLI or a server; an editable install from the clone finds `data/` automatically. Without data the SDK raises `DataNotFoundError`, the CLI exits 1 with a clear message, and MCP tools return `data_not_found`.

```bash
export GIS4LOGISTICS_DATA_PATH=/path/to/gisindia4logistics/data
```

### 2. Python SDK

```python
import gisindia4logistics as gis

# District scorecard
pune = gis.get_district("Pune")
print(pune["nearest_highway_km"], pune["nearest_port"]["name"])

# Strategic highway route with a modelled toll estimate (not an official tariff)
route = gis.route_highway(origin=(18.5204, 73.8567), destination=(18.9500, 72.9500), vehicle_type="MAV_20T")
print(route["distance_km"], route["drive_time_formatted"], route["estimated_toll_cost_inr"])

# Rich route: strict location references, quality warnings, provenance, optional geometry
plan = gis.plan_highway_route(
    origin={"type": "district", "district_code": 490},  # Pune (LGD code)
    destination={"type": "hub", "hub_type": "port", "name": "JNPT"},
    vehicle_type="LCV", geometry_detail="simplified",
)
print(plan["route_quality"]["warnings"])

# Road vs rail vs DFC (DFC applies to origins near the corridors, e.g. Ludhiana)
freight = gis.calculate_freight_cost(origin_district="Ludhiana", payload_tons=24.0, road_linehaul_rate=3.80)
print(freight["optimal_mode"], f"{freight['modal_shift_savings_pct']:.1f}% saving")

# Nearest facilities by category (straight-line, geodesic)
nearest = gis.find_nearest(latitude=28.6139, longitude=77.2090, top_k=3)
print(nearest["icds"][0]["name"])

# Port catchment simulation with tunable gravity parameters
ports = gis.simulate_port_catchment(alpha=0.85, beta=1.65)
print(ports[0]["port_name"], ports[0]["captured_districts_count"])
```

### 3. Command line

```bash
gisindia4logistics route --origin 18.5204,73.8567 --dest 18.9500,72.9500 --vehicle MAV_20T
gisindia4logistics route-plan --origin '{"type":"district","district_code":490}' --dest '{"type":"hub","hub_type":"port","name":"JNPT"}' --vehicle LCV --geometry simplified
gisindia4logistics cost --origin Ludhiana --payload 24.0 --road-rate 3.80
gisindia4logistics district Pune
gisindia4logistics serve --port 8000     # REST API
gisindia4logistics mcp                   # MCP server (stdio)
```

### 4. REST API

```bash
gisindia4logistics serve --port 8000
# or: uvicorn server.app:app --host 0.0.0.0 --port 8000
# or, as a container (data baked in, Cloud Run-like limits): cp .env.example .env && docker compose up --build
# or, without cloning (no release image is on GHCR yet; build from the Dockerfile until one is): docker run -p 8080:8080 -e GIS4LOGISTICS_MCP_API_KEYS=me:<token> ghcr.io/subhams07/gisindia4logistics:2.6.1
```

Interactive docs are served at `http://localhost:8000/docs` (OpenAPI 3.1). Endpoints cover district scorecards, highway routes (`/api/v1/route/highway` and the richer `/api/v1/route/highway/plan`), precomputed port and MMLP isochrones, freight-cost and port-gravity simulation, and village maps. Every error returns the same structured `detail` (`status`, `code`, `message`); see the [User Manual](docs/USER_MANUAL.md) for the contract. The server is for evaluation; validate it independently before operational deployment.

### 5. AI agents (Model Context Protocol)

```json
{
  "mcpServers": {
    "gisindia4logistics": { "command": "python", "args": ["/path/to/gisindia4logistics/plugins/gisindia4logistics/launch_mcp.py"] }
  }
}
```

The portable launcher resolves `.venv` and sets `GIS4LOGISTICS_DATA_PATH` automatically from any working directory (or run `gisindia4logistics mcp` / `/path/to/.venv/bin/python -m mcp_server.server` inside an editable install).

**Over HTTP (shared server).** The same tools are served at `POST /mcp` by the REST server, for a team server on a laptop or on Google Cloud Run. It needs at least one Bearer token, one per colleague:

```bash
cp .env.example .env     # then set GIS4LOGISTICS_MCP_API_KEYS=me:<token>; make a token with:
python -c "import secrets; print(secrets.token_urlsafe(32))"
gisindia4logistics serve --env-file .env --host 127.0.0.1 --port 8080   # or: docker compose up --build
claude mcp add --transport http gisindia4logistics http://localhost:8080/mcp --header "Authorization: Bearer <token>"
```

Without a token `/mcp` answers 503; `GIS4LOGISTICS_MCP_REQUIRE_AUTH=true` makes the server refuse to start instead, and `GIS4LOGISTICS_MCP_ONLY=true` hides the REST API. Over HTTP, village maps come back as inline PNG images only (no files are kept). `scripts/audit/smoke_mcp_http.py <url>` checks a running server end to end. Settings: [`.env.example`](.env.example) and the [User Manual](docs/USER_MANUAL.md).

23 tools, each with a title and annotations (all read-only except the two map tools, which write image files on a local install). Bad input comes back with the fixed error contract plus a `Hint:` block naming what to fix.

| Tool | What it does |
|---|---|
| **Find places** | |
| `gis_search_places` | States, districts, sub-districts, villages, facilities, stations or toll plazas by name, part of a name, former (2011) name, alias or code |
| `gis_locate_point` | The state, district (LGD code), sub-district and nearest village for a coordinate |
| `gis_list_facilities` | Facilities of one type (14 types) by state, text or category, with codes, coordinate precision and sources |
| `gis_find_nearest_facilities` | Nearest ports, ICDs, MMLPs, other hubs and toll plazas to a point (optionally only some types) |
| **Districts and states** | |
| `gis_get_district_scorecard` | Logistics and demographic profile for any district |
| `gis_get_state_profile` | A state's population, facilities, village access and best/worst districts |
| `gis_rank_districts` | Districts ranked by one of 47 registered metrics, nationally or within a state |
| `gis_compare_districts` | Weighted scores, strengths and gaps for 2-50 districts |
| `gis_plot_district_map` | PNG map of a metric by district for a state or India (inline image) |
| `gis_get_subdistrict_profile` | Sub-district access metrics + LGD directory linkage (6,636 ABDB sub-districts) |
| `gis_get_subdistrict_census` | Census 2011 sub-district PCA & Table A-01 demographic/area indicators (5,988 rows) |
| **Ports, freight and villages** | |
| `gis_get_port_options` | The 12 major ports by drive time from a district, its hinterland and freight mode |
| `gis_get_facility_catchment` | Districts and population within a drive time of a major port or an MMLP |
| `gis_simulate_port_catchment` | Gravity-based port contestability |
| `gis_calculate_intermodal_freight_cost` | Road vs rail vs DFC comparison |
| `gis_find_underserved_villages` | A district's villages farthest from a facility type |
| `gis_plot_villages_map` | Leaflet HTML or 300 DPI PNG accessibility map (returned inline as a reduced PNG) |
| `gis_get_freight_statistics` | Reconciled annual rail loading, port throughput, and MoRTH road length series (142 records) |
| **Routes** | |
| `gis_plan_highway_route` | Canonical route with quality warnings and provenance |
| `gis_route_toll_plazas` | Route plus the OpenStreetMap toll plazas along it, at modelled rates |
| `gis_distance_matrix` | Drive time and road distance for up to 10 x 10 origin-destination pairs |
| `gis_highway_route_and_tolls` | Coordinate route plus a distance-based toll estimate |
| **Sources** | |
| `gis_get_dataset_info` | Source, licence, vintage and quality of each dataset |

The server also gives clients **instructions** (how to use the tools and what the numbers are), five **resources** (`gis4l://metrics`, `gis4l://limitations`, `gis4l://catalog`, `gis4l://licence`, `gis4l://version`, plus `gis4l://states/{state}`) and five **prompts** (district brief, port selection, district comparison, underserved villages, route check). Road-route values more than 3x the straight line carry a `caveat`.

### 6. QGIS, ArcGIS, Kepler.gl or GeoPandas

```python
import geopandas as gpd, pandas as pd
districts = gpd.read_file("data/administrative/india_districts_lgd.geojson")   # 780 districts
nh = gpd.read_parquet("data/roads/india_nh_network.parquet")                    # 141,382 NH segments + 62,579 gap_fill rows
dfc = gpd.read_file("data/rail/dfc_network.geojson")                            # WDFC, EDFC, link
ports = pd.read_csv("data/logistics_hubs/ports.csv")                            # lat/lon columns
```

---

## Known Limitations

These limitations are disclosed alongside the committed outputs; details are in the [CHANGELOG](CHANGELOG.md) and `data/analysis/producer_limitations.json`.

- **Gravity model.** The parameters (α 0.85, β 1.65) are **uncalibrated**; a sensitivity table is in the [model assumptions](docs/model_assumptions.md).
- **Routing scope.** Routing uses the OSM National Highway network plus selected links of other roads, at free-flow speeds; most state roads are not in it. 45 district–facility routes are more than 3× the straight line and over 100 km longer; each is listed with a reason in [`nh_long_detours.csv`](docs/review/nh_long_detours.csv).
- **Island values.** Highway-access values for Lakshadweep and the Nicobars are over-sea distances.
- **Isochrone snapping.** Hubs snap to the nearest highway component of at least 1,000 nodes within 150 km. This is a modelling policy.
- **Tolls.** Toll figures are distance-based estimates, not FASTag/NHAI tariffs.
- **API warnings.** API responses do not yet carry these routing limitations at the point of use; read `producer_limitations.json`.
- **Reference vintages and coverage.** Rail stations are a 2016 base, and some hub coordinates are city-level approximations (flagged per row). The GCT list is the 2023 identified roster.

---

## 📖 Documentation

- 📘 **[User Manual](docs/USER_MANUAL.md)**: installation, Python cookbook, API, mapping and QGIS workflows.
- 📐 **[Model Assumptions](docs/model_assumptions.md)**: speeds, toll formulas and freight-cost models.
- 📚 **[Data Sources](docs/sources.md)**: upstream URLs, vintages and lineage.
- 📜 **[Data Licensing](DATA_LICENSE.md)**: terms by source class and unresolved conditions.
- 🗓️ **[Changelog](CHANGELOG.md)**.

---

## About This Project

GISIndia4Logistics is a **personal hobby project**: one person's spare-time effort to make Indian logistics data easier to work with. It is shared as-is, without warranty or support commitments, and it is not affiliated with any government body or company.

- **Contributions:** pull requests and outside contributions are not being accepted. Feel free to fork it.
- **Data or licence concerns:** if you hold rights in a dataset here and want it attributed differently or removed, open an issue using the *Source or license concern* template.
- **Security:** see [SECURITY.md](SECURITY.md).
- **Citing:** if you use it in research, see [`CITATION.cff`](CITATION.cff).

---

<div align="center">
  <sub>An independent open-source project for Indian logistics and geospatial analysis. © OpenStreetMap contributors for OSM-derived layers.</sub>
</div>
