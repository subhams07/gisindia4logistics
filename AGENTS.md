# AGENTS.md — working rules

For AI agents and people changing this repository. Read the part you are about to touch. Each rule is here because
breaking it once cost something; the story is in [`docs/build_log.md`](docs/build_log.md), decisions with reasons are in
[`docs/decision_log.md`](docs/decision_log.md).

**What this is:** curated open GIS data on freight and logistics in India (`data/`), the scripts that build it, and a
Python SDK, CLI, REST API and MCP server that answer questions from it. Public, and `main` is what users deploy:
merge only when the maintainer says so. Development is on Linux and Windows.

## Standards that never bend

- **India's official political map** (Survey of India) is the reference for every boundary, map and sentence. Aksai Chin
  and Gilgit-Baltistan are in Ladakh; Mirpur and Muzaffarabad are districts of Jammu and Kashmir; Arunachal Pradesh is
  shown in full. Never take national or state outlines from sources that draw India differently (OSM admin boundaries,
  Natural Earth, GADM), and never describe such areas as outside India.
- **Geospatial law:** the DST Guidelines 2021 apply (`docs/legal_compliance.md`): no defence features, no DEM or gravity
  data finer than the thresholds, and an "indicative boundaries" note on every map.
- **High quality only:** a dataset is committed only after it is checked against official totals, for valid geometry and
  for plausible coordinates. Never fix a name, place or number without a source; flag it instead.
- **`catalog.yaml`** has an entry for every dataset: source, licence, vintage, quality.
- CRS EPSG:4326, `snake_case` columns, LGD codes as join keys, files under 100 MB, no Git LFS.

## Layout

| Path | What |
|---|---|
| `data/` | The datasets (README lists them). `data/analysis/` holds outputs made here |
| `scripts/fetch/` | Downloaders and builders, one per source |
| `scripts/clean/` | Standardising: `standardize.py` (names, paths, sessions), `village_files.py`, `graph_builder.py` (highway graph) |
| `scripts/analyze/` | Village access, population, Stage 4 (travel times, freight cost, port hinterlands, catchments) and the files of the atlas |
| `scripts/audit/` | `audit_all.py` (every dataset), `stage4_checks.py`, MCP smoke test and tool evaluation, browser check of the atlas |
| `server/services/` | All logic behind REST, SDK, CLI and MCP. `planning/` holds the planning studies |
| `server/routers/`, `gisindia4logistics/`, `mcp_server/` | Thin interfaces over the services |
| `docs/explorer/` | The atlas, served at `/atlas/`: plain HTML and JavaScript. Its `data/` is generated |
| `docs/` | Manual, sources, assumptions, decisions, build log, review evidence, requirements of the planning studies (`roadmap/`) |

Scripts that produce data never import `server/`; their errors are in `scripts/errors.py`. Several layers have a Parquet
twin next to the GeoJSON, GeoPackage or CSV (`scripts/clean/export_geoparquet.py`): change both, the audit compares them.
`apply_lgd_codes.py` and `fetch_lgd_directory.py` take no arguments and start at once, even with `--help`.

## Rules by topic

### Geometry and distances
- Never report km or km² measured in EPSG:7755: it is up to 2% off for distances and 3% for areas. Use
  `graph_builder.geodesic_m` or `pyproj.Geod` for lengths and ESRI:102028 for areas. EPSG:7755 is fine for finding candidates.
- After simplifying: `set_precision(1e-5)`, then `make_valid()`, then re-read the written file and check `is_valid`.
  Rounding coordinates can break a geometry that was valid in memory.
- Extract shapefiles to disk before reading them (sidecar files).

### Names and codes of places
- Use LGD codes from `data/administrative/lgd_districts.csv`. A numeric district code from anywhere else is probably not
  LGD: 505 is East Godavari in LGD and Nagpur in the Census. `abdb_district_code` and `census2011_code` are kept beside it.
- Four districts have no LGD code. Key a district by `district_key()` or (state, name): never by name alone (names
  repeat across states) and never by code alone.
- Current districts (780) and Census 2011 districts (640) are different layers. Do not mix them.
- State names go through `standardize.clean_state_name`; major ports are named as in `ports.csv`
  (`standardize.PORT_NAME_ALIASES` for what users type). Never compare with a title-cased literal.
- In the services, resolve a district name with `logistics_insights.canonical_district`. Add an alias only for a district
  that exists, never for a name that is already a district of that state.
