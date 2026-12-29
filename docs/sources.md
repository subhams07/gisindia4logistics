# Data Sources, Lineage & Methodology

Comprehensive, per-source documentation of datasets, provenance, licensing, lineage, and validation gates across all layers of the **GISIndia4Logistics India** platform.

Quality status definitions:
- **verified** — passed the repository's recorded validation gates (exact counts vs official registers, geometry checks, coordinate bounds, and join-key checks). This label describes data validation, not legal clearance or source freshness; the audit date and execution context should be recorded with releases.
- **community** — community-curated data without direct ministerial API guarantees (OpenStreetMap, DataMeet); terms vary by dataset. DataMeet boundaries have CC BY 4.0 attribution, but the railway station catalog records an unclear license (no license file), not a blanket reuse grant.
- **sample** — illustrative snapshot committed for testing and demonstration.

---

## 1. Quality Policy & Standards

1. **Official Sources First**: Prefer official Survey of India, Census of India, and Ministry portals (MoRTH, Indian Railways, IPA, CBIC, AAI, NHLML, IWAI, FCI); fall back to curated community data (DataMeet, OSM) only when official sources lack bulk open GIS formats or are restricted.
2. **Deterministic Join Keys**: All layers standardize to **Local Government Directory (LGD)** state, district, sub-district, and village codes.
3. **Validation & Integrity Gates**: Every committed dataset must pass `scripts/audit/audit_all.py` (geometry validity, coordinate bounding, exact official counts).
4. **Transparent Lineage**: Data with specific licensing (GODL-India, ODbL, CC BY 4.0, SoI copyright) is attributed below and in `catalog.yaml`. Inventory labels are not legal clearance; public availability does not establish permission. See [DATA_LICENSE.md](../DATA_LICENSE.md) for mixed terms and unresolved redistribution conditions.

---

## 2. Administrative Boundaries (5 Hierarchy Tiers)

