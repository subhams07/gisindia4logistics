# Build log

What was built, in order, with the reasons and the mistakes. Each phase describes the repository as it was at that
time: files, commands and counts named here may since have changed or gone (removed ones are in the git history). The
rules that still apply are in [`AGENTS.md`](../AGENTS.md), decisions with their reasons in the
[decision log](decision_log.md), and changes for users in the [changelog](../CHANGELOG.md).

Add a phase at the end for work worth remembering, and put any rule it teaches into `AGENTS.md`, under its topic.

### Phase 1: scaffold + core datasets
1. Planned hybrid repo (catalog + scripts + committed data), MIT for code,
   per-dataset data licenses. Wrote README, CONTRIBUTING, LICENSE,
   .gitattributes, requirements.txt (geopandas/shapely/pyproj/requests/pyyaml/pandas/matplotlib/mapclassify), docs.
2. **Administrative boundaries**: downloaded DataMeet maps master zip
   (https://github.com/datameet/maps/archive/refs/heads/master.zip, ~230 MB, CC BY 4.0).
   Processed by `scripts/fetch/fetch_admin_boundaries.py`: 36 states;
   districts are Census-2011 vintage — **641 features raw, one is a "DATA
   NOT AVAILABLE" placeholder in J&K (dropped → 640)**. Name normalization
   via `STATE_NAME_FIXES` (datameet spellings: "Arunanchal Pradesh",
   "Dadara & Nagar Havelli", etc.). Committed simplified (0.001°) with
   coordinates rounded to 5 decimals (`write_geojson` in standardize.py).
3. **Census 2011 demographics**: CSV from
   https://github.com/RajaBhavesh/India-Census-2011-Analysis-Using_Python
   (Project5/file.csv). **Validation gate** in `fetch_demographics.py`:
   640 districts, total population exactly 1,210,854,977, male+female=total,
   UP/Maharashtra totals match — script refuses to write on mismatch.
   Note: 2011 vintage → Telangana inside AP; DNH+DD merged to current UT name.
4. **Rail stations**: DataMeet railways stations.json → CSV
   (`data/rail/railway_stations.csv`), 8,697 rows with coords; zone ~45%
   filled; vintage 2016; no license declared (flagged in catalog).
5. **Logistics hubs**: compiled via web research into 4 CSVs (ports/icps/icds/
   air_cargo) with columns name, hub_type, state, city, latitude, longitude,
   operator, capacity_notes, source_url. Validated: in-India bbox, no dups.
   ICD/ICP coords are city approximations (flagged per row).
6. **Roads fetcher** (`fetch_roads.py`): Overpass API, OSM highway tags →
   Indian classes via `classify_osm_road` (ref=NH… takes precedence;
   `_link` suffix stripped). Committed sample: Pune district major classes,
   19,019 segments, simplified 0.0005° → 5.6 MB.
7. **Rail lines fetcher** (`fetch_rail.py`) + village boundaries fetcher
   (`fetch_village_boundaries.py`, OSM admin relations).
8. **Demo** (`make_demo.py` + notebook): one district → boundary + roads +
   rail + stations + hubs → GeoPackage + PNG. Ran for Pune; map visually
   verified. Census row joined and printed.
9. Git init (main), commits. `.zcode/` artifacts gitignored.

### Phase 2: quality hardening + legal
10. Maintainer directive: high-quality datasets only → added validation gates
    everywhere; census passed exactly.
11. **India geospatial legal**: researched 2021 DST Guidelines (liberalized;
    negative lists for attributes/areas; accuracy thresholds ~1 m horizontal /
    3 m vertical DEM / 1 milli-gal gravity — all far from anything here).
    Wrote `docs/legal_compliance.md`, README legal section, map disclaimer
    footers (boundary data is indicative, not SoI-authoritative).

### Phase 3: talukas (OSM)
12. OSM admin_level numbering **varies by state**: Maharashtra district=5,
    taluka=6; some states use 6/7. Script auto-probes levels 6+7 and filters
    by majority-containment (>50% area inside district polygon — plain
    `intersects` keeps neighbors' border slivers). Proper multipolygon
    assembly: member ways stitched into closed rings (`stitch_rings`),
    inner rings subtracted. Pune: 14/14 talukas, area sum = 100.0% of
    district. **Village polygons in OSM India ≈ zero** (villages are place
    nodes) — documented dead end.

### Phase 4: Survey of India villages (the big one)
13. Maintainer pointed to
    https://surveyofindia.gov.in/pages/village-boundary-data-base-of-entire-india
    — free, login-free per-state zips, shapefile in national LCC (WGS84),
    **LGD codes at every level** + village name + Rural/Urban category.
    27 states/UTs published; **9 absent: Assam, Arunachal, HP, J&K, Ladakh,
    Manipur, Meghalaya, Mizoram, Nagaland** (border states — treat as
    deliberate).
14. Wrote `fetch_village_boundaries_soi.py`: download → extract → reproject
    LCC→4326 → rename to snake_case schema → optional district filter →
    simplify → validate → GeoJSON per state in
    `data/administrative/villages/{state}_soi_villages.geojson`.
15. **Maintainer decision: treat SoI data as redistributable** (openly
    downloadable), attributed per file, remove-on-request — documented in
    legal_compliance.md. Raw zips stay gitignored (`data/raw/soi_villages/`).
16. Batch-fetched all 27 states. **SoI CDN throttles/breaks large downloads**
    (502s, ChunkedEncodingError on >100 MB files) → fetcher now validates zip
    magic + `zipfile.is_zipfile`, deletes corrupt partials, retries 4× with
    30-90 s backoff. Parallel workers (4×) helped; user hand-delivered 6 zips
    via browser (UP, WB, Uttarakhand, Tripura, Telangana, Rajasthan) which
    bypassed the flaky CDN (place zips in `data/raw/soi_villages/` with the
    exact names and the script uses them as cache).
17. **Per-state schema quirks handled**: Telangana ships mixed-case columns
    (Dist_LGD, Vill_cat) → columns uppercased before rename. Some UTs
    (Puducherry) lack sub-district columns → validation is tolerant.
    Zip slugs are irregular: "PUNDUCHERRY" (typo), "Dadra Nagar Haveli &
    Daman Diu" (spaces & ampersand) — see STATE_ZIPS map.
18. **Geometry validity pipeline (hard-won)**: naive simplify+round produced
    invalid geometries that only appeared on GeoJSON re-read. Final approach:
    per-feature `simplify(tol)` → `shapely.set_precision(1e-5)` grid-snap →
    `make_valid()`, with fallbacks (buffer(0), then largest-polygon) because
    Karnataka has free-hole shells that crash GEOS vectorized ops with
    TopologyException. ~11 zero-area villages exist in SoI's own source
    (e.g. Dhaond, Burhanpur MP) → dropped and reported. All 27 files
    re-validated valid. Grid-snap 1e-5 matches write_geojson's 5-decimal
    rounding, so what is validated is what is written.
19. State-level spot checks passed: Sikkim 447/6/18, Pune 1,884 villages/14
    sub-districts (= OSM taluka count), Telangana 33 districts, UP 75.

### Phase 5: PAN INDIA LGD boundaries (SoI ABDB)
20. User supplied `State_District_Subdistrict_PAN INDIA.rar` (202 MB).
    No 7-Zip on the machine — **Windows' built-in bsdtar
    (`C:\Windows\System32\tar.exe`) reads RAR fine**. Extracted to
    `data/raw/panindia/`.
20b. **Provenance resolved later**: user supplied SoI's official ISO 19115
    metadata (`docs/metadata/abdb/*.xlsx`) — the archive is SoI's ABDB
    product (provider: DIRECTOR, NGDR & UGID, Survey of India; lineage:
    1:50,000 DTDB, ORGI-harmonized 2024–25; published 2026-05-06; horizontal
    RMSE ±12.5 m; constraints: copyright, governed by Geospatial Guidelines
    2021 — good-faith redistribution posture documented in
    legal_compliance.md; re-evaluate before making the repo public).
21. Processed by `scripts/clean/process_panindia_boundaries.py`:
    - States 40 → **36** after dropping 4 "DISPUTED (X & Y)" inter-state
      slivers.
    - Districts 808 → **780** after dropping 28 disputed slivers (rows with
      NaN state + REMARKS containing DISPUTED). Mirpur & Muzaffarabad (J&K)
      kept with null LGD codes ("NOT AVAILABLE" in source).
    - Sub-districts 6,667 → 6,639. 89 rows have null LGD codes in source;
      one genuine code collision (3606 shared by Bari Pattan J&K / Khirkiya MP).
    - **Mojibake fix**: provider's legacy font replaced chars — deterministic
      map `{<:a, >:A, #:u}` (BR>HMAUR→BRAHMAUR, Dh<rw<d→DHARWAD,
      Bengal#ru→BENGALURU); 169 rows affected.
    - Outputs: `india_states_lgd.geojson` (2.3 MB), `india_districts_lgd.geojson`
      (9.3 MB), `india_subdistricts_lgd.gpkg` (22 MB).
22. `standardize.load_districts()/load_states()` prefer the LGD (current)
    files; make_demo and taluka fetcher switched to them. Census-2011 files
    kept for census joins.

### Phase 6: publishing
23. **File-size policy relaxed by maintainer**: no 10 MB cap; commit
    everything; >20 MB preferably LFS-routed formats (but see LFS lesson).
24. Installed GitHub CLI via `winget install GitHub.cli`; user ran
    `gh auth login` (browser). Canonical public repo:
    https://github.com/subhams07/gisindia4logistics
25. **LFS lesson**: account's LFS budget was exhausted → push blocked on the
    single LFS-routed gpkg. Fixed by `git lfs untrack` + commit as regular
    blob + **`git lfs migrate export --everything --include=<path>`** to
    rewrite history (pointers in old commits block pushes even after
    untracking the tip). Repo now uses zero LFS.
26. Push succeeded. GitHub warns (only warns) about 2 files >50 MB
    recommended size: UP villages 72.7 MB, MP villages 52.3 MB. Hard limit
    is 100 MB — all files below it.

### Phase 7: analysis toolkit + national NH network (2026-08-23)
27. **Accessibility analysis**: `scripts/analyze/nearest_facility.py` — per-
    village straight-line distance to nearest facility of each type
    (rail_station/icd/port/air_cargo/icp/mmlp/iw_terminal/fci_depot — any
    CSV present in data/logistics_hubs or data/rail). EPSG:7755
    `sjoin_nearest`; representative_point() for village polygons. Outputs:
    per-village CSV + district summary with `__STATE__` population-weighted
    row (Census 2011; post-2011 districts carry no population by design —
    e.g. Haryana's Charki Dadri). Example outputs committed: Sikkim, Haryana
    (headline: 92.5% of Haryana villages within 25 km of a rail station).
    Gotcha: hub CSVs use `name`, stations table uses `station_name` —
    loader normalizes to `fac_name`.
28. **NH network**: `scripts/fetch/fetch_nh_network.py` →
    `data/roads/india_nh_network.geojson` (35 MB). One India-bbox Overpass
    query for ways with ref~NH on motorway/trunk/primary; 145k segments,
    ~700 distinct NH numbers; simplify 0.0005 + make_valid. **Caveat**:
    summed length ~198k km overcounts official ~146k km (dual carriageways
    are separate ways) — fine for geometry/routing, not length stats.
    Per-state fallback loop exists if the big query ever fails.

29. **Rail upgrade** (2026-08-23):
    - `data/rail/station_categories.csv` — 5,941 stations NSG1-6 (+NSG*P
      suburban variants) from community site
      railway-stations-classification.pages.dev (license unclear — flagged);
      92.5% code-join to railway_stations.csv; NSG1=22 matches official.
    - `data/rail/freight_terminals.csv` — 84 Gati Shakti Cargo Terminals,
      transcribed from PIB PRID 1910049 annexure (GODL-India).
      `scripts/fetch/build_gct_terminals.py` reproduces the coordinate join:
      exact -> substring -> difflib fuzzy (cutoff 0.82) against stations
      table, then hub-CSV fallback for port GCTs (Krishnapatnam, Paradeep).
      70/84 geocoded; 14 greenfield sites coordinate-pending (flagged).
    - Note: agents died twice mid-research with a model "no text returned"
      error — the station-categories file was salvaged from the partial run;
      GCT compilation was done in-session afterward.
30. **Hub gap datasets** (2026-08-23, agent-compiled then validated):
    mmlps.csv (20 — NHLML awarded roster vs original 35-site identification,
    status flagged per row), inland_waterway_terminals.csv (40 — NW-1/2/3/4/
    5/16 with official capacities), fci_depots.csv (77 — city-level coords;
    FCI publishes no complete register). All consumed automatically by
    nearest_facility.py via FACILITY_SOURCES.
31. **catalog.yaml had a latent YAML syntax error** (unquoted `3606: ` inside
    a quality_notes scalar) — caught when adding a `yaml.safe_load` check.
    Rule: run `python -c "import yaml; yaml.safe_load(open('catalog.yaml'))"`
    after every catalog edit.

### Phase 8: all-India accessibility (2026-08-23)
32. `nearest_facility.py --all` covers ALL 36 states/UTs. 27 at village
    level (SoI polygons); the 9 border/NE states run on district centroids
    (`unit` column = district_centroid; villages_geojson_path now returns
    None instead of exiting). Committed outputs: per-village CSVs,
    per-district summaries, and `data/analysis/india_district_access_
    summary.csv` (817 rows incl. 36 `__STATE__` rows). National headline:
    population-weighted mean distance to a rail station 13.6 km, to an ICD
    121 km across the 27 village-level states (island UTs 300-1200 km).
    Three bugs fixed during the run:
    (a) sjoin_nearest equidistant ties duplicate rows -> dedupe index
        before assigning values;
    (b) MP's SoI file has a typo'd `Villl_name` column (three L's) ->
        alias map in the loader (the old MP output silently lacked village
        names; regenerated 58,686 villages);
    (c) PAN INDIA district names carried stray `\r` (e.g. "CHIRANG\r") ->
        strip() in process_panindia_boundaries; all three LGD layers
        regenerated.
    Maharashtra initially fell back to district centroids because only the
    Pune extract existed — full state file (44,659 villages) generated and
    the analysis rerun at village level.

### Phase 9: full data audit (2026-08-23)
33. `scripts/audit/audit_all.py` — 212 checks across every dataset:
    completeness vs verified references, schema, geometry validity on
    re-read, coordinate sanity, cross-layer LGD joins, analysis
    reproducibility (recomputes sample distances), catalog-vs-disk. Run it
    after ANY data change; exits non-zero on FAIL. Report at
    `docs/audit_report.md`.
34. Three evaluate-fix-evaluate cycles: 28 FAIL -> 4 FAIL -> 0 FAIL
    (201 PASS / 11 documented WARN). Real bugs found & fixed:
    - ~~**Malegaon (LGD 598) missing from districts**~~ — WRONG diagnosis,
      reverted in item 41: the "missing" district was Dhule's own 4
      talukas mis-coded 598 in the source; the dissolve duplicated Dhule
      (781 districts). Correct count is 780.
    - TN/Puducherry `Subdist` column alias (sub-districts restored).
    - MP `Villl_name` typo (names restored).
    - 3 exact-dup subdistrict rows; NH junk refs ("Old NH7") + 2 degenerate
      geometries; stray CR in district names (earlier).
    - Reference table was stale vs 2024-25 district formations (Arunachal
      27 incl. Bichom/Keyi Panyor, Chhattisgarh 33, Goa 3 incl. Kushavati).
    Accepted WARNs: ~1k blank village names (SoI source), revenue-vs-census
    village counting for Delhi/Chandigarh, documented gaps (Ladakh 2,
    Puducherry 2/4, J&K Mirpur/Muzaffarabad rows, Delhi Nazul).
    **Audit-script lesson**: naive line-counting breaks on multiline CSV
    names; NaN != "" comparisons don't filter; glob patterns in catalog
    paths need expansion; quote YAML values with colons — THREE separate
    audit-script bugs produced false FAILs that looked like data bugs.

### Phase B: post-2011 population allocation & analysis update (2026-08-23)
35. **Population allocation for all 781 current districts** (`scripts/analyze/allocate_population.py`):
    - Geometrically overlays 640 Census 2011 parent districts with 781 current LGD districts in EPSG:7755.
    - Blends area-share with village-count share (50/50) to prevent urban carve-out bias.
    - Preserves exact census counts for unchanged districts; scales jointly by state groups (AP+TG, DNH+DD, J&K+Ladakh) to match official totals.
    - Output: `data/demographic/district_population_estimates.csv` (781 rows: 568 census2011, 134 blended, 79 area_share; sum 1,210,846,210, delta <0.001%).
36. **All-India accessibility rerun with 100% population coverage**:
    - `nearest_facility.py`: updated population lookup to state-scoped code and name matching with difflib fuzzy fallback.
    - Added `build_national_summary()` automatic aggregation in `nearest_facility.py`.
    - Regenerated all 36 state district summaries + national composite `data/analysis/india_district_access_summary.csv` (817 rows, 780/781 non-null pop weights; only unpopulated Disputed (Jharkhand) sliver has NaN).
### Phase C: station enrichment & freight flow series (2026-08-23)
37. **Railway station & category enrichment (Initiative 6a)** (`scripts/fetch/enrich_rail_stations.py`):
    - Upgraded `data/rail/station_categories.csv` (5,938 stations with category, zone, division, state, annual passenger footfall, and earnings).
    - Enriched `data/rail/railway_stations.csv`: filled missing zones, increasing coverage from 48% (4,171) to 79.3% (6,896) and added railway divisions.
38. **Freight-flow & transport demand tables (Initiative 4)** (`scripts/fetch/build_freight_tables.py`):
    - `data/freight/rail_freight_annual.csv`: 61 series across 5 FYs (2019-20 to 2023-24) by commodity group and originating zones; validated against PIB anchor of 1,591 MT in FY24.
    - `data/freight/port_throughput_annual.csv`: 65 series across 5 FYs for all 12 major ports; validated against IPA anchor of 819 MT in FY24 (Paradip #1 at 145.4 MT).
    - `data/freight/road_indicators_annual.csv`: 11 series of MoRTH classified road network lengths (NH, SH, MDR, Rural).
    - Added `audit_freight()` to `scripts/audit/audit_all.py` (57 checks | 57 PASS | 0 FAIL).

### Phase D: national highway travel-time engine (Initiative 3a) (2026-08-23)
39. **National Highway drive-time & shortest-path engine** (`scripts/analyze/nh_travel_matrix.py`):
    - Converts 141,990 NH LineStrings into a topological sparse CSR graph in `EPSG:7755` with speed-weighted edges (Motorway 90 km/h, Trunk 70 km/h, Primary 55 km/h) and 350m junction gap bridging.
    - Mainland connected component contains 289,458 nodes (91.3% of vertices), providing continuous routing across all 777 mainland districts.
    - Computes exact Dijkstra shortest-path drive times (hours/min) and road distances (km) to all logistics hubs and infrastructure targets (Ports, ICDs, MMLPs, Air Cargo, ICPs, Railway Stations, GCT Freight Terminals, and Expressways).
    - Outputs:
      - `data/analysis/nh_district_travel_time_summary.csv` (781 rows: nearest hub names, straight-line km, road distance km, and drive times).
      - `data/analysis/nh_district_port_matrix.csv` (781 rows x 12 major commercial ports drive-time matrix).
    - Validated National Benchmarks (777 mainland districts):
      - Nearest NH (First-Mile Access): straight-line 5.4 km (9 min access time)
      - Nearest Railway Station: straight-line 16.2 km | road 23.3 km | drive time 0.47 hrs (28 min)
      - Nearest Freight Terminal (GCT): straight-line 113.7 km | road 204.6 km | drive time 3.09 hrs (186 min)
      - Nearest ICD / CFS: straight-line 153.8 km | road 248.5 km | drive time 3.74 hrs (225 min)
      - Nearest Air Cargo Airport: straight-line 184.2 km | road 299.9 km | drive time 4.49 hrs (269 min)
      - Nearest MMLP: straight-line 196.9 km | road 346.2 km | drive time 5.09 hrs (305 min)
      - Nearest Expressway (Motorway): straight-line 244.1 km | road 390.7 km | drive time 5.77 hrs (346 min)
      - Nearest Major / Commercial Sea Port: straight-line 511.8 km | road 839.3 km | drive time 12.18 hrs (731 min)

### Phase E: multi-modal connectivity & dual-distance accessibility (2026-08-23)
40. **All-India village & district accessibility with road + rail infrastructure**:
    - `scripts/analyze/nearest_facility.py`: added `nh` and `expressway` spatial road layers alongside `rail_station` (8,697 IR stations), `freight_terminal` (84 GCT freight handling terminals), and all multi-modal hubs (`port`, `icd`, `mmlp`, `air_cargo`, `icp`, `iw_terminal`, `fci_depot`).
    - Regenerated all 27 village accessibility datasets (543,391 village polygons), all 36 state district summaries, and national composite `data/analysis/india_district_access_summary.csv` (817 rows, 781 districts + 36 state pop-weighted rows).
    - Enables multi-threshold feeder and catchment metrics (`nh_within_5km_pct`, `nh_within_10km_pct`, `expressway_within_25km_pct`, `rail_station_within_10km_pct`, `freight_terminal_within_25km_pct`).
    - Full deep audit suite passed: **227 checks | 216 PASS | 11 WARN | 0 FAIL**.

### Phase F: Dhule / 598 source-code correction (2026-10-19)
41. The derived "Malegaon (LGD 598)" district was a duplicate DHULE polygon
    (6,929 km², ~100% overlap with DHULE 498). Cause: the source
    sub-district layer tags Dhule's 4 talukas (Dhule 3959, Sakri 3958,
    Shirpur 3956, Sindkhede 3957) with district code 598, which is Kerala's
    Alappuzha (LGD codes run per state: Maharashtra 497-531, Kerala 588-601).
    The source has no Malegaon district — Malegaon taluka (4146) is in
    Nashik (516). Fix: `SUBDISTRICT_DISTRICT_CODE_FIXES` in
    process_panindia_boundaries corrects 598 -> 498, and
    `reconcile_districts()` now raises instead of deriving when a
    "missing" code's name already exists in the state or the code belongs
    to another state. Committed layers patched (raw source is not in the
    repo); districts 781 -> 780, Maharashtra 37 -> 36.
    Downstream: the duplicate also double-counted Dhule's ~2.04 M people in
    `district_population_estimates.csv`, which the Maharashtra state
    scaling then took out of every other Maharashtra district (~1.8% each).
    Regenerated population estimates, Maharashtra/national access
    summaries, and all Stage 4 outputs; the producer_limitations
    source-identity disclosures are now empty.

### Phase G: village-access district identity (2026-10-20, rebased 2026-11-21)
42. **Village-access outputs now carry current LGD districts.** The SoI village
    files use an older district-code scheme and legacy-font names (Gujarat
    Devbhumi Dwarka 674 vs LGD 656; Telangana 697 = Yadadri in the village file
    but Mancherial in the LGD layer; `DEVBHUMI DW>RKA`, `DEVBHUMI DWARKAl`).
    `nearest_facility.assign_current_districts()` assigns each village's
    representative point to the same-state polygon of
    `india_districts_lgd.parquet` containing it (EPSG:4326 `within`).
    Multi-polygon hits (sliver overlaps of the simplified layer) resolve by largest village-polygon
    overlap, then original over subdistrict-derived polygon, then the file's
    own code, then lowest code. 134 points (coastal generalisation; 13 border
    villages whose point lies metres into a neighbouring state) fall in no
    same-state polygon and take the nearest one (`district_assignment=nearest`).
    `source_district` / `source_district_code` keep the SoI values.
    - Summaries group by (district, district_code): 780 district rows + 36
      `__STATE__`; population joins exactly on (state, district_code) (name
      only for the 3 null-code districts). The old fuzzy name join had
      mis-weighted 12 states (e.g. West Bengal -7.4 M, Tamil Nadu -6.4 M);
      every state row's population now equals the estimates file's total.
    - `india_district_access_summary.parquet` is written with the CSV;
      `india_subdistrict_access.csv` gains `district_code` (same assignment).
    - `plot_villages.load_district_villages_gdf` aligns access rows to geometry
      by row order (village_code is not unique within states) and accepts the
      current or the source district name; it is in the producer code closure,
      so the Stage 4 producers were regenerated (run `linux-2026-11-21-run1`,
      on top of the Phase F Dhule fix).
    - `make_readme_figures.py` (README maps) now joins the access summary on
      (state, district_code) like the travel table; its fuzzy village-name
      grouping workaround is gone.
    - Audit: `audit_access_districts()` re-checks point-in-polygon for all
      621,105 rows, one summary row per district, parquet == CSV, subdistrict
      districts. Haryana reproducibility check now aligns by row order.
    - Residual: the LGD layer still has 4 legacy names (`B\dar`,
      `DEHRAD@N`, `BIRBH@M`, `SOUTH 24PARGANAS`); fixing them changes pinned
      producer inputs.

### Phase H: geodesic village distances (2026-11-21)
43. A comparison with saketlab/bharatviz exposed that EPSG:7755 (Lambert
    conformal, standard parallels 12.47°/35.17°N) is not distance- or
    area-preserving: point scale is 0.980 at 24°N and ~1.03 at 6.7°N, so
    7755 areas sum India to 3.179 M km² vs 3.270 M km² geodesic, and
    distances were ~2% short across central/north India.
    `nearest_facility.nearest_geodesic()` keeps 7755 only to collect
    candidates (everything within 1.06× the projected nearest distance) and
    picks the smallest WGS84 geodesic distance (pyproj.Geod); for lines the
    closest point is found in 7755 and measured geodesically. Matches a
    brute-force geodesic search exactly on samples at 8–28°N. Used by
    nearest_facility.py and subdistrict_access.py; all 36 states regenerated
    (~4 min). Rule: never report km or km² measured in EPSG:7755; use
    pyproj.Geod (distances/lengths) or an equal-area CRS such as ESRI:102028
    (areas). The Stage 4 / routing side followed in Phase I (area shares)
    and Phase K (highway graph).

### Phase I: official LGD district codes (2026-11-21)
44. While importing NWDP village files (which carry real LGD codes) we found
    the boundary layer's `district_code` was mostly NOT the LGD code: the
    ABDB DIST_LGD column holds the Census 2011 code for 635 older districts
    and its own numbering for 142 newer ones (only 10 real LGD codes). The
    LGD web service is public and answers POST requests:
    `POST https://lgdirectory.gov.in/webservices/lgdws/districtList` with
    form field `stateCode` (the download page itself is CAPTCHA-protected;
    do not script it). `scripts/fetch/fetch_lgd_directory.py` snapshots all
    790 districts to `data/administrative/lgd_districts.csv`;
    `scripts/clean/apply_lgd_codes.py` maps the 780 polygons (Census code ->
    exact name -> close name -> MANUAL) and re-keys the district and
    sub-district layers in place (GeoJSON edited property-by-property so the
    geometry text is untouched), keeping `abdb_district_code` and adding
    `census2011_code`. Idempotent. DNH&DD state code 26 -> 38.
    Consequences: the "village files use an older scheme" diagnosis in
    Phase G was backwards for new districts — the SoI village files carry
    real LGD codes for many of them (Devbhumi Dwarka 674, Yadadri 697); the
    village files' codes are still a mix of LGD, Census and a shifted
    numbering (Andhra's 2022 districts), so district identity stays spatial.
    allocate_population.py had keyed village counts by those mixed codes;
    it now counts villages by point-in-polygon and measures area in
    ESRI:102028. Rule: never treat a numeric district code as LGD without
    checking it against lgd_districts.csv; LGD codes are unique nationally,
    Census codes are not the same numbers (Karaikal is LGD 598, Alappuzha is
    Census 598). Remaining gaps vs LGD: Ladakh's 2025 districts, Delhi's
    2025 reorganisation, a few other 2025 formations (catalog notes).

### Phase J: village polygons for the 9 border/NE states (2026-11-21)
45. The maintainer downloaded SoI's "Village Boundary" files for Arunachal,
    Assam, HP, J&K, Ladakh, Manipur, Meghalaya, Mizoram and Nagaland (plus
    Puducherry, unused) from the National Water Data Portal (NWIC, Ministry
    of Jal Shakti; nwdp.nwic.gov.in — its TLS certificate was expired, so no
    scripted download) into `data/raw/nwdp_villages/vb_soi_<ab>_geojson.zip`
    (gitignored). `scripts/fetch/fetch_village_boundaries_nwdp.py`
    standardizes them to the SoI village schema (EPSG:7755 -> 4326, same
    simplify/grid-snap/make_valid pipeline via the shared `robust_prep`),
    adds `population_2011` / `households_2011`, nulls code 999999, and
    writes `<state>_soi_villages.geojson` + Parquet. 72,097 villages; their
    populations sum to the Census 2011 state totals (exact for 5 states).
    NWDP column names end in "\n" — strip them. A third-party re-host
    (bharatviz) exists but is simplified and lacks district codes; do not use
    it. Consequences: all 36 states are now at village level (658,248
    villages); allocate_population.py sums village populations per current
    district where the files carry them (`village_census`, 153 districts),
    which also fixes Leh and Srinagar. Audit expects village files for all
    36 states and checks NWDP population sums against Census.

### Phase K: geodesic highway graph (2026-11-22)
46. The NH graph's edge lengths were EPSG:7755 Euclidean norms (~2% short in
    central/north India). `graph_builder.geodesic_m(a, b)` (EPSG:7755 points ->
    WGS84 metres, thread-local Transformer) and `edge_lengths_km(coords, rows,
    cols)` (measured lower->higher vertex ID so the matrix stays bit-symmetric)
    now give every edge length; time = length / class speed. `validate_graph_
    metadata` recomputes geodesic lengths; CACHE_VERSION 6 -> 7 (the
    fingerprint's key set is pinned by producer_manifest, so do not add keys).
    `kernel.radius_candidates` collects nodes within SCALE_MARGIN (1.06) x the
    radius in projected metres and keeps those within the geodesic radius;
    `kernel.nearest_node_distance_m` does the same for highway access;
    `*_straight_km`, the oracle and the routing feeder-excess check use
    geodesic_m. **Junction bridges are still chosen by projected separation
    <= 350 m** — a geodesic threshold dropped 1,198 bridges in the north and
    disconnected real junctions (Katihar->Jogbani ICP 124 -> 277 km); bridge
    lengths are geodesic (<= 350 x SCALE_MARGIN, which the kernel's defensive
    check and the routing tier now use). Isochrone 8 km buffers stay
    projected (error below the 500 m simplification). Stage 4 regenerated
    (`linux-2026-11-22-run2`): median +1.85% on road km / drive time.
    Tests: fixtures now build geodesic edge lengths; tests whose synthetic
    coordinates sit near the EPSG:7755 false origin (~14S, where scale is
    ~1.2) and that check arithmetic/ties use the `planar` fixture in
    tests/conftest.py; metric behaviour is tested on Indian coordinates.

### Phase L: audit batches A and B (2026-11-22)
47. Ported the November audit fixes from the `veukfs` review branch (forked
    at PR #8, so every commit was adapted to the LGD codes, geodesic metrics
    and NWDP villages of #9-#13). Batch A (#15) touched no Stage 4 closure
    file; batch B (this phase) did and regenerated Stage 4
    (`linux-2026-11-22-run3`) plus the village access tables. Lessons:
    - GCT matching must check the row's state polygon: nationwide name and
      hub-file fallbacks put five terminals in other states and Wadi at the
      wrong Wadi. The PIB annexure gives some locations under their railway
      division's state (Lajkura, Nipania, Samba); `state` is the place's own.
    - Live API and batch producers must share joins
      (`producer_io.district_population`); the API's code-only population
      map silently dropped the 4 uncoded districts.
    - Standalone producer CLIs refuse the manifest directory; regenerate
      `data/analysis/` only through `stage4_generate`.
    - Do not run a script with `--help` to test it unless it has argparse:
      `apply_lgd_codes.py` has none and rewrote its outputs (idempotently).
    - The parquet LFS rule is gone; parquet commits as plain binary.
    Still open from the proposals: Census sub-district tables, ICP and station
    coordinate fixes, DFC alignments, freight-table re-sourcing.

### Phase M: audit batch C — names and locations (2026-11-22)
48. Decision items 36, 38, 39, 42, 44, 45, 53, 59, 60 (Stage 4 run
    `linux-2026-11-22-run4`). New scripts: `scripts/clean/patch_boundary_names.py`
    (applies `fix_mojibake`'s @/backslash decoding to the committed layers),
    `assign_station_states.py` (station state from polygons, `source_state`
    kept, review lists in `docs/review/`), `refresh_version_manifest.py`. Hub
    fixes used Nominatim town/station nodes checked inside the state polygon;
    unverifiable points are blanked and marked "coordinate pending" (the
    audit requires that note). Rules:
    - A hub or terminal point must lie in its own state (audit, 5 km coastal
      tolerance); border posts must be on the Indian side.
    - (Superseded in Phase O: a properties-only rewrite of the village files
      costs ~20 MB of history, not the full file size.)
    Still open after this phase: see Phase N.

### Phase N: audit batch D — API consistency and last locations (2026-11-22)
49. Decision items 5, 6, 7, 21, 22, 24, 25, 29 (Stage 4 run
    `linux-2026-11-22-run5`) plus the five pending GCTs and two ICPs. Rules:
    - `server/__init__.py` stays empty: anything it imports joins the Stage 4
      closure (the app, routers and plot_villages left it in this batch).
    - Canonical labels: states via `standardize.clean_state_name` (LGD
      spelling, lower-case "and"); major ports are the `ports.csv` names, with
      request aliases in `standardize.PORT_NAME_ALIASES`. Never compare
      against a title-cased literal ("Andaman And Nicobar Islands").
    - All REST errors are `{"detail": {"status", "code", "message"}}`
      (`server/services/error_contract.py`; handlers in `server/app.py`).
    - Village maps go through `plot_villages.render_village_map` only.
    - Areas served by the API are measured in ESRI:102028
      (`server/dependencies.district_attributes`).
    Still open: Census sub-district tables (#10), DFC alignments,
    freight-table re-sourcing, the 6 greenfield GCT sites.

### Phase O: village file attribute schema (2026-11-22)
50. Audit item 14, decided after a measured scratch-clone benchmark (another
    agent, on main 70f5a0e): `scripts/clean/normalize_village_properties.py`
    gives all 36 village files one schema - `state` = LGD spelling on every
    row (Chandigarh had no column, 14 Maharashtra rows were null, Delhi had
    'DELHI\r\n', spellings differed per file), the four code columns as text
    (Goa district_code, Tripura state_code and MP sub_district_code were
    integers), and whitespace collapsed in every text value. 26 files changed.
    Rules:
    - Edit village GeoJSON properties only: the files round-trip
      byte-identically through `json.dumps(separators=(",", ":"))`, so the
      geometry text stays identical and git delta-compresses the rewrite
      (benchmark: +21 MB history for all 36 files incl. Parquet twins).
      Never rewrite the geometry (dropping Z = 0.0 measured +152 MB).
    - Regenerate a Parquet twin with gpd.read_file -> to_parquet (snappy) and
      check its geometry WKB is unchanged (the script refuses otherwise).
    - pandas 3 reads GeoJSON text as StringDtype, not object: a check that
      filters `dtype == object` silently skips every column. Use
      `pd.api.types.is_string_dtype(s) or s.dtype == object`.
    - Code must give the same result on pandas 2 and 3 (requirements allow
      >=2.0): use `.astype("string")`, never `.astype(str)`, on columns that
      can be missing (pandas 2 writes 'nan'); read the village access CSVs
      with `village_access_io.read_village_access_csv` (default read_csv
      drops the leading zeros of all-digit village codes, returns them as floats where blanks occur, and turns 'NA'/
      'null' into missing).
    - "Not available" markers (NA, Null, <Null>, Not available) are stored
      as null in the village files; the audit fails on any that return.
    The village access tables and Stage 4 are unaffected (they do not read
    `state`; codes go through `pd.to_numeric`/`clean_text`).

### Phase P: real OSM DFC alignments and verified freight tables (2026-11-23)
51. Replaced schematic DFC polylines (`data/rail/dfc_network.geojson` + `.parquet`)
    with surveyed OpenStreetMap alignments fetched via the OSM REST relation API
    (`12145132` WDFC 1,460.0 km, `11154478` EDFC 1,256.6 km + 43.3 km Dadri–Khurja
    link; ODbL, `quality_status: verified`). Re-sourced `data/freight/` from
    Economic Survey Statistical Appendix Tables 1.27A & 1.28 (`indiabudget.gov.in`)
    and MoPSW/IPA Basic Port Statistics (`rail_freight_annual.csv` 66 series FY20–FY25
    excl. KRCL, `port_throughput_annual.csv` 65 series FY20–FY24,
    `road_indicators_annual.csv` 11 series), removing the unverified zone rows and
    wrong PIB PRIDs (`2016942`/`2017001`). All commodity and port parts reconcile to
    national totals (<0.05%); `audit_all.py` now enforces freight reconciliation as
    `FAIL` (upgraded from `WARN`) and verifies `dfc_network.parquet` parity. Zero
    Stage 4 closure files touched. Still open: Census sub-district tables (#10),
    the station state review lists in `docs/review/` (from PR #18), the 6
    greenfield GCT sites. (Audit #14, the village properties, was done in
    Phase O.)

### Phase Q: population keys, hub columns, audit baseline (2026-11-23)
52. Decision items 10, 47, 51 (Stage 4 run `linux-2026-11-23-run6`).
    `allocate_population.py` keys every current district by
    `district_key()` (LGD code, else state + name) and every 2011 parent by
    state + name. Grouping by (state, district_code) pooled each state's
    uncoded districts, and the 2011 layer's `district_key` (name only) pooled
    10 same-name parents across states (Delhi/Sikkim East-North-South-West,
    Aurangabad, Bilaspur, ...), so Sikkim and Delhi were badly mis-allocated.
    Rules:
    - Never key a district by name alone, or by code alone where codes can
      be null: use (state, name) or `district_key()`. Both scripts now refuse
      to run if a key is duplicated.
    - Compare regenerated tables NaN-aware (`DataFrame.compare`); on pandas 3
      `.astype(str)` keeps NaN, so a string compare flags every missing cell
      as changed.
    - `audit_all.py --update-baseline` after any change of row counts; the
      baseline now covers 142 series.

### Phase R: batch F — hub codes, precision, tests, audit archive (2026-11-23)
53. Decision items 30, 31, 34, 35, 46, 52 (Stage 4 run `linux-2026-11-23-run7`);
    the audit findings and proposals now live in `docs/review/` with a
    resolution table. Rules:
    - `hub_code` is repository-assigned and never renumbered; add new rows
      with `scripts/clean/add_hub_codes_precision.py` (it gives them the next
      number). Alias-registry codes are external codes (UN/LOCODE) and are
      compared only with external code columns, never with `hub_code`.
    - `coord_precision` only from evidence; a point shared with another
      file is a copy (`city`), but the port or airport that owns it is not
      downgraded.
    - UNECE (UN/LOCODE list) and Overpass are not reachable from the cloud
      session; Nominatim is (1.2 s between requests).
    - Extracting inline logic into tested helpers is how the DNH&DD scaling
      bug surfaced; prefer that over testing only the committed output.

### Phase S: industrial nodes review, node districts (2026-11-23)
54. Audit item 49, partly. The Kakatiya Mega Textile Park row (its own
    status said "PM MITRA Node"; 2.9 km from the PM MITRA Warangal row) was
    removed from industrial_nodes.csv (21 -> 20). `assign_node_districts.py`
    sets `district` and an LGD `district_code` from the polygon containing
    each point in the four economic/agri node files (Raigarh -> RAIGAD,
    Alwar -> KOTPUTLI-BEHROR, Aurangabad -> CHHATRAPATI SAMBHAJI NAGAR, ...);
    the audit checks them. Not verifiable from the cloud session: nicdc.in
    fails certificate verification behind the proxy, and Wikipedia was not
    reachable either, so the NICDC project URLs, the corridor labels and the
    "IMC Praghurajpur / Fatehpur" row stay as they are and the catalog marks
    the file unverified. Rule: never fix a name or place without a source;
    flag it.

### Phase T: industrial nodes verification & builder/audit hardening (2026-11-24)
55. Completed audit item 49 with zero Stage 4 regeneration. In
    `data/logistics_hubs/industrial_nodes.csv` (20 rows), replaced the
    unverifiable "IMC Praghurajpur / Fatehpur" entry with **IMC Prayagraj**
    (Naini / Prayagraj, 25.37867, 81.87312 — Naini area approximation,
    PRAYAGRAJ LGD 120, 352 acres per PIB PRID 2232996), aligned Zaheerabad
    (3,245), JPMIA (1,578), Kopparthy (2,596), and Orvakal (2,621) `area_acres`
    to Cabinet-approved Phase-1 figures in PIB PRID 2232996, fixed Orvakal
    Industrial Node's corridor from `VCIC / HBIC` to official `HBIC` (PIB PRID
    2232996 S. No. 9), and replaced all 19 broken/unverified
    `nicdc.in/project/...` and `gidb.org/mbsir` URLs with HTTP-200 verified
    SPV/state portals and official PIB releases (PRIDs 2049312, 2232996,
    1684631, relid 87421), flipping `catalog.yaml` and `docs/sources.md` back
    to `verified`. Integrated `assign_node_districts.assign_file()` directly
    into `build_industrial_nodes.py` and `build_agri_logistics.py` (fixing
    `Bengaluru Rural` -> `Bengaluru (Rural)`), optimized `audit_all.py` to
    load `india_districts_lgd.parquet` once across the four node tables with
    safe invalid-coordinate handling, and added unit tests in
    `tests/test_node_districts.py`.

### Phase U: governance archive & housekeeping rulings (2026-11-24)
56. Archived `docs/adr/007-district-identity-and-population.md` and
    `docs/decision_log.md` from `veukfs` onto `main` (PR #27) and recorded the
    2026-11-24 maintainer rulings in `docs/decision_log.md`: keep UP (72.7 MB)
    and MP (52.3 MB) village GeoJSON files unsplit (under GitHub's 100 MB
    limit; avoids breaking the 1-file-per-state schema and git history bloat),
    keep `DSN` (Darsana) and `DHCA` (Dhaca Cantt.) in `railway_stations.csv`
    as international Maitree Express stations excluded from India-polygon
    checks, and prune merged remote branches.

### Phase V: Census 2011 sub-district PCA & LGD sub-district directory (2026-11-24)
57. Closed open audit item #10 (Census sub-district tables) with zero Stage 4
    regeneration by adding two official GODL-India sub-district datasets:
    - **`data/demographic/census2011_subdistrict_key_indicators.csv`** (5,988
      rows, 30 columns; `scripts/fetch/fetch_subdistrict_census2011.py`):
      downloaded directly from ORGI Census Digital Library NADA `#42559` (PCA)
      and `#42526` (Table A-01: area sq. km, inhabited/uninhabited villages,
      towns) and parsed using stdlib `zipfile` + `xml.etree.ElementTree` (zero
      extra dependencies; raw `.xlsx` cached in gitignored `data/raw/census2011/`).
      Primary key is the zero-padded composite
      `(census_state_code, census_district_code, census_subdistrict_code)`
      because 30 `"Area not under any Sub-district"` rows share code `99999`
      (`is_non_subdistrict_area=True`) and 34 distinct non-`99999` sub-district
      codes span 2–3 districts (32 × 2 + 2 × 3 = 70 rows, +36 extra;
      `5,922 + 36 + 30 = 5,988`). Worker category totals follow Census PCA convention
      (`MAIN_*_P + MARG_*_P`). Hard validation gate enforces 5,988 rows,
      unique composite key, `1,210,854,977` total population, `M+F == P`,
      `Rural+Urban == P`, literacy/worker identities, and exact `640/640`
      district sum reconciliation against `census2011_district_key_indicators.csv`
      (0 diff; 5 Nagaland/Mizoram rows have blank `area_sqkm` matching `'NA'`
      in ORGI Table A-01).
    - **`data/administrative/lgd_subdistricts.csv`** (7,112 rows, 7 columns;
      `scripts/fetch/fetch_lgd_subdistricts.py`): official snapshot from
      `lgdirectory.gov.in/webservices/lgdws/subdistrictList` across all 790
      LGD districts (788 populated; urban-only Kolkata `315` and Mumbai `482`
      have 0 sub-districts in LGD), 36 states/UTs, 7,112 unique
      `sub_district_code`s, joining `6,094/6,215` pure-numeric ABDB codes
      (`98.05%`; `6,094/6,557 = 92.94%` of all coded features once Audit Item #18
      restores the 342 alphanumeric ABDB carveouts, vs `6,427/6,557 = 98.02%`
      prior to #18).
      `5,568/7,112` rows (`78.29%`) carry a 5-digit zero-padded
      `census2011_code`, of which `5,567/5,568` (`99.98%`) join directly to
      `census2011_subdistrict_key_indicators.csv`.
    - Added validation checks for both tables in `scripts/audit/audit_all.py`
      (`audit_demographics`), added `"demographic:subdistricts": 5988` to
      `collect_counts()` and `data/audit_baseline.json`, updated `catalog.yaml`
      (46 datasets) / `docs/sources.md` / `CHANGELOG.md`, and added unit tests
      in `tests/test_subdistrict_census.py`.
    Still open: PR #18 station state review lists in `docs/review/`, the 6
    greenfield GCT sites, and Audit #50 toll-plaza OSM IDs.

### Phase W: sub-district ABDB carveout codes restored (2026-11-24)
58. Resolved Audit Item #18 with zero Stage 4 closure impact. Inspected the raw
    SoI ABDB `Sub_district Boundary.shp` and traced the 577 colliding
    sub-district code rows to `process_panindia_boundaries.py` truncating
    `SUBDIS_LGD` with `str.extract(r"^(\d+)")` and casting to `Int64`, which
    stripped `N001`–`N009` suffixes off 342 carveout sub-districts (341
    matching `^\d+N\d+$` plus raw typo `07314NOO1` Sathnala, Adilabad,
    Telangana). Added `normalize_sub_district_code()` in
    `scripts/clean/process_panindia_boundaries.py` (pure digits stripped of
    leading zeros, alphanumeric carveouts preserved verbatim as nullable
    `"string"`, `"NOT AVAILABLE"`/`"NEW MANDAL"`/blank -> `None`) and added
    idempotent `scripts/clean/restore_subdistrict_codes.py` to restore
    `sub_district_code` 1:1 across all 6,636 rows of
    `india_subdistricts_lgd.{gpkg,parquet}` with zero geometry or other-column
    changes: 6,557 non-null (79 null), 6,554 unique codes (up from 6,221), 342
    alphanumeric carveouts preserved, 0 within-state duplicates, and only 3
    genuine raw ABDB cross-state collisions (`3606` Bari Pattan J&K / Khirkiya
    MP, `6148` Ramkot J&K / Narwal UP, `6479` raw `"6479"` Khoie J&K / raw
    `"06479"` Keonjhar Sadar Odisha = 6 rows total). Updated
    `scripts/analyze/subdistrict_access.py` to keep `sub_district_code` as
    `"string"` (pure LF, blank `""` for nulls) and regenerated
    `data/analysis/india_subdistrict_access.csv`. Tightened
    `scripts/audit/audit_all.py` (`audit_boundaries()`) to enforce 0
    within-state duplicates, exact cross-state collision set
    `{"3606", "6148", "6479"}`, and GPKG/Parquet code parity; added
    `tests/test_subdistrict_codes.py`.

### Phase X: PR #29 — stations review, ports/airports/GCTs verification & toll-plaza refresh (2026-11-24)
59. Resolved all PR #18 station and category reviews, verified ports/airports/GCTs,
    and refreshed OSM toll plazas on `feat/pr29-stations-hubs-tolls-gcts`:
    - **Railway stations & categories**: fixed 23 station coordinates to OSM
      `railway=station`/`halt` nodes (18 from state review + 5 from category
      review; 0 left pending), renamed `ALJ` `ALAI` → `ALIGANJ`, eliminated all
      duplicate `(latitude, longitude)` pairs, excluded Bangladesh Maitree
      Express stations `DSN`/`DHCA` (`INTERNATIONAL_STATIONS`) with blank
      `state`, fixed 32 state labels in `station_categories.csv` (keeping 1
      documented `code_collision`, `TDK`), regenerated `railway_stations.parquet`,
      and finalized `docs/review/` (`railway_station_state_review.csv`,
      `station_category_state_review.csv`, `docs/review/README.md`).
    - **Ports, air cargo & GCTs**: replaced all Wikipedia URLs in `ports.csv`
      (22/22) and `air_cargo.csv` (25/25) with official URLs; filled all 10
      non-major port UN/LOCODEs (22/22 unique; updated `location_aliases.yaml`
      for Hazira `INHZA` and Dhamra `INDMQ`); relocated Visakhapatnam (`PRT-010`)
      and Gangavaram (`PRT-018`) onto OSM port features inside AP; upgraded 8
      existing ports (→ 17/22 `site`, 5 `unverified`) and 4 airports (→ 25/25
      `site`) with Overpass evidence in `docs/review/hub_site_check.csv`; and
      geocoded the final 6 greenfield GCTs (`freight_terminals.csv` now 84/84
      geocoded, 0 pending, all inside their own state).
    - **Toll plazas**: refreshed Overpass toll plazas **1,536 → 1,585** clusters
      with 12-column schema (`toll_id`, `osm_node_id`, per-row OSM `source_url`),
      added `--from-cache` to `fetch_toll_plazas.py`, regenerated
      `toll_plazas.parquet`, updated `TollPlazaItem` in `server/models/schemas.py`,
      updated `data/audit_baseline.json` (`roads:toll_plazas`: 1536 → 1585), and
      enforced all new invariants in `scripts/audit/audit_all.py`.
    - **Regenerated** (Stage 4 run `linux-2026-11-24-run8`, after merging
      #27, #28 and #30): village and sub-district access plus Stage 4. Of
      658,248 villages the nearest rail station distance changed for 2,371,
      freight terminal 27,827, port 62,677, toll plaza 23,698; 1 district
      changed its optimal freight mode.

### Phase Y: release 2.0.0 (2026-11-25)
60. After the November 2026 audit closed (#31: all 61 decision items
    resolved), version 1.1.0 -> 2.0.0 in `pyproject.toml`,
    `gisindia4logistics/__init__.py`, `server/config.py`, the plugin
    manifest, the README badge, the `docs/contracts/` examples and
    `data/version_manifest.json` (data version stays 2026.11). Major because
    of the breaking REST/SDK/MCP and schema changes listed in the CHANGELOG.
    The two code files are in the Stage 4 closure, so Stage 4 was
    regenerated (run `linux-2026-11-25-run9`). Tagged `v2.0.0`; the PyPI
    workflow is manual-only, so the tag publishes nothing. Rule: a version
    bump is a closure edit; regenerate Stage 4 with it.

### Phase Z: MCP sharing improvements & Survey of India public-data ruling (2026-11-26)
61. Closed the Survey of India boundary-data redistribution blocker per the
    2026-11-26 maintainer ruling (`DATA_LICENSE.md`, `docs/legal_compliance.md`,
    `docs/decision_log.md`, `docs/sources.md`, `catalog.yaml`, `README.md`;
    attribution, DST 2021 compliance, and indicative-boundary disclaimers kept)
    and implemented MCP sharing improvements 1–4:
    - Deferred heavy GIS/FastAPI imports in `mcp_server/server.py` until
      `tools/call` dispatch; negotiated `2024-11-05` / `2025-03-26` / `2025-06-18`;
      added `readOnlyHint`/`destructiveHint`/`idempotentHint`/`openWorldHint`
      annotations on all 10 tools.
    - Deferred highway graph building in `server/dependencies.py`
      (`DataStore.initialize_store(load_graph=False)` + `ensure_highway_graph()`
      on first `get_highway_snapshot()`, `/health/ready`, and `/`).
      `server/dependencies.py` is in Stage 4 `code_hashes`, so Stage 4 was
      regenerated (run `linux-2026-11-26-run10`; all seven artifacts
      byte-identical to run9, only the manifest and limitations changed).
      Measured on Linux: `initialize` 1.0-1.5 s -> 0.2 s, first scorecard
      5.6 s -> 1.3 s; the first routing call builds the graph (5.0 s).
    - Appended inline base64 `image/png` content block in `gis_plot_villages_map`
      while keeping `content[0]` JSON text backward-compatible; added portable
      cross-platform `plugins/gisindia4logistics/launch_mcp.py` in `plugin.json`.
    - Added 3 bounded read-only MCP tools: `gis_get_subdistrict_profile`,
      `gis_get_subdistrict_census`, and `gis_get_freight_statistics`, plus
      comprehensive regression tests in `tests/test_mcp_sharing_improvements.py`.

### Phase AA: release 2.1.0 — MCP over HTTP and the server image (2026-12-02)
62. `POST /mcp` (`server/routers/mcp_http.py`) serves the same tools over HTTP
    for a shared server: per-colleague Bearer tokens
    (`GIS4LOGISTICS_MCP_API_KEYS`), fail-fast with `..._REQUIRE_AUTH`, Origin
    check, 256 KiB body cap, per-token rate limit, `..._MCP_ONLY`, and
    `GIS4LOGISTICS_WARM_START`. Over HTTP a village map is rendered in a temp
    directory and returned only as an inline PNG; `render_village_map` holds a
    lock (pyplot is not thread-safe). A failed graph build is now retried. The
    `Dockerfile` bakes in `data/` and the graph cache (649 MB compressed, ready
    in 7 s, ~615 MB RAM) and runs read-only with writes to `/tmp`; compose
    mimics Cloud Run limits. Stage 4 run `linux-2026-12-02-run11`. Rules:
    - Every deployment setting is an environment variable (`.env.example`);
      the same image runs on a laptop and on Cloud Run.
    - Cache files written via `tempfile` are 0600: `chmod a+rX` them in the
      image, or the unprivileged user rebuilds the graph at every start.
    - Never `chown -R` the baked data in a Dockerfile: it copies 1.1 GB into a
      new layer (4.2 GB image instead of 2.8 GB).
    - Cloud Run deployment and the colleague installers belong in the separate
      private repository, which pins a release tag of this one.

### Phase AB: release 2.2.0 — MCP analysis tools (2026-12-06)
63. Evaluated the 10-tool MCP server from an assistant's point of view
    (`docs/review/mcp_evaluation_2026-12.md`) and added 13 tools (23 in all):
    place search, point lookup, facility listing, state profile, district
    ranking and comparison (47 registered metrics), port options, port and
    MMLP catchments, underserved villages, toll plazas along a route,
    drive-time matrix, district choropleth and dataset info; plus server
    instructions, five resources and a state template, five prompts, tool
    titles and input-error hints. Stage 4 run `linux-2026-12-06-run12`
    (closure edits: `server/models/phase1.py` and the version). Rules:
    - Analysis for agents goes in `server/services/logistics_insights.py`
      (outside the closure); the names tools accept (metric keys, facility and
      place types) live in `server/models/insight_vocabulary.py`, which imports
      only Pydantic. `mcp_server.server` must not import pandas, geopandas,
      matplotlib, fastapi, `server.dependencies` or `mcp_server.tools` before
      `tools/call`; `server/services/__init__.py` imports the routing modules,
      so nothing the tool listing needs may live under `server/services/`.
    - `ToolInputError` and `PlaceNotFoundError` messages reach the client as
      hints: write them here, never echo submitted values (Pydantic errors are
      rendered with `include_input=False`).
    - A road figure over 3x the straight line and more than 100 km longer
      carries a `caveat`. Several are gaps in the NH graph (North Goa to
      Mormugao 546 km modelled for 22 km straight; Alappuzha and Kottayam to
      Cochin, Chengalpattu to Chennai, Nellore to Krishnapatnam, Narmada to
      Hazira); fixing them is a Stage 4 producer change (backlog).
    - Check a district code against `lgd_districts.csv` before using it in an
      example: Nagpur is LGD 484; 505 is Nagpur's Census code and East
      Godavari's LGD code.
    - A new tool also goes into the tool lists pinned in
      `tests/test_mcp_transport_regressions.py`, `test_server.py`,
      `test_mcp_http.py` and `test_mcp_sharing_improvements.py`.

### Phase AC: release 2.3.0 — highway graph gaps (2026-12-06)
64. `scripts/fetch/fill_nh_gaps.py` appends `gap_fill` rows to the NH layer from an OSM India extract
    (2026-12, download.openstreetmap.fr; Overpass mirrors and Geofabrik were unreachable from the cloud
    session, api.openstreetmap.org was): 801 NH stretches the 2026-08 snapshot lacks and 4,217 links of
    real roads joining loose ends of the graph (2,637 local within 5 km on any main road, 1,580 major
    within 30 km on motorway/trunk/primary). Graph 316,930 → 506,214 nodes, 413 → 61 pieces; long
    detours 188 → 68 districts (Stage 4 run `linux-2026-12-06-run13`, data version 2026.12).
    `audit_route_detours` fails on any long detour missing from `docs/review/nh_long_detours.csv`
    (written with full-network evidence by `scripts/audit/review_long_detours.py`). Rules:
    - `gap_fill` rows are routing-only: anything that means "a National Highway" (village distance to
      an NH, expressways, toll NH numbers, Stage 4 expressway targets, the oracle) goes through
      `standardize.national_highways_only`. Their `nh` comes only from their own OSM ref.
    - Re-run order after a new extract: `fill_nh_gaps.py` → `stage4_generate` → publish →
      `review_long_detours.py` → `audit_all.py --update-baseline` → national audit.
    - Uncovered NH-referenced ways within ~150 m of the layer are the other carriageway or a redrawn
      line (8,700 km of them); adding them blew the graph up with loose ends. Keep FAR_M.
    - Match graph nodes to OSM nodes by nearest node (12 m), not by snapping cell: the layer's 1 m
      rounding moves ~15% of nodes into the next 15 m cell. Links end on the graph's own node
      (cell centre), so they always attach.
    - Merging pieces can make a district slower: Stage 4 connects a district to the nearest node of
      each separate piece, so a cut-off piece could be reached directly before. 22 districts got
      slower (Tawang/West Kameng/Bichom up to +6 h: Bhalukpong–Bomdila is primary without an NH ref
      and has no loose end to start from). Compare run against run before publishing.
    - scipy `dijkstra` with many sources returns a dense matrix: batch sources (100) on 300k+ nodes.

### Phase AD: release 2.4.0 — NH layer from the extract, junctions, shortcuts (2026-12-06)
65. `fetch_nh_network.py` builds the NH layer from the OSM India extract (`osm_extract.py` downloads
    and caches it; pyosmium in requirements, not in the server image): NH and National Expressway refs
    (`NE4`), motorway to tertiary, foreign ways dropped, simplified keeping shared junction nodes.
    `fill_nh_gaps.py` adds corridor shortcuts, repeated until a pass adds nothing (district points and hubs <= 150 km apart, graph
    > 2x the motorway-secondary road route and >= 30 km longer) and prunes dead-end additions. Stage 4
    run `linux-2026-12-06-run14`; village and sub-district access regenerated. Rules:
    - The 2026-08 Overpass box query took ~19,900 km of Nepal's highways (Nepal numbers them NH01-NH80).
      Any layer from a bbox or an extract polygon must go through `fetch_nh_network.foreign_mask`.
    - OSM tags National Expressways `NE-x`; `nh_from_ref` returns them as `NE4`. Unnamed motorway rows
      are labelled `NE4` (an NE route) or `NE 752D` (an NH number), identically in Stage 4, the oracle
      and the detour review.
    - Simplify roads only between shared OSM nodes (`fill_nh_gaps.keep_junctions`): the graph joins
      lines at shared vertices, and plain simplification drops mid-line junctions. The fill rebuilds
      the NH rows from their OSM ways first, so a rerun does not depend on the file's previous state.
    - Stage 4 takes the nearest node of each network piece: any added road that dead-ends (or a group
      of added roads meeting the NH rows at one node) near a district point or hub drags routes along
      it. `prune_spurs` removes both; compare Stage 4 run against run for slowed districts.
    - Shortcut thresholds were measured (`--shortcut-report`): 1.3x added ~70,600 km, 1.5x ~45,000 km;
      2x keeps the clear detours. The shortcut search runs on 4 processes (fork).
    - Run order: `fetch_nh_network.py` → `fill_nh_gaps.py` → `nearest_facility.py --all` →
      `subdistrict_access.py` → `stage4_generate` → publish → `review_long_detours.py` →
      `audit_all.py --update-baseline` → national audit.

### Phase AE: release 2.5.0 — GHCR image, MCP tool-selection eval (2026-12-07)
66. `.github/workflows/release-container.yml` builds the server image for a `v*` tag, runs
    `smoke_mcp_http.py` against it (read-only root filesystem) and pushes
    `ghcr.io/subhams07/gisindia4logistics`. `scripts/audit/eval_mcp_tools.py` scores tool selection
    (28 user-style questions, answered by an assistant that sees only the catalogue) and answer sizes;
    results in `docs/review/mcp_tool_eval_2026-12.md`. The fixes touched no Stage 4 closure file; the
    version bump did (Stage 4 run `linux-2026-12-07-run15`). Rules:
    - A tag push runs the workflow file of the tagged commit: tags older than the workflow (v2.2.0 to
      v2.4.0) are built by running it by hand with the tag. The first push creates a private package;
      the maintainer makes it public once. Only the highest release tag gets `latest`.
    - Every tool that takes a district name resolves it with `logistics_insights.canonical_district`
      (Census 2011 names plus `data/aliases/district_aliases.csv`). Add an alias only with a target that
      exists in `india_districts_lgd` (a test checks); a name that is already a district of the state is
      never replaced (Aurangabad, Bihar).
    - MCP tool answers are compact JSON and a route line is capped at 1,000 points over MCP; REST is
      unchanged. Keep the widest call of every tool under ~25,000 tokens (`eval_mcp_tools.py payloads`).
    - Re-run the eval after changing a tool description or schema; a failed call must carry a hint the
      assistant can act on (never "internal routing error" for a bad name).
    - History growth per data refresh, measured as a thin pack: 2.2.0 0.1 MB, 2.3.0 5.6 MB, 2.4.0 66 MB
      (36 village access CSVs, the NH GeoJSON and Parquet). A road refresh rewrites most rows of the
      village tables, so each one costs about as much again. Maintainer ruling (2026-12-07): keep
      committing them; no history rewrite (`docs/decision_log.md`).

### Phase AF: release 2.6.0 — lean server image, search aliases (2026-12-20)
67. PR #44 ("Track B", written on Windows, verified on Linux): `.dockerignore` leaves out the village
    and NH GeoJSON twins (the server reads the Parquet layers), and a multi-stage `Dockerfile` converts
    the 36 village access CSVs to zstd Parquet (`convert_village_access_parquet.py`) and drops the
    CSVs. Image 2.84 -> 1.93 GB on disk, ~667 -> ~567 MB compressed. `search_places` scores
    `district_aliases.csv` and answers a non-Latin query with an empty result and a note; the eval
    gained a held-out split. Stage 4 run `linux-2026-12-20-run16` (version only). Rules:
    - Readers of the village access tables go through `village_access_io.read_village_access`
      (Parquet when present and as new as the CSV, else the CSV); the repository keeps the CSVs.
    - Anything a build stage writes with `tempfile` is 0600: set 0644 before `os.replace`, or the
      unprivileged server user gets PermissionError (the first PR #44 image failed every village
      tool this way; the Windows checks could not see it). Run the smoke test and all tools against
      the built image on Linux before merging a Dockerfile change.
    - Keep per-request matching vectorised over cached tables: a per-district Python loop in search
      took the median from 5 to 59 ms. Check a rewrite for identical answers on many queries.

### Phase AG: release 2.6.1 — map size, README figures tied to data (2026-12-22)
68. PNGs returned inline over MCP go through `mcp_server.server._inline_png` (1,600 px, 256 colours;
    largest seen 533 KiB), because Claude Desktop reportedly rejects results over about 1 MB; saved
    files keep full size. README headline figures, the ICD maps and the social card had been stale
    since the 2.3.0 network. Stage 4 run `linux-2026-12-22-run17` (version only). Rules:
    - After any data refresh run `scripts/analyze/make_readme_figures.py` (maps and social card) and
      `tests/test_readme_figures.py`, which fails on a README figure that no longer matches the data.
      The social card is uploaded to GitHub by hand (repository settings).
    - Count National Highway rows with `standardize.national_highways_only`, never by testing
      `gap_fill` for null: it is false, not null, on real highway rows.
    - Bump versions file by file: `pyproject.toml` also holds `mapclassify>=2.6.0`.
    - The version also lives in `CITATION.cff`; the test checks it.

### Phase AH: release 3.0.0 — simplification (2026-12-24)
69. An evaluation of the project asked what could go. Results:
    - Village polygons only as GeoParquet (zstd): 175 -> 84 MB, no GeoJSON twins (`scripts/clean/village_files.py`).
    - One service layer (`server/services/`) under REST, SDK, CLI and MCP, checked by replaying 428 REST requests and
      346 SDK/MCP calls against the old code; one highway route operation per interface (it carries the toll
      estimate), so 23 MCP tools became 22.
    - The data pipeline no longer imports the server, and the version is written once
      (`gisindia4logistics/__init__.py`), so a version bump or a server edit no longer needs a Stage 4 rerun.
    - Stage 4 verification: about 4,700 lines of code and 8,400 of tests, guarding seven output files, became about
      1,900 and 420. One result per rule instead of one per row; the limitations moved from a second file into
      `producer_manifest.json`. A test corrupts the outputs in 30 ways, and each must fail a named check. Recomputing
      24 districts and all catchments takes one minute because hubs are snapped once per network piece instead of
      once per district and hub.
    - `AGENTS.md` is ordered by topic; this log was split from it. Finished plans and handoff notes were deleted.
    Stage 4 run `linux-2026-12-24-run18`, seven outputs identical to run17.

### Phase AI: platform upgrades and their review (2026-12-28)
70. A review of the project led to a station register from OSM, an industrial estates layer, 22-port matrices, DFC
    pricing by station, land-clipped isochrones, `place` locations, REST routes for the MCP analyses and official
    population projections. A second review of that work found mistakes that all tests had passed:
    - The estates layer took every named `landuse=industrial` area over 0.05 km2: 1,415 rows, among them ordnance
      factories, dockyards, nuclear sites and single plants. It is now selected by name (318 rows), and the audit
      looks for defence names in every hub file.
    - The station rebuild dropped stations that OSM lacks or maps as areas. The register is now reconciled, and the
      build stops if a baseline code is missing.
    - Wikipedia links had been swapped for agency home pages, which name no facility. Each row was checked against a
      document; 8 have none and say so.
    - The DFC was priced to Kolkata, which the Eastern DFC does not reach, without the truck leg to the station.
    - `place` routed from the closest match; it now needs the exact name.
    - The Stage 4 audit called the producers' own functions, so it could not see their mistakes.
    The rules are in `AGENTS.md`. Stage 4 run `win-2026-12-28-run21`.

### Merge review (2026-12-29)
71. Stage 4 now writes LF-delimited CSV files and tracks the district Parquet file that DFC pricing reads.
    The previous local hashes depended on the checkout's line endings. Run `win-2026-12-29-run22` also rounds
    the final isochrones to 0.00001 degrees, repairs them and checks the written files. All 148 geometries
    match run21 after rounding. The four tables have identical values and the Parquet file is unchanged.
    Compared with the previous main branch, no route to a major port was lost or slowed by more than three
    minutes. Corrected site points for Dhamra and Karaikal add 7–13 minutes to the nearest commercial port
    in eight districts. Balasore has the largest increase, from 2.89 to 3.11 hours.
    All 8,697 baseline station codes still resolve, including 53 through their former code. A second rebuild
    from the 9,924-station register produced a byte-identical CSV. The builder now rejects lost, duplicate
    or reassigned aliases and any attempt to merge two existing stations.
    The [MCP evaluation](review/mcp_tool_eval_2026-12.md) covered 28 tuning and 23 held-out first calls.

### Phase AJ: release 3.2.0 — review of pull request #52, planning studies, atlas (2026-12-30 to 2027-01-02)
72. **The review of #52** (22-port gravity model, CO2, maps, hub optimizer, explorer) found faults that its tests had
    passed or that only showed elsewhere:
    - The manifest held the hash of `dfc_stations.csv` with the line endings of the Windows disk, so its own test
      failed on every clean checkout. Hashes are now taken of the bytes that Git stores.
    - CO2 savings were cut off at zero. No published district needs that, so nobody saw that it hid live cases.
    - A site of the user's own without a state vanished from the optimizer without a word, and the texts promised an
      optimum that exchanging one site at a time does not prove.
    - The optimizer ran one search of the network from each access point of a site, 87 s for 86 sites, longer than some MCP
      clients wait. With the site as a point of its own and one-way links to its access points, one search gives the same
      hours: 17 s. Threads did not make it reliably faster.
    - The volume of Dahej (10.3 MMT) was in no document that could be found, and was flagged, not replaced. On 2 January 2027 it
      turned up in the operator's report for 2024-25: it is the cargo of its own facility, not of the whole port.
    - Every map was framed by what it showed. For 20 ports and 4 logistics parks that gave a map of most of India without
      Ladakh, Arunachal Pradesh or the islands. The tests checked that a picture came out, not what was missing in it.
73. **Residents of today's districts.** Checking the figures of the atlas showed Ambala with 1,560 residents. The old
    method shared out 2011 districts by area and number of villages, and the audit compared only the national total,
    which was right. Two better sources were already in the repository: the 2011 sub-districts and the villages with
    residents. Published figures of 45 new districts are now 0.5% and 0.6% off, not 15% and 29%. The audit checks every
    state's total and every unchanged district.
74. **Numbers of sub-districts.** Survey of India numbers the sub-districts formed after 2011 itself. Joining LGD by the
    number alone gave some 770 of them the name of a sub-district in another state.
75. **Planning studies** (`server/services/planning/`) and the **atlas** (`docs/explorer/`) were built to the
    [requirements](roadmap/README.md); their [state](roadmap/status.md) names the test behind each. Worth remembering:
    - The published tables are the baseline of the freight study: a test reproduces all 17,072 prices.
    - Every solver was compared with a slow exhaustive search that shares no code with it.
    - A closed road needs its other carriageway and the assumed junction links beside it closed too, or the route slips
      past. The trips keep the entry points they had before, or they simply enter the network behind the closure.
    - HiGHS cannot be stopped from another thread, so it runs in a child process that can be ended.
    - Using the atlas in a real browser found what no unit test did: a legend that lay over the west coast, and a page
      that was printed before its map had loaded.
    - The villages of a district were first only a list, because thousands of outlines were believed to be too slow. That
      had never been measured: the largest district, 5,716 villages, is on the map after 3 to 5 seconds. What did slow the
      page down was asking for its size after each change, and a scrollbar that came and went and had the list laid out twice.
    - Comparing the villages on the map with the published figures showed two counts in use: the population file leaves out
      villages just outside the outline of their district, the access tables have them all.
    - Making the same files on pandas 2 and 3 and comparing the bytes found what the tests on both had passed: areas
      without a name listed as "nan", and medians such as 1541.2800000000002 that broke ties in rankings.
    - The districts of the atlas were simplified one by one, which opened 6,454 slivers between neighbours. Nobody noticed on
      a map of India; on the map of a study of one region they were in plain view. Simplified together, 22 gaps are left, and
      the source has those too.
    - "Loses service" was also said of islands that never had a road, because the class looked only at the state afterwards.
    Stage 4 run `win-2026-12-30-run26`: only `pop_2011` differs from run 23 of #52.
76. **The blind test of the 25 MCP tools** ([results](review/mcp_tool_eval_2026-12.md#the-25-tools-of-320-2026-12-31)) ended
    with 141 of 142 right answers. The older questions had been right from the start; 14 new ones, each between two tools
    that look alike, brought out what the tests had missed:
    - Asked which of three sites of the user's own is best, the optimizer answered with a depot nobody had named. The call
      was right, there was no error, and only reading the answer against the question showed it. The harness now has such
      questions, but it still counts tools and errors: somebody has to read the answers.
    - Each tool had its own way to match a name, so "Visakhapatnam" worked in one and failed in the next. Matching is now
      done once (`scripts/clean/name_words.py`).
    - Scoring two models at the same time made one map fail: two programs wrote and read the same PNG. In a test with three
      programs and 48 maps, 4 failed before and none after each map got a name of its own and is written in one step.
77. **A second review, of the finished branch** in three rounds by reviewers who had not built it, found more than 120 faults
    that 2,913 passing tests had let through. They are corrected, those in the code with a test. What they have in common:
    - *In the right state is not in the right place.* Twenty-two facilities stood up to 64 km from the place their own row
      names, and eight stations of the freight corridor up to 10 km from theirs, one of them in the next state, Attari because of one mistyped digit, and it was the nearest border post of 137
      districts. The audit had asked only for the state. It now looks the name up among villages, towns and stations.
    - *An order of precedence is a silent choice.* Sub-districts came before stations, so "Bandra" was a place in Bihar. 220 names
      were like that. Now both are named and the call is refused; only a district wins over smaller places of its name.
    - *A mean over nobody is not zero.* For hubs that no district can reach the optimizer gave 0.0 hours, the best value there is.
    - *Two sources for one number.* The gravity model held port volumes typed in by hand, and 11 of 12 major ports differed from
      the official table in this very repository: Chennai was 5.6% too high, Kamarajar 6.0%, Mumbai 3.4% too low. Five districts
      got another most likely port. A test now compares the two.
    - *Scaling hides what is lost.* One point stood for each village. That of Imphal's town area lies in a gap between two
      districts, so its residents and those of a neighbour, 89,442, were in no district, and scaling the state to its official
      total covered it up. A village now counts where most of its land lies, and the script stops before it scales if a state is
      more than 0.1% off. The fault was made on this branch and never released.
    - *Part of a word is not a name.* "Baran" chose the port of V.O. Chidambaranar, "Zira" Hazira, and the station
      Moraiya, whose code is MORA, came before a village called Mora.
    - *The baseline is what is paid today.* A network study counted the fixed cost of a warehouse that had yet to open as a cost
      of today and reported a saving where there was none. And 1.1 h + 2.2 h is more than 3.3 h in binary arithmetic: the
      cheapest path was refused, and a dearer plan was called proven.
    - *What is given is used or refused.* The cargo of a saved baseline, a time limit beside one, a state beside coordinates,
      a column that is not in the file, a part of a link: each was ignored without a word, and the answer looked right.
    - *An exact public number is not anonymous.* The summary to share left out the origin but gave the hours to each port. They
      are published for every district, so they named it, in all 776 cases. It now gives steps.
    - *Start it as users do.* `serve --env-file` read its file after the settings had been made, so none of them counted. MCP
      over stdio garbled Hindi on Windows. The 24-hour area of a logistics park was promised in four places and did not exist.
    - *A path from outside.* On Windows, `/atlas///server/share/file` made the local server open a folder on another computer.
      Nothing outside the folder of the atlas is looked at any more.
    Stage 4 run `win-2027-01-02-run30` has the corrected residents, port volumes and places. Against #52, `pop_2011` of 140 districts
    differs by more than 10%, and the most likely port of 5 and the second port of 9 are others. Because of the moved facilities
    the drive time to a border post differs in 440 districts (in 106 by more than an hour), to a logistics park in 73, to a
    container depot in 28 and to a freight terminal in 20; the price over the corridor in 34 and by rail in 3. The cheapest mode
    differs in none, and the counts of the [pilot](roadmap/pilot.md) are the same as on run 22.
78. **The last checks before the pull request.** All 3,256 tests passed on both versions of pandas, and still:
    - *A check that fails once has found something.* The browser check failed once and then passed four times alone. The page was at
      fault: a file that arrived while somebody typed a place had the fields drawn again, without the list of places under them.
      The end of a study did the same. The check now makes the file arrive at that moment, and fails without the correction.
    - *A test can hold on to what was changed on purpose.* One still wanted the text of an error in the log. The log names only the
      kind of error now, because the text can hold places and coordinates.
    - *Without Docker there is still a virtual machine.* The Linux image was built and tested on Windows with QEMU and the Windows
      Hypervisor Platform. QEMU's default processor is too old for NumPy (it needs x86-64-v2): start it with `-cpu Nehalem`.