- `sub_district_code` is text: 342 codes end in `N001` and the like. Village codes are text and repeat within a state.
- Survey of India numbers the sub-districts formed after 2011 itself: the same number in LGD usually belongs to another
  state's sub-district. Join LGD by this number only where state and place agree too.

### Residents
- `allocate_population.py` takes a district's residents from the Census, its 2011 sub-districts or its villages, and shares
  out by land only what is left. Never share out by area or number of villages what has been counted.
- A village counts in the district of its own state that holds most of its land (`districts_of`), not by one point: that of Imphal's
  town area lies in a gap between two districts. Check every state's total before it is scaled, not only after: scaling hides lost
  villages, so the script stops where a state is more than 0.1% off.
- Nazul, Mirpur and Muzaffarabad have 0 residents. The first is the bed of the Yamuna; the 2011 Census did not count in the others.
- After a change: `build_population_projections.py`, `nearest_facility.py --all --summaries-only`, then Stage 4.

### Village files
- One GeoParquet file per state in `data/administrative/villages_parquet/`; `village_files.py` finds, reads and writes them
  (zstd, attribution in the file metadata). To change attributes, keep the geometry bytes.
- Access tables (`*_village_access.csv`) are in village-file order and carry the current district; join them by row, not
  by code. Read them with `village_access_io.read_village_access` (Parquet in the server image, CSV in the repository):
  a plain `read_csv` drops leading zeros and turns the village "NA" into missing.
- "Not available" markers (NA, Null, Not available) are stored as null.
- Count villages in the access tables. The column `villages` of the population file leaves out those just outside the outline of a district, such as islets.

### Hubs, stations and terminals
- A point must lie inside its own state's polygon (5 km tolerance on the coast), border posts on the Indian side. If it
  cannot be verified, blank it and write "coordinate pending".
- For a verified hub site, the code, name and coordinates must match `docs/review/hub_site_check.csv`. Record the evidence for a move.
- Other points must lie near the place their own row names. The audit allows 10 km, and `scripts/audit/hub_places.py` lists the exceptions
  with reasons. Attari's check post was in the right state, 55 km off, and so the nearest border post of 137 districts.
- `hub_code` is ours and is never renumbered; `add_hub_codes_precision.py` gives new rows the next number. UN/LOCODEs
  are external codes in their own column.
- Railway stations are reconciled, never replaced: a rebuild may move or recode a station but not drop one
  (`build_osm_rail_stations.py` stops if it would). Read OSM nodes, ways and relations: Varanasi, Madurai and
  Coimbatore are mapped as areas. A share of joined codes does not show which stations are missing.
- `source_url` must be a document that names the facility. An agency's home page is not a source: keep the old link
  and record the row in `docs/review/hub_source_check.csv`.
- Industrial estates are kept by name, never by size: `landuse=industrial` also covers plants, dockyards and nuclear
  sites. `DEFENCE_PATTERN` in `build_industrial_estates.py` applies to every hub file.
- `coord_precision` only from evidence, `unverified` otherwise. `DSN` and `DHCA` are in Bangladesh on purpose.
- Railway divisions cross state borders: a terminal's state is where it stands.
- `data/rail/terminal_evidence.csv` only grows: a correction is a new row that names the one it replaces (`replaces`), and an ID
  is never used again. That a terminal was commissioned says nothing about its cargo, access or destinations.

### Roads and the highway graph
- `gap_fill` rows are for routing only. Anything that means "National Highway" goes through
  `standardize.national_highways_only`. Real rows have no value in `gap_fill` (in the Parquet file the others have 1.0), so `~` fails on it.
- Any layer cut from an OSM box or extract goes through `fetch_nh_network.foreign_mask`: Nepal numbers its highways NH01
  to NH80.
- OSM tags National Expressways `NE-4`; we write `NE4`. Unnamed motorway rows are labelled the same way everywhere.
- Simplify roads only between shared OSM nodes (`fill_nh_gaps.keep_junctions`); the graph joins lines at shared vertices.
- A district or hub connects to its four nearest nodes of each separate network piece; the fastest total wins. An added road that dead-ends near one
  drags routes along it, and joining two pieces can make a district slower, so compare runs before publishing.
- scipy's `dijkstra` returns one dense row per source: send sources in batches.
- Junction bridges (up to 350 m) are chosen by projected distance; a geodesic threshold disconnects real junctions.
- Measured settings that look arbitrary but are not: `FAR_M` (150 m), 12 m node matching, 2x shortcut rule. See Phases
  AC and AD in the build log before changing them.