| Hierarchy Level | Dataset & File Path | Count / Scope | Provider & Lineage | License & Governance | Quality Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Level 0 (National)** | `data/administrative/india_states_lgd.geojson` | 1 national boundary | Derived via spatial dissolve of SoI ABDB states | Survey of India public data (attributed; indicative boundaries; see `DATA_LICENSE.md`) | **verified** |
| **Level 1 (States/UTs - Current)** | `data/administrative/india_states_lgd.geojson` | **36 States & UTs** | Survey of India ABDB product (NGDR & UGID; 1:50k DTDB, ORGI 2024–25 harmonized) | Survey of India public data (attributed; indicative boundaries; see `DATA_LICENSE.md`) | **verified** |
| **Level 1 (States - 2011 Vintage)**| `data/administrative/india_states.geojson` | 36 States & UTs | DataMeet maps archive (harmonized to 2011 Census tables) | CC BY 4.0 | **verified** |
| **Level 2 (Districts - Current)** | `data/administrative/india_districts_lgd.geojson` | **780 Districts** | SoI ABDB (disputed slivers dropped); `district_code` = official LGD code via `apply_lgd_codes.py` | Survey of India public data (attributed; indicative boundaries; see `DATA_LICENSE.md`) | **verified** |
| **Level 2 (Districts - 2011)** | `data/administrative/india_districts.geojson` | **640 Districts** | DataMeet maps (Census 2011 district layout, J&K placeholder dropped) | CC BY 4.0 | **verified** |
| **Level 3 (Sub-districts / Talukas)** | `data/administrative/india_subdistricts_lgd.gpkg` | **6,636 Sub-districts** | SoI ABDB product (mojibake font fixed deterministically, 3 duplicate rows dropped) | Survey of India public data (attributed; indicative boundaries; see `DATA_LICENSE.md`) | **verified** |
| **Level 3 (LGD Sub-District Directory & Crosswalk)** | `data/administrative/lgd_subdistricts.csv` | **7,112 Sub-districts** (36 states/UTs, 788/790 LGD districts) | Ministry of Panchayati Raj — Local Government Directory (`lgdirectory.gov.in/webservices/lgdws/subdistrictList`); 98.05% join on pure-numeric ABDB codes (6,094/6,215; 92.94% of all coded features after Audit #18 restores 342 alphanumeric carveouts), 5,568 carry 5-digit `census2011_code` (99.98% join to Census 2011 PCA) | GODL-India | **verified** |
| **Level 3 (Taluka Sample Extract)** | `data/administrative/pune_taluka.geojson` | 14 talukas | OpenStreetMap admin relations (majority-containment stitched polygons) | ODbL | **verified** |
| **Level 4 (Villages - Polygons)** | `data/administrative/villages_parquet/*_soi_villages.parquet` | **658,248 Villages** (36 states/UTs: 586,151 from the SoI portal for 27, 72,097 from SoI files on the National Water Data Portal for the 9 border/NE states) | Survey of India Village Boundary Database (national LCC / EPSG:7755 reprojected to EPSG:4326) | Survey of India public data (attributed; indicative boundaries; see `DATA_LICENSE.md`) | **verified** |
| **Level 4 (Villages - Polygons, border/NE)** | `data/administrative/villages_parquet/*_soi_villages.parquet` | **72,097 Villages** (9 border/NE states) | Survey of India files on the National Water Data Portal (NWIC, Ministry of Jal Shakti), with Census 2011 village population | Government of India open data, attributed to SoI and NWIC | **verified** |
| **Level 4 (Combined National Coverage)** | Village polygons | **658,248 Villages** | Survey of India polygons in all 36 States & UTs | SoI (portal + NWDP) | **verified** |

### Additional Reference & Alternative Administrative Sources
- **ISRO Bhuvan** ([bhuvan.nrsc.gov.in](https://bhuvan.nrsc.gov.in)): National remote sensing portal for satellite imagery and alternative administrative thematic layers.
- **Local Government Directory (LGD)** ([lgdirectory.gov.in](https://lgdirectory.gov.in)): Ministry of Panchayati Raj official master register for state, district, block, sub-district, and gram panchayat codes.
- **DataMeet Maps** ([github.com/datameet/maps](https://github.com/datameet/maps)): Community open GIS boundary repository (CC BY 4.0) used for Census 2011 joins.

### Technical & Processing Notes
- **PAN INDIA ABDB Processing (`process_panindia_boundaries.py`)**: 4 inter-state disputed slivers dropped from state layer (28 from districts/subdistricts). Mojibake font artifacts fixed deterministically (`<` $\to$ a, `>` $\to$ A, `#` $\to$ u — e.g. `BR>HMAUR` $\to$ BRAHMAUR, `Bengal#ru` $\to$ BENGALURU). Mirpur and Muzaffarabad (Jammu and Kashmir) retained with null codes as per source. The source tags Dhule's 4 sub-districts with 598 (Alappuzha's Census code); corrected to Dhule. District codes are then mapped to official LGD codes by `apply_lgd_codes.py`. `@` (u) and `\` (i) are decoded too, case-aware (`DEHRAD@N` → DEHRADUN, `B\dar` → Bidar), and `SOUTH 24PARGANAS` becomes SOUTH 24 PARGANAS; `scripts/clean/patch_boundary_names.py` applied this to the committed layers and makes the sub-district layer use the district layer's names.
- **SoI Village Processing (`fetch_village_boundaries_soi.py`)**: Reprojected from national LCC to WGS 84 (`EPSG:4326`). Processed via `shapely.set_precision(1e-5)` grid-snap and `make_valid()` to eliminate GEOS topological slivers.
- **NWDP Village Ingestion (`fetch_village_boundaries_nwdp.py`)**: Standardizes the Survey of India village GeoJSON zips from the National Water Data Portal for the 9 border/NE states (downloaded by hand into `data/raw/nwdp_villages/`): EPSG:7755 → 4326, same schema and simplify/grid-snap/make_valid pipeline as the SoI portal files, plus `population_2011`/`households_2011`; code 999999 → null `village_code`.

---

## 3. Road Network & Toll Infrastructure

| Dataset & File Path | Scope / Count | Provider & Lineage | License | Quality Status |
| :--- | :--- | :--- | :--- | :--- |
| **National Highway Network**<br>`data/roads/india_nh_network.geojson` | **141,382 segments** (641 NH and National Expressway routes) + **62,579 `gap_fill` routing rows** | OSM India extract of 2026-12-05 (download.openstreetmap.fr, cached by `scripts/fetch/osm_extract.py`): ways with an NH or NE ref on motorway to tertiary roads, foreign ways dropped, simplified 0.0005° keeping shared junction nodes (`fetch_nh_network.py`). Routing rows by `scripts/fetch/fill_nh_gaps.py`: links of real roads joining loose ends, and corridor shortcuts between district points and hubs where the graph was over twice the road network's distance (review list `docs/review/nh_gap_links.csv`) | ODbL | **verified** |
| **Clustered Toll Locations**<br>`data/roads/toll_plazas.csv` (+ `.parquet`) | **1,585 clusters** (model labels: 1,120 NH, 102 expressway, 363 `highway_toll`) | OpenStreetMap Overpass `barrier=toll_booth`, 150m clustering (2026-11 Overpass refresh; PR #29). Each row carries deterministic `toll_id` (`TPL-0001`..`TPL-1585`), unique representative `osm_node_id` (1,550 node / 35 way), LGD `district_code`, and per-row OSM `source_url`. Missing NH labels use nearest-network assignment without a distance limit; no SH/bridge identification, official NHAI identity or verified tariffs | ODbL | **verified** (repository validation only, not official identity/tariff verification) |
| **District Road Network (Sample)**<br>`data/roads/pune_sample_roads.geojson` | 19,019 segments (Pune district) | OSM highway classes (NH, SH, MDR, ODR, Residential) classified via `scripts/fetch/fetch_roads.py` | ODbL | **verified** |

### Additional Road Pointers & Infrastructure Sources
- **NHAI / MoRTH** ([nhai.gov.in](https://nhai.gov.in), [morth.nic.in](https://morth.nic.in)): Ministry of Road Transport and Highways official registers and Basic Road Statistics.
- **NHAI Toll Information System (TIS)** ([tis.nhai.gov.in](http://tis.nhai.gov.in)): Official portal for highway fee determination, chainages, and concessionaires.
- **Geofabrik India Extract** ([download.geofabrik.de/asia/india.html](https://download.geofabrik.de/asia/india.html)): Complete daily PBF extracts of OpenStreetMap India.
- **PMGSY (OMMAS / Samarth / GeoSadak)** ([geosadak-pmgsy.nic.in](https://geosadak-pmgsy.nic.in)): Ministry of Rural Development rural road GIS network.

---

## 4. Railway Infrastructure & Freight Terminals

| Dataset & File Path | Scope / Count | Provider & Lineage | License | Quality Status |
| :--- | :--- | :--- | :--- | :--- |
| **Dedicated Freight Corridors (DFC)**<br>`data/rail/dfc_network.geojson` (+ `.parquet`) | **3 Corridors** (WDFC 1,460 km geodesic, EDFC 1,257 km geodesic, Dadri-Khurja Link 43 km) | OpenStreetMap surveyed track alignments (relations 12145132 & 11154478) + DFCCIL metadata | ODbL | **verified** |
| **DFC Stations & Yards**<br>`data/rail/dfc_stations.csv` | **54 Junction Stations & Crossing Yards** | DFCCIL station master roster with chainages and IR feeder interchange links | GODL-India / Public | **verified** |
| **Railway Stations**<br>`data/rail/railway_stations.csv` (+ `.parquet`) | **9,924 stations** (9,922 in India + 2 international Maitree Express stations `DSN`/`DHCA`) | OpenStreetMap 2026-12-27 India extract, reconciled with the 2016 DataMeet table by `scripts/fetch/build_osm_rail_stations.py`; 693 stations OSM lacks are kept from DataMeet (`match_method` = `baseline`); zone/division from the 2016 table and the category roster | ODbL; DataMeet rows: licence not declared | **verified** |
| **Station Categories (NSG1-6)**<br>`data/rail/station_categories.csv` | **5,938 category records; 5,853 joined station codes** | Community classification site `https://railway-stations-classification.pages.dev/` (NSG1–NSG6, passenger footfall & earnings), ~2023 catalog vintage; PR #29 fixed 32 state labels (`docs/review/station_category_state_review.csv`; 1 documented code collision `TDK`); Ministry of Railways classification lineage, not a direct verified official feed | Unclear per catalog; reference use, cross-check before publication-grade use; public accessibility is not permission | **community** |
| **Freight Terminals (GCT)**<br>`data/rail/freight_terminals.csv` | **84 Gati Shakti Cargo Terminals** (all 84 geocoded, 0 pending) | PIB PRID 1910049 annexure (Ministry of Railways); geocoded via stations crosswalk, port fallbacks, Nominatim, and OpenStreetMap (final 6 greenfield sites in PR #29); all 84 checked inside state polygons | GODL-India (PIB) / ODbL (OSM coords) | **verified** |

### Additional Rail Sources & Pointers

The catalog labels the classification vintage approximately 2023, while the enrichment script's introductory comment calls it 2024. That discrepancy has not been resolved by a verified dated upstream snapshot. The script also permits fallback to an agent scrape cache when the network source is unavailable; committed records therefore cannot be certified as a dated live-source snapshot. Treat the classification vintage as approximate; neither description establishes a refreshed station-location database or current operational status.
- **Indian Railways / Railway Board** ([indianrailways.gov.in](https://indianrailways.gov.in)): Annual statistical statements, zonal divisions, and freight operating statistics.
- **Dedicated Freight Corridor Corporation (DFCCIL)** ([dfccil.com](https://dfccil.com)): WDFC and EDFC project alignments and freight feeder yards.
- **Open Government Data (OGD) Platform** ([data.gov.in](https://data.gov.in)): Indian Railways station masters and train timing datasets.

---

## 5. Multi-Modal Logistics Hubs & Industrial Clusters

| Dataset & File Path | Scope / Count | Provider & Primary Source URL | License | Quality Status |
| :--- | :--- | :--- | :--- | :--- |
| **Industrial Nodes (NICDC)**<br>`data/logistics_hubs/industrial_nodes.csv` | **20 Smart Industrial Cities & Clusters** | National Industrial Corridor Development Corporation ([nicdc.in](https://nicdc.in)) via official PIB releases (PRIDs 2049312, 2232996, 1684631, relid 87421) & SPV/state portals — DMIC, CBIC, AKIC, VCIC, HBIC, BMIC, HNIC | GODL-India | **verified** |
| **PM MITRA Mega Textile Parks**<br>`data/logistics_hubs/pm_mitra_parks.csv` | **7 Mega Textile Parks** | Ministry of Textiles via official PIB releases ([PRID 2297501](https://www.pib.gov.in/PressReleasePage.aspx?PRID=2297501); original 7-site announcement [PRID 1908052](https://www.pib.gov.in/PressReleasePage.aspx?PRID=1908052)) | GODL-India | **verified** |
| **Major & Commercial Sea Ports**<br>`data/logistics_hubs/ports.csv` | **22 ports** (12 Major + 10 non-major; 22/22 UN/LOCODEs; 22/22 `site`) | IPA + official port authority / operator URLs (22/22 non-Wikipedia); UNECE UN/LOCODEs; Visakhapatnam & Gangavaram relocated to OSM port features inside AP (PR #29) | Mixed official port authority & operator references; per-row terms | **verified** |
| **Inland Container Depots (ICD / CFS)**<br>`data/logistics_hubs/icds.csv` | **44 ICDs / CFSs** | Per-row documents that name the facility: CONCOR terminal list (August 2025), JNPA ICD codes, DGFT and CAG annexures, PIB. 6 rows have no such document and keep the CBIC link ([`hub_source_check.csv`](review/hub_source_check.csv)); city/depot approximations | Mixed official references; per-row terms unresolved | **community** |
| **Land Border ICPs**<br>`data/logistics_hubs/icps.csv` | **19 Integrated Check Posts** | LPAI page of each ICP; Zorinpui and Sunauli have none and keep Wikipedia | Mixed official references / 2 Wikipedia rows; per-row terms unresolved | **verified** (catalog checks only) |
| **Air Cargo Airports**<br>`data/logistics_hubs/air_cargo.csv` | **25 Cargo Terminals** (25/25 `site`) | AAI + official airport operator URLs (25/25 non-Wikipedia); site coordinates verified via OSM aerodrome features (`docs/review/hub_site_check.csv`, PR #29) | Mixed official AAI & airport operator references; per-row terms | **verified** |
| **Multimodal Logistics Parks**<br>`data/logistics_hubs/mmlps.csv` | **20 MMLPs** | NHLML / PIB; consult per-row URLs | Mixed official references; per-row terms unresolved | **verified** (catalog checks only) |
| **Inland Waterway Terminals**<br>`data/logistics_hubs/inland_waterway_terminals.csv` | **40 Terminals** (NW-1/2/3/4/5/16) | Inland Waterways Authority of India ([iwai.nic.in](https://iwai.nic.in)) | GODL-India | **verified** |
| **Food Grain Depots**<br>`data/logistics_hubs/fci_depots.csv` | **77 Storage Depots** | FCI ([fci.gov.in](https://fci.gov.in/)); city-level coordinates, not a complete official depot register | GODL-India per catalog; per-row terms require review | **community** |
| **Cold Chain & CA Storages**<br>`data/logistics_hubs/cold_chain_storages.csv` | **15 Major Cold Logistics Hubs** | National Centre for Cold-chain Development ([nccd.gov.in](https://nccd.gov.in)) / APEDA | GODL-India | **verified** |
| **Industrial Estates & Parks**<br>`data/logistics_hubs/industrial_estates.csv` (+ `.parquet`) | **318 estates** | OpenStreetMap India extract (2026-12-27); kept by name, defence and single-plant sites left out | ODbL | **verified** |
| **APMC e-NAM Mandis**<br>`data/logistics_hubs/enam_mandis.csv` | **16 Major Wholesale Terminal Markets** | Directorate of Marketing & Inspection ([enam.gov.in](https://enam.gov.in)) | GODL-India | **verified** |

---

## 6. Freight Flows & Transport Demand Tables

| Dataset & File Path | Series / Dimensions | Primary Anchor & Lineage | License | Quality Status |
| :--- | :--- | :--- | :--- | :--- |
| **Rail Freight Annual Series**<br>`data/freight/rail_freight_annual.csv` | 66 series across 6 FYs (2019-20 to 2024-25) | Economic Survey Statistical Appendix Table 1.27A (Ministry of Railways, excl. KRCL): **1,588.06 MT** in FY23-24, **1,614.9 MT** in FY24-25 (P); 10 commodity groups reconcile to national total | GODL-India | **verified** |
| **Port Throughput Annual Series**<br>`data/freight/port_throughput_annual.csv` | 65 series across 5 FYs (2019-20 to 2023-24) | Ministry of Ports, Shipping & Waterways / IPA Basic Port Statistics: **819.23 MT** in FY23-24 (Paradip #1 at **145.38 MT**); all 12 ports reconcile to national total | GODL-India | **verified** |
| **Road Network Length Indicators**<br>`data/freight/road_indicators_annual.csv` | 11 series across 5 FYs | Economic Survey Table 1.28 & MoRTH Basic Road Statistics (NH length **146,145 km** in FY23-24) | GODL-India | **verified** |

---

## 7. Demographics & Post-2011 Allocations

| Dataset & File Path | Scope / Count | Methodology & Validation | License | Quality Status |
| :--- | :--- | :--- | :--- | :--- |
| **Census 2011 District Indicators**<br>`data/demographic/census2011_district_key_indicators.csv` | 640 districts | Total population **1,210,854,977** exactly matching official Census Primary Census Abstract (PCA) | GODL-India | **verified** |
| **Census 2011 Sub-District Indicators (PCA + Table A-01)**<br>`data/demographic/census2011_subdistrict_key_indicators.csv` | **5,988 sub-districts** (640 districts) | Official ORGI NADA `#42559` (PCA) + `#42526` (Table A-01: area, villages, towns); composite key `(census_state_code, census_district_code, census_subdistrict_code)` (30 `99999` non-subdistrict rows flagged); **1,210,854,977** total population, 640/640 districts match with 0 diff | GODL-India | **verified** |
| **781-District Population Allocation**<br>`data/demographic/district_population_estimates.csv` | **781 current districts** | 50/50 area & village count geometric overlay in `EPSG:7755`; exactly preserves Census 2011 counts for 568 unchanged districts (**1,210,846,210** population conserved) | Derived / GODL-India | **verified** |

---

## 8. Analysis Outputs & Shortest-Path Matrices

| Dataset & File Path | Scope / Resolution | Methodology & Metrics | License | Quality Status |
| :--- | :--- | :--- | :--- | :--- |
| **Village Dual-Distance Tables**<br>`data/analysis/*_village_access.csv` | **658,248 villages** (36 states/UTs) | Geodesic straight-line distance (WGS84 ellipsoid) to the nearest target of each type; EPSG:7755 only narrows the candidates | Derived in repo | **verified** |
| **State District Summary Rollups**<br>`data/analysis/*_district_access_summary.csv` | 36 state tables | Population-weighted catchment shares (% within 10 km, 25 km and 50 km) and median distances | Derived in repo | **verified** |
| **National Composite Accessibility**<br>`data/analysis/india_district_access_summary.csv` | **816 rows** (780 districts + 36 state pop-weighted rows), keyed on `(state, district_code, district)` | Unified all-India demographic-weighted accessibility indicators | Derived in repo | **verified** |
| **Highway Travel-Time Summary**<br>`data/analysis/nh_district_travel_time_summary.csv` | **780 districts** | Dijkstra drive times and road distances using geodesic edge lengths on the 561,223-node highway graph | Derived in repo | **verified** |
| **District to Port Matrix**<br>`data/analysis/nh_district_port_matrix.csv` | **780 districts $\times$ 22 commercial ports** | Modelled road distance and drive time to each commercial port, with island districts flagged | Derived in repo | **verified** |
| **Multi-Modal Freight Cost Model**<br>`data/analysis/district_freight_modal_split.csv` | **780 districts** | End-to-end freight cost and CO2 emissions comparison (INR/tonne & kg CO2/tonne) across Road Trucking, Conventional Rail, and DFC Heavy-Haul Rail; CO2 factors from NITI Aayog & RMI *Fast Tracking Freight in India* (June 2021): 101.0 g/tkm road, 11.5 g/tkm rail, 9.5 g/tkm DFC assumption | Derived in repo | **verified** |
| **Port Hinterland Gravity Model**<br>`data/analysis/district_port_hinterland_catchment.csv` | **780 districts** | Huff / Reilly Gravity Model market share capture P(ij) and hinterland contestability across **22 commercial ports** (`scope="commercial"` default: 12 IPA major FY24 + 10 non-major ports from APSEZ FY24, GPPL FY24 using 10.5 t/TEU, and Vizhinjam Phase 1 designed capacity eq. 1.0 M TEU × 10.5 t/TEU); `scope="major"` retains the 12-port IPA baseline | Derived in repo | **verified** |
| **Commercial Port & MMLP Isochrones**<br>`data/analysis/*_isochrones.geojson` | **148 polygons** (88 port + 60 MMLP) | Vector drive-time catchment polygons at 4/8/12/24 h (ports) and 4/8/12 h (MMLPs) generated via Dijkstra network traversal | Derived in repo | **verified** |

---

## 9. Attribution & Citations

- **Administrative Boundaries**: "Administrative boundaries by Survey of India (ABDB Lineage, 2024–25 ORGI Harmonization) and DataMeet Community (CC BY 4.0)"
- **OSM Roads, Toll Booths & OSM Rail Extracts**: "© OpenStreetMap contributors (ODbL)"
- **Railway Station Register**: "© OpenStreetMap contributors (ODbL); DataMeet railways, 2016 (Indian Railways/erail lineage) for rows with match_method = baseline; classification enrichment from railway-stations-classification.pages.dev". The DataMeet rows have no declared licence; attribution alone does not grant redistribution permission.
- **Logistics Hubs**: Cite each record's publisher and source URL; the catalog records mixed official references and Wikipedia lineage. Attribution is not a blanket GODL-India grant or proof of redistribution rights.
- **Official Demographic and Statistical References**: Cite the applicable ORGI / Census of India, MoRTH, Indian Railways, IPA or other publisher and its stated terms separately from compiled hub records.
- **Non-Major Commercial Port Throughput & CO2 Emission Factors**:
  - Non-major port FY24 baselines: APSEZ FY24 operational disclosures (Mundra 180.0 MMT, Krishnapatnam 59.0 MMT, Dhamra 43.0 MMT, Gangavaram 37.0 MMT, Hazira 26.0 MMT, Karaikal 12.0 MMT, Kattupalli 12.0 MMT, Dahej 10.3 MMT); FY25 reference figures noted in `docs/model_assumptions.md`.
  - Pipavav Port (12.5 MMT): Gujarat Pipavav Port Ltd (GPPL) FY24 disclosure — 808,464 TEUs × 10.5 t/TEU (~8.49 MMT) + 2.71 MMT dry bulk + 1.29 MMT liquid bulk.
  - Vizhinjam International Seaport (10.5 MMT): Phase 1 designed capacity equivalent (1.0 M TEU × 10.5 t/TEU; commercial operations began Dec 2024; FY26 full year 1.296 M TEU).
  - Freight CO2 emission factors: NITI Aayog & Rocky Mountain Institute (RMI), *Fast Tracking Freight in India* (June 2021) — 101.0 g CO2/tkm (road), 11.5 g CO2/tkm (conventional rail), 9.5 g CO2/tkm (electrified heavy-haul double-stack DFC model assumption).