### Stage 4 (the seven outputs in `producer_manifest.json`)
- They are one set, made by one run. `producer_manifest.json` holds the hashes of outputs, inputs and code. An edit to an
  input or to a file under `code_hashes` makes a test fail until Stage 4 is rerun; server edits and version bumps do not.
- Do not edit those files while a run is going: it stops at the end with an error.
- Text files are hashed as Git stores them (`sha256_as_committed`). Run `tests/test_stage4.py` on a clean checkout too:
  the copy that made the run can hide a difference.
- Producers run on their own write to `outputs/`. Only `stage4_publication` writes to `data/analysis/`.
- The live API and the producers share joins and formulas (`producer_io`, `freight_cost_core`, `port_hinterland_model`).

### Maps
- A frame with more than 60% of India's width or height shows all of India (`INDIA_VIEW` in `plot_logistics_maps.py`, `part` in
  the atlas's `map.js`), or it leaves out Ladakh or the north-east. On such a map only the upper right corner is free for a legend.
- Simplify neighbouring districts together (`_outlines` in `export_explorer_data.py`, Shapely 2.2 or newer). One by one they leave gaps.
- Save a picture with `plot_villages.write_whole`, under a name that says all its settings (`_own_name`): two programs may draw at once.

### Services and interfaces
- Put logic in `server/services/`; a router, SDK method, CLI command or MCP tool only translates arguments and errors.
- REST errors are `{"detail": {"status", "code", "message"}}`, produced by `server/error_handlers.py`. A test app needs
  `install_error_handlers(app)`.
- Village maps go through `plot_villages.render_village_map` (it holds a lock; pyplot is not thread-safe).
- Keep matching in search vectorised; a Python loop over districts made it ten times slower.

### Planning studies
- The highway graph in memory is shared: a scenario changes a copy (`graph_edit.py`), never the graph.
- The baseline is the published result or the recorded plan. What is missing is named, never filled with zero. Only a check
  of every combination or a proof from the solver may be called "best".
- Studies hold private rates and shipments. Errors name file, line and field, never the value; nothing is logged or
  kept; a new field stays private until `brief.permitted` lists it. An exact figure from a published table is not anonymous:
  the cost to a port names the district, so a shared summary gives steps, and all changed cases in one line.
- They are not MCP tools, and `GIS4LOGISTICS_PLANNING_API` admits only this computer by default.
- The solver runs in a child process, because HiGHS cannot be stopped from a thread.

### Atlas
- No packages, and no request to any other server. `core.js` calculates, `map.js` draws, `app.js` has the pages and
  `plan.js` the studies.
- Names and wording of the measures come from `scripts/analyze/district_metrics.py`, which the server uses too.
- After a change: `node --test tests/atlas_core.test.js`, then `gisindia4logistics serve --port 8000` and
  `node scripts/audit/atlas_browser_check.mjs http://127.0.0.1:8000`. Look at the pictures too (`--out`).

### MCP server
- `mcp_server.server` must start without pandas, geopandas, matplotlib, fastapi or the data. What the tool list needs is
  in `server/models/insight_vocabulary.py`, which imports only Pydantic.
- A `place` location resolves only an exact name, alias, former name or code. Anything else is an error with candidates:
  the closest match can be a different town.
- Messages of `ToolInputError` and `PlaceNotFoundError` reach the client: say what to do, never repeat the input back.
- A road distance over 3x the straight line and more than 100 km longer carries a `caveat`.
- Keep answers under about 25,000 tokens (`eval_mcp_tools.py payloads`) and inline PNGs under 1 MB (`_inline_png`):
  some clients reject more.
- A name people type is matched in the services (`scripts/clean/name_words.py`, whole words in any order; districts in
  `canonical_district`, where punctuation and the word "district" do not count), never in one tool alone:
  "Visakhapatnam" once worked over MCP and failed over REST and on the map. Never by part of a word: "Baran" gave the port of
  V.O. Chidambaranar. For a railway station or freight terminal use the full set of words or its code;
  only "Junction", "Jn" and "Railway Station" do not count ("Srinagar" is two stations).
  Two places with one name are an error with both as candidates.
- After changing a tool's name, description or schema, rerun the tool-selection evaluation
  (`docs/review/mcp_tool_eval_2026-12.md`) and update the tool lists in the tests, the README, the manual and the
  plugin skill.

### Docker image
- Settings are environment variables (`.env.example`); one image serves laptops and Cloud Run. It runs read-only as an
  unprivileged user: files made with `tempfile` are 0600, so make them readable. Never `chown -R` the data (it doubles
  the image).
- Test a Dockerfile change on Linux with the built image: `smoke_mcp_http.py`, then every tool.
- Cloud Run deployment and installers for colleagues are in a separate private repository that pins a release tag.

### pandas
- Results must be the same on pandas 2 and 3. Use `.astype("string")` where values can be missing; never `.astype(str)`.
  Text columns are not `object` on pandas 3: use `pd.api.types.is_string_dtype`.
- Compare tables so that missing equals missing.
- Round what a mean or median leaves behind (1541.2800000000002) before it is written: it breaks ties, and pandas 2 and 3
  read it differently. To check both versions, make the files with each and compare the bytes.

### Outside sources
- Overpass refuses requests without a User-Agent: use `standardize.http_session()` and retry. Nominatim: one request per
  1.2 seconds.
- Survey of India's portal breaks off large downloads; the fetcher accepts zips placed by hand in `data/raw/soi_villages/`.
- LGD codes come from its public web service (`fetch_lgd_directory.py`). Its download page has a CAPTCHA: do not script it.
- The National Water Data Portal's certificate had expired, so its files are downloaded by hand.

## Procedures

**After any data change**
1. `python scripts/audit/audit_all.py` must end with 0 FAIL. Add `--update-baseline` first if row counts changed on purpose.
2. `python scripts/clean/refresh_version_manifest.py --data-version <year.month>`, and check that `catalog.yaml` still parses (quote values with colons).
3. `python scripts/analyze/export_explorer_data.py` if districts, facilities, stations, estates, the terminal register or
   Stage 4 changed; `tests/test_explorer.py` compares the atlas with the services.
4. `python scripts/analyze/make_readme_figures.py` if numbers or maps changed; `tests/test_readme_figures.py` compares the
   README with the data. The GitHub social preview is uploaded by hand.

**Stage 4** (about 25 minutes)
```bash
python -m scripts.analyze.stage4_generate --source-root data --stage-root <empty dir> --cache-root <dir> --run-id <os-date-runN>
python -m scripts.analyze.stage4_publication <stage>/analysis --compare-only   # read which districts got slower
python -m scripts.analyze.stage4_publication <stage>/analysis                  # audits the run, then publishes it
```

**New road extract:** `fetch_nh_network.py` → `fill_nh_gaps.py` → `nearest_facility.py --all` → `subdistrict_access.py` →
Stage 4 → `review_long_detours.py` → the steps after a data change. It adds about 65 MB to the git history, which the
maintainer has accepted: regenerated data is committed, and history is not rewritten.

**Release**
1. Set the version in `gisindia4logistics/__init__.py` (the only place) and write the CHANGELOG section.
2. Tests, full audit (commit `docs/audit_report.md`), image build with smoke test.
3. After the maintainer merges, they tag `v<version>`. The tag builds the container image; nothing goes to PyPI.
4. Point the deployment repository at the new tag.

## Known gaps

- 693 rail stations that OSM lacks are 2016 DataMeet rows (some may be closed); freight terminals are the 2023 list; ICD, ICP and FCI points are often city-level.
- Newer than our boundaries: Ladakh's 2025 districts, Delhi's 2025 reorganisation and a few others (see `catalog.yaml`).
- Village access is straight-line. Routing covers National Highways plus selected links, not most state roads; long
  detours are listed with reasons in `docs/review/nh_long_detours.csv`.
- Dahej in the gravity model covers the APSEZ facility alone (10.3 MMT in 2024–25). Use the wider port total only as a separate scenario (`docs/model_assumptions.md`, section 4).
- The documents used name 45 of the 150 cargo terminals commissioned by September 2026, and none covers cargo, access and
  destinations: every rail and DFC offer in a freight study says "verify service".
- A sub-district that was divided after 2011 counts its residents where the old one lies.
- 442 "villages" in the north-east and the Himalaya are areas for which Survey of India has none. Their name says "Data Partially Available" or
  "Data Not Available", and they count in every share; only the atlas names them for what they are.
- In the 2011 district layer, "Imphal West" is the Jiribam area and "Imphal East" the whole Imphal valley (DataMeet's error).
- `ci.yml` runs the tests and the fast audit on pull requests, if GitHub Actions is available to the account. The full
  audit still runs locally.

## Ideas

- Catchment maps; GeoPackage bundles per state for QGIS users; a Zenodo DOI.
