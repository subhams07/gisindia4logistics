# Changelog

All notable code, API, data-schema, and documentation changes will be recorded here. The project follows [Semantic Versioning](https://semver.org/) for code interfaces; dataset vintages are versioned separately.

## [3.2.0] - 2027-01-02

Planning release: studies that compare choices, an atlas in the browser, a gravity model of all 22 commercial ports, CO2, maps and a hub optimizer (PR #52), and the corrections its review led to.

Stage 4 run `win-2027-01-02-run30`. The cheapest mode of every district is the same as in PR #52. Three corrections change other figures:
- the residents of districts;
- the official port volumes, which change the shares of the gravity model and the most likely port of five districts;
- facilities and corridor stations that stood in the wrong place or have no confirmed one. They change the drive time to the nearest border post (440 districts), logistics park (73), container depot (28) and freight terminal (20), the corridor price of 34 districts by at most INR 52 a tonne and the rail price of three by at most INR 132.

Data version stays `2026.12`. The Linux image was built and tested in a virtual machine, read-only and with 2 GB of memory like on Cloud Run: smoke test, all 25 MCP tools and the atlas. It is 480 MB to download.

### Planning safeguards
- Saved folders include a manifest. Overwriting requires the original files to be intact, with no extra files. Choose a new folder for older exports.
- User-entered coordinates stay out of shared routing caches. Warehouse comparisons account for missing travel times even when the same customers are already covered.
- Network studies reject duplicate port registrations and overlapping transfer handling charges. The 20,000 limit applies to eligible combinations. Larger exclusion lists retain counts by shipment and rule. A zero-cost baseline shows only the absolute cost change.
- Savings rankings, comparisons, state profiles and atlas downloads flag unconfirmed stations when DFC is cheapest.
- Freight simulations return `dfc_station_warnings`. The atlas and freight studies identify prices that depend on unconfirmed stations. Published prices are unchanged.

### Added
- **Planning studies** on your own computer, over the SDK, CLI (`gisindia4logistics plan`), REST (`/api/v1/planning`) and as forms in the atlas. Each compares a baseline with up to five changed cases, names what is not known, and can be saved, printed, shared without private data, opened again and rerun ([manual](docs/USER_MANUAL.md#46-planning-studies)):
  - **freight**: every selected port with road, rail and DFC, ranked; the published prices are the baseline;
  - **warehouses**: the best one to three of up to 20 sites for up to 200 customers, by checking every combination;
  - **resilience**: a closed port, warehouse or road, a slower road, a new terminal or a new expressway;
  - **network**: a month of shipments with capacities and fixed costs, solved exactly or with a stated gap.
- **Atlas** at `/atlas/` (`gisindia4logistics serve`): districts, comparison, industrial estates, villages, reach and routes, port choice, hub sites, studies and sources, each with a table beside the map. A list of places becomes the sites or the demand of a warehouse study at the press of a button, and the result of a study comes with a map of each case. It loads nothing from other servers and works with the keyboard, on a phone, in print and in light or dark. `scripts/audit/atlas_browser_check.mjs` tests it in a real browser.
- **Freight terminal register**: 127 Gati Shakti Cargo Terminals with permanent IDs and 153 dated statements from public documents (`data/rail/terminal_facilities.csv`, `terminal_evidence.csv`). 45 of the 150 terminals commissioned by September 2026 are named in them; none of the documents covers cargo, access and destination. The place search finds every terminal by its ID (`GCT-0001`); routes and studies take it as the `code` of a `freight_terminal` if the terminal has a coordinate (84 have).
- Setting `GIS4LOGISTICS_PLANNING_API` (`local`, `on`, `off`): who may send planning studies. Default: only this computer.
- **22-port commercial gravity model** (`scope="commercial"`, now the default in Stage 4, REST, SDK and MCP; `scope="major"` keeps the 12 major ports).
- **Freight CO2 emissions** (`road_co2_g_per_tkm=101.0` and `rail_co2_g_per_tkm=11.5` from NITI Aayog & RMI, June 2021; `dfc_co2_g_per_tkm=9.5` is an assumption of this project): 5 new columns in `district_freight_modal_split.csv`, live emission outputs & overrides on REST, SDK (`calculate_freight_cost`, `calculate_od_freight_cost`), and MCP (`gis_calculate_intermodal_freight_cost`).
- **Hub optimizer** (`server/services/hub_optimizer.py`, greedy start and Teitz-Bart swaps on the highway graph; a good set, not a proven best one): REST `POST /api/v1/simulate/hub-locations`, SDK `optimize_hub_locations`, CLI `optimize-hubs`, MCP `gis_optimize_hub_locations` (compact payload, `include_assignments=False`).
- **Static cartographic PNG renderers** (`scripts/analyze/plot_logistics_maps.py`): route map (with OSM toll plazas and DFC overlays + SoI India inset), port/MMLP drive-time isochrone map, live Huff port hinterland catchment map, and hub-network assignment map. Wired as REST `POST /api/v1/insights/maps/route` and `POST /api/v1/insights/maps/catchment`, SDK `plot_route_map` / `plot_catchment_map`, CLI `plot-route` / `plot-catchment`, and MCP `gis_plot_route_map` / `gis_plot_catchment_map` (25 MCP tools total, inline PNG `< 1 MB`).
- The server image contains the atlas, at `/atlas/`. Only its own files are copied and served, so a study saved beside them stays private. With `GIS4LOGISTICS_MCP_ONLY=true` it is switched off like the rest.

### Changed
- **Residents of today's districts are counted from smaller Census units.** The old figures shared out 2011 districts by area and number of villages and could be far off. Now the districts of nine states are the sum of their villages (153); elsewhere a district that did not change has its Census figure (408), the others the sum of their 2011 sub-districts (205), and 14 are still shared out by land. The total is exactly the Census total, 1,210,854,977 (before, 3 short), and so is every state's. 140 districts change by more than 10%: Chennai 4.80 to 7.36 million, Thane 5.24 to 8.07, Palghar 6.13 to 2.99, Alluri Sitarama Raju 5.76 to 0.91, Ambala 1,560 to 1,128,350. Published figures of 45 new districts are 0.5% and 0.6% off (median of two groups; 15% and 29% before). Some new districts remain far off: the figure for Chengalpattu is 36% below that of its own page. `pop_2026_projected`, the mean distances of the states in the access summaries, catchment populations and hub weights follow. The column `method` has new values. Accuracy and limits: [model assumptions](docs/model_assumptions.md), section 5.
- Nazul in Delhi, the bed of the Yamuna, has 0 residents instead of 390,728; the few who live there are counted in the districts on both sides.
- **The gravity model uses the official cargo of FY 2023-24 for the 12 major ports.** Eleven of its figures differed from `port_throughput_annual.csv`, the table the documents name as their source: Chennai was 5.6% and Kamarajar 6.0% too high, Mumbai 3.4% too low. The most likely port changes for Bokaro (Kolkata, was Paradip), Ramanagara (New Mangalore, was Chennai), Palghar and Thane (Mumbai, was JNPT) and Tiruchirappalli (Karaikal, was Chennai).
- **A name that means two places is refused, with the candidates**, where before one of them was taken without a word:
  - a district name that two districts share now or did before, if the state is missing: Aurangabad, Bijapur, Raigarh, and North, South, East and West, which are districts of Delhi and were the names of those of Sikkim;
  - a sub-district with a station or facility of the same name elsewhere. "Bandra" meant a sub-district of Bihar, not the one in Mumbai. This concerns 220 names. Each candidate has its kind and its point;
  - a place whose name is also the code of a station elsewhere (Mora, Mira), and a town with both a port and a logistics park, when a map is asked for.
- **REST and the SDK refuse a field they do not know.** A misspelt rate, state or metric was ignored, and the answer used the default. A list limit below 1 is refused too; -1 cut the list from its other end.
- **A missing data file is an error (503)**, not a zero, a blank or "out of reach".
- The [gravity sensitivity tables](docs/model_assumptions.md#4-port-hinterland-model) cover both 22 and 12 ports. The APSEZ 2024–25 report confirms 10.3 MMT at its Dahej facility. Using the total for the entire port would change the leading port of six districts.

### Fixed
Found in the review of PR #52:
- The Stage 4 manifest held the hash of one input as it was on a Windows disk, so its own test failed on every clean checkout. Hashes no longer depend on line endings.
- CO2 savings were cut off at zero, which hid cases where the cheapest mode emits more than a truck.
- Hub optimizer: a candidate of your own without a state was dropped without a word; results were kept without limit; the texts promised an optimum the method does not prove. It also searched the network once for every access point of a site, 1.5 minutes for parks, depots and ports. One search per site gives the same hours in a fifth of the time.
- A port or park was picked by part of a word, in maps, freight cost and the MCP tools: "Baran", a district of Rajasthan, gave the port V.O. Chidambaranar in Tamil Nadu, "Krishna" gave Krishnapatnam. Only whole words count now.
- Maps carried no date, and the hub network map was not reachable from any interface. Two route maps whose labels differ only at the end got one file name, and a label in Hindi was refused.
- Hub optimizer: a site of your own with latitude and longitude swapped was left out, or chosen without serving anybody, and nothing said so. It is refused now, and a site that no road reaches is named. Candidates on islands only get a reason (422) instead of "not available" (503).
- Maps: the travel-time maps of 20 of the 22 ports showed most of India but left out parts of it, among them Arunachal Pradesh (17 maps) and Ladakh (15). On two national maps the legend hid the Nicobars or the southern tip. A map of most of India now shows all of it, with the legend in the free corner.
- Error messages of the optimizer, maps and gravity scope repeated the input.
- SDK `compare_districts` failed with its own defaults.
- The first web explorer could not be used with a keyboard, had no table and coloured 22 ports without labels. The atlas replaces it.
- The manual listed 22 of the 25 MCP tools, and the catalogue still described the 12-port gravity model.

Found by the [blind test](docs/review/mcp_tool_eval_2026-12.md#the-25-tools-of-320-2026-12-31) of the 25 MCP tools (71 questions, two models; the right tool in 141 of 142 answers after the fixes, and in all 85 of a later run):
- Hub optimizer: asked which of your own sites is best, it could choose a park or depot you had not named. Own sites given alone are now the only candidates. A fixed hub is found by its words ("Dadri ICD" for "ICD Dadri"), and over MCP a refusal says why.
- The hinterland map, REST and the SDK did not know "Visakhapatnam" and other short port names as keys of `custom_port_capacities`; MCP's gravity tool did. A part of a name that fits several ports is refused instead of taking the first.
- `gis_plot_catchment_map` and `gis_get_facility_catchment` understand "Nagpur logistics park". An unknown district name such as "Kanpur" is answered with the districts that have this word.
- A map with other settings (tolls, capacities, chosen hubs) replaced the earlier map under the same file name. Each has a name of its own now, and a file is written in one step, so that two programs drawing the same map do not read half of it.

Found on the way, most of it older than PR #52:
- **22 facilities stood in the right state but in the wrong place**, up to 64 km off: seven border posts, five river terminals, three container depots, three logistics parks, three food depots and a freight terminal. Attari and Darranga, 55 and 64 km off, were the nearest border post of 137 and 56 districts. The points now come from OpenStreetMap and the village layer of the Survey of India, and `coord_precision` says what each one marks. The audit compares a reviewed site with its recorded point and every other facility with the place its own row names, where it allows 10 km ([exceptions with reasons](scripts/audit/hub_places.py)); it names those it cannot compare. Still open: the point of Mappedu is probable, not certain; the name and the town of CFS Urse disagree; no document was found for a depot in Gangtok.
- **Stations of the freight corridor** (`dfc_stations.csv`): eight moved to where OpenStreetMap has them; New Dabla is in Haryana, not in Rajasthan. New Prempur and New Bhabua Road could not be confirmed: their latitude and longitude are blank now, `null` in `GET /api/v1/hubs/rail/dfc`, and they are left out of distances. New columns `coord_precision`, `source_url` and `note`. **Known limit:** 21 other names are not in the official list of July 2025 and are marked in `note`; one of them is the nearest station of 62 of the 165 districts with a corridor price ([details](docs/sources.md#station-locations-and-codes)).
- The station PMPR in Uttar Pradesh is Prempur; it was called Pampore, a town in Jammu and Kashmir.
- District names are found without their punctuation and with the word "district" ("Pune District", "Bengaluru Urban", "YSR"). A common or former name (Kutch, Gurgaon) returned an empty list of villages.
- Every kind of facility is found by the words of its name ("Nagpur MMLP", "Tughlakabad ICD"); only ports were. A railway station or freight terminal needs its whole name or its code, because one word can be another town ("Tonk" gave Bhanwar Tonk in Chhattisgarh); only "Junction" and "Railway Station" may be left out. "Srinagar" is refused with both stations of that name, where the one in Rajasthan was taken before. An unknown name is answered with those close to it.
- Hub optimizer: if the chosen hubs reached only part of the demand, the call failed; if they reached none of it, the mean was given as 0.0 hours. Now the first is answered with a note on the part that is not served, the second with no figure.
- The break-even distance was described as that of rail. It is that of rail or the corridor, whichever is cheaper.
- MCP: hints, errors and the log repeated what had been typed, and the log named the district of every village map. A number given as text was checked as a number and then used as text. A comparison of 50 districts in all figures was longer than some clients accept; now a call gives at most 250 figures. A message to `/mcp` with very deep nesting or a number beyond every limit ended in an internal error.
- A search for a name in Hindi stopped the command line on Windows when its output went to a file. `--custom-capacities` that the shell had spoilt ended in a traceback.
- `gisindia4logistics serve --env-file .env` ignored the host, the port, the data folder and who may send studies, because the settings had been read before the file.
- The MCP server over stdio garbled every text outside ASCII on Windows, such as a place name in Hindi.
- `python scripts/analyze/intermodal_cost_engine.py` stopped on a fresh copy, because the folder `outputs/` did not exist.
- The manual and the MCP tool offered a 24-hour area for logistics parks. There is none, and the call failed; 4, 8 and 12 hours exist.
- `gis_get_subdistrict_profile` gave some 770 sub-districts formed after 2011 the LGD name of another state's sub-district, because Survey of India numbers them differently. The name now appears only if state and place agree.
- Village medians in the district access summaries carry no rounding noise any more (1541.28, not 1541.2800000000002). It broke ties in rankings, and differently on pandas 2 and 3. No figure changes otherwise.
- District and state profiles left out villages just outside the outline of their district, such as islets (25 instead of 30 in Lakshadweep; 104 districts were off, by up to 31). They now give the number behind the shares, 658,248 in all, as the list of states always did.
- The audit checks that every state's districts add up to its Census total and that unchanged districts carry the Census figure, and names a missing register file instead of stopping.

## [3.1.0] - 2026-12-29

Platform upgrade release (PR #50): reconciled railway station register, 22 commercial ports in routing and freight cost, OSM industrial estates, official MoHFW population projections, `place` routing locations, OD freight cost, and REST parity for MCP analyses.

Stage 4 run `win-2026-12-29-run22`. Every price, drive time and catchment that depends on the items below was recomputed. Native Linux Docker image build and smoke validation remain pending (no Docker, Podman, or WSL on the Windows release host).

### Added
- 318 industrial estates, parks and SEZs from OpenStreetMap (`data/logistics_hubs/industrial_estates.csv` and `.parquet`), in place search, facility lists and nearest facilities. Single plants, unidentifiable names, and defence, space and nuclear sites are left out.
- Official population projections 2011-2036 by state, and `pop_2026_projected` per district (`pop_2011` is unchanged).
- Location type `place` in routing (`{"type": "place", "query": "Chakan MIDC"}`). It accepts exact names only; anything else returns the candidates.
- Freight cost between any two places: `POST /simulate/freight-cost/od`.
- REST routes for place search, rankings, comparisons, port options, catchments, underserved villages, tolls on a route, the distance matrix, district maps and dataset information, which only MCP had.
- Drive times, isochrones and freight cost for all 22 commercial ports (12 before). The gravity model still covers the 12 major ports.
- A workflow for tests and the fast audit (`ci.yml`), and arm64 server images.

### Changed
- Railway stations rebuilt from the 2026-12 OpenStreetMap extract and reconciled with the 2016 table: 8,697 become 9,924, and none is lost. Changed codes are kept in `former_station_code`.
- Routes try up to four entry and exit nodes per network piece instead of the nearest one.
- The DFC is priced only near a corridor station and to ports on the Western DFC side, with the truck leg to the station charged. Before, any district of a corridor state qualified, and Kolkata counted as served although the Eastern DFC ends about 490 km short of it. It is the cheapest option for 139 districts instead of 269.
- Freight between two inland places pays the truck leg at both ends, for rail and DFC.
- `break_even_distance_km` is the first distance at which rail costs no more than road. It is `0` if that holds at the origin and `null` if it never holds.
- Isochrones are clipped to land, and the 10 non-major ports carry `minor_port` instead of `major_port`.
- 35 ICD, ICP, MMLP and waterway rows cite a document that names the facility (`docs/review/hub_source_check.csv`). 8 have none and are marked there.
- All 22 ports have site-level coordinates; 4 ICPs, 3 ICDs and the Sahibganj terminal were moved to OSM features. `coord_precision` was added to industrial nodes, PM MITRA parks, cold storage and mandis, as `unverified`.

### Fixed
- MCP freight cost refused non-major ports such as Mundra, which REST and the SDK accepted.
- The Stage 4 audit recomputes snapping and catchments with its own code instead of the producers'.
- Stage 4 hashes now survive Windows and Linux checkouts and include the district Parquet layer used for DFC access. The publisher checks isochrones after rounding and writing them.
- The server recognises a Parquet-only administrative layer in the image. Map rendering in HTTP workers no longer starts a GUI.

## [3.0.0] - 2026-12-24

Simplification release: the same data and models with one way to do each thing. `data/` shrinks from 1.1 GB to 480 MB, a shallow clone downloads about 190 MB instead of 330 MB, and there are about 11,500 fewer lines of code and tests. The major version is for the removed duplicates listed below.

Stage 4 run `linux-2026-12-24-run18`: all seven outputs are byte-identical to run17. Data version stays `2026.12`.

### Breaking changes
| Removed or changed | Use instead |
|---|---|
| REST `POST /route/highway` with `[lat, lon]` pairs and `estimated_toll_cost_inr` | The same path takes typed locations (`{"type": "coordinate", "latitude": .., "longitude": ..}`, a district or a hub) and returns the route contract of the former `/route/highway/plan`, with tolls in `toll_estimate` (`plaza_count`, `cost_inr`, `method`) |
| REST `POST /route/highway/plan` | `POST /route/highway` |
| SDK `route_highway((lat, lon), (lat, lon))` | `plan_highway_route`, which now also takes `(lat, lon)` pairs |
| CLI `route-plan`, `--no-geometry` | `route --json`, with `--geometry simplified` or `full` for the line |
| MCP `gis_highway_route_and_tolls` (23 tools become 22) | `gis_plan_highway_route`, which now includes the toll estimate |
| Village polygons as GeoJSON (`data/administrative/villages/*.geojson`) | The same data in `data/administrative/villages_parquet/` (GeoPandas, DuckDB, QGIS) |
| The `gis4logistics` alias package and command | `gisindia4logistics` |
| `data/analysis/producer_limitations.json` | `limitations` in `producer_manifest.json` (now schema 2: hashes of outputs, inputs and code, graph, configuration) |
| `audit_all.py --national`, `--require-manifest`, `--analysis-dir` | `audit_all.py`: there is one full audit |
| `fetch_village_boundaries_soi.py --district` | Filter the state file |

Errors from the SDK and CLI now carry the service's own message (for example, which argument is ambiguous) instead of a generic one per error class.

### Changed
- **One service layer.** District, facility, freight and routing logic lives in `server/services/`; REST, SDK, CLI and MCP translate arguments and errors only. 428 REST requests and 346 SDK and MCP calls gave the same answers before and after, apart from the removed operations, the toll estimate added to the route answer and one text label.
- **The data pipeline is independent of the server.** Producers import nothing from `server/`, and the version is written only in `gisindia4logistics/__init__.py`, so a release or a server edit no longer needs a 25-minute Stage 4 rerun.
- **Village polygons only as GeoParquet** with zstd compression: 84 MB instead of 175 MB, geometry and attributes unchanged, attribution in the file metadata.
- **Smaller verification for the seven Stage 4 outputs** (`scripts/audit/stage4_checks.py`). About 4,700 lines of code and 8,300 lines of tests became about 1,900 and 420. A rule is one result that names the rows breaking it, instead of one result per row, so the audit runs 652 checks instead of 5,551 (the sections outside Stage 4 keep the same number) in under 2 minutes instead of 14. It now checks the nearest facility's straight-line distance for all 780 districts, and recomputes 24 districts and all 32 catchments on the highway graph (12 districts and 4 hubs before). Tests corrupt the outputs in 31 ways; each must fail a named check.
- `stage4_publication.py` prints what a new run changes for users (districts slower, faster, new port or freight mode), audits the run and only then copies it to `data/analysis/`.
- `docs/audit_report.md` is written without column padding (57 KB instead of 7.5 MB, most of it from the shorter list).
- The server image is 495 MB compressed (577 MB in 2.6.1) and 1.71 GB on disk (1.96 GB).
- The MCP tool-selection evaluation was rerun on the 22 tools: a mid-size and a small model both picked the right tool for 28 of 28 questions, and every call ran ([`docs/review/mcp_tool_eval_2026-12.md`](docs/review/mcp_tool_eval_2026-12.md)).

### Removed
- Request and response models for a corridor planner and reports that were never built; `mapclassify` and `tabulate` from the requirements.
- Finished plans, handoff notes and drift reports from `docs/` (in the git history up to `v2.6.1`). `AGENTS.md` is ordered by topic and holds only rules that apply; the phase-by-phase history is in `docs/build_log.md`.

### Fixed
- `catalog.yaml` said in five places that Stage 4 had not been rerun for the November station, terminal and toll refresh (it was, in 2.0.0), and gave a mean freight saving of 27.3% (24.0% since the 2.4.0 road network).

## [2.6.1] - 2026-12-22

Fix release: village maps small enough for Claude Desktop, and README figures and images that match the data.

Stage 4 run `linux-2026-12-22-run17` (the version is in the code closure): all seven artifacts are byte-identical to run16. Data version stays `2026.12`.

### Fixed
- Maps returned inline over MCP (`gis_plot_villages_map`, `gis_plot_district_map`) are a reduced copy: at most 1,600 px on the longer side, 256 colours. Claude Desktop reportedly rejects a tool result over about 1 MB (not documented by Anthropic), and a full-size village map is up to about 2 MB as base64. PNG files saved to disk keep their full resolution. Pillow, already installed with Matplotlib, is now a declared dependency, and `smoke_mcp_http.py` fails on an answer of 1 MB or more.
- README headline figures now match the committed data. They still described the highway network from before 2.3.0: median district drive time is 2.4 h to a Gati Shakti terminal (was 3.2), 2.9 h to an ICD/CFS (3.7) and 10.5 h to a major port (12.4); the median village is 6.5 km from a National Highway (6.6); 20 districts are captive to one port (29) and 691 are contested (690). The audit count is 5,551 checks (5,654).
- The ICD drive-time maps in the README, last drawn in November, use the current network. The banner and social card (`docs/img/social_preview.png`) showed 141,990 highway segments and 5,474 checks; the card is now drawn by `scripts/analyze/make_readme_figures.py` from the data (141,382 segments) and no longer quotes the audit count.
- `CITATION.cff` gave version 1.1.0.
- The README and the user manual say that no server image has been published to GHCR yet.

### Added
- `tests/test_readme_figures.py` compares the README's headline figures, highway segment count and audit count, and the `CITATION.cff` version, with the committed data, so they fail a test when they go stale.

## [2.6.0] - 2026-12-20

Server image and place search release ("Track B", PR #44): the image leaves out data the server does not read and stores the village access tables as Parquet, and place search knows the district aliases. Measured on Linux with Cloud Run-like limits (read-only root, 2 GiB, 2 vCPUs): 1.93 GB on disk instead of 2.84 GB, about 567 MB compressed instead of 667 MB, ready in 8–10 s without rebuilding the graph, 680–770 MiB after calling all 23 tools; the smoke test, every tool (the 28 evaluation questions and the widest call of each tool), the 5 resources and the 5 prompts pass against the release image.

Stage 4 run `linux-2026-12-20-run16` (the version is in the code closure): the data in all seven artifacts is identical to run15; six are byte-identical, and the travel-time Parquet differs only in its writer stamp (pyarrow 26.0.1). Data version stays `2026.12`.

### Added & Changed — Track B: lean server image, Parquet village access, place search fixes & held-out MCP eval

- **Server Docker image (Options A + C; `.dockerignore`, `Dockerfile`, `scripts/analyze/convert_village_access_parquet.py`):**
  - `.dockerignore` excludes the duplicate GeoJSON twins (`data/administrative/villages/*.geojson`, `data/roads/india_nh_network.geojson`, `564.23 MiB` combined); runtime reads their Parquet layers.
  - Multi-stage `Dockerfile` converts all 36 `data/analysis/*_village_access.csv` files (`244.34 MiB`) into zstd Parquet (`41.36 MiB`, `-202.98 MiB`) and drops the CSVs before building the final runtime layer (`-767.21 MiB` total baked data savings before gzip/layer deduplication).
- **Parquet-first village access reads (`scripts/analyze/village_access_io.py`, `server/routers/admin.py`, `server/services/logistics_insights.py`, `scripts/analyze/plot_villages.py`):**
  - Added `resolve_village_access_path`, `read_village_access_parquet`, and `read_village_access` with exact `"string"` / `"Int64"` / `"float64"` dtype parity (`12.2x` faster cold load on Uttar Pradesh: `0.117 s` vs `1.424 s`). Runtime prefers `.parquet` when present and at least as new as `.csv`, falling back to `.csv` cleanly.
- **Place search fixes (`server/services/logistics_insights.py`):**
  - `search_places` now scores `data/aliases/district_aliases.csv` (`Kutch` → `KACHCHH`, `Trichy` → `TIRUCHIRAPPALLI`) and returns a clean empty-result Latin-script guidance payload for non-Latin/Indic queries (`दिल्ली`, `मुंबई`, `चाकण`) instead of raising `ToolInputError`.
- **Tests & evaluation (Option F; `tests/fixtures/search_expectations.json`, `tests/test_search_expectations.py`, `tests/test_village_access_parquet.py`, `scripts/audit/eval_mcp_tools.py`, `tests/test_eval_mcp_tools.py`):**
  - Added 59 curated search expectation cases, Parquet-only runtime tests, and `--split {tuning,heldout}` (`--seed`) in `eval_mcp_tools.py` covering all 23 MCP tools with entities disjoint from the tuning set.
- **Search speed:** aliases are scored in one pass over a cached table (PR #44 follow-up); on the 56 search test cases the median is 7 ms (2.5.0: 5 ms, before the follow-up: 59 ms), with results identical to the per-district version on 1,216 queries.
- **Image permissions:** the converted Parquet files are written world-readable (`0644`); `tempfile` creates them `0600`, and the server, which runs as an unprivileged user, could not read them (PR #45, before release).

### Added
- Project logo (`docs/img/logo/`: the source image, a 640 px PNG, square icons of 512, 192 and 64 px cut to the head and horns, and `favicon.ico`). It heads the README and the social card, the API serves it at `/favicon.ico` (also in MCP-only mode, so a hosted connector shows it), and MCP `initialize` returns it as a `serverInfo.icons` entry (MCP 2025-11-25; earlier clients ignore the field).

## [2.5.0] - 2026-12-07

MCP release: the server image is published to GHCR for each release tag, and the fixes from an evaluation of tool selection and answer sizes on the 23 MCP tools ([`docs/review/mcp_tool_eval_2026-12.md`](docs/review/mcp_tool_eval_2026-12.md)): 28 user-style questions, answered by a mid-size and a small model in fresh contexts. Both picked the right tool for 27 of 28 before the fixes; the small model got 28 of 28, every call running, after them.

Stage 4 run `linux-2026-12-07-run15` (the version is in the code closure): all seven artifacts are byte-identical to run14. Data version stays `2026.12`.

### Added
- `scripts/audit/eval_mcp_tools.py`: the evaluation harness (`payloads`, `prompt`, `score`, and `anthropic --model <id>` with `ANTHROPIC_API_KEY`).
- `gis_find_nearest_facilities` and REST `/hubs/nearest`: `rail_stations` and `freight_terminals` (Gati Shakti cargo terminals) groups; the Bangladesh Maitree stations are left out. No tool answered "nearest railway station to this point" before.
- `data/aliases/district_aliases.csv`: 50 common and former district names (Kutch, Baroda, Trivandrum, Vizag, Bombay, ...). `logistics_insights.canonical_district` applies them, and the Census 2011 names search already knew (Gurgaon, Allahabad), in every tool that takes a district name: scorecard, freight cost, route plan, distance matrix, tolls on a route, port options, compare, underserved villages, village map, sub-district profile.
- `gis_simulate_port_catchment`: the description lists the baseline capacity of each major port, so a scenario ("double Paradip") needs no guess; override keys take major-port names, aliases and UN/LOCODEs (`{"Paradip": 290.76}`).
- `.github/workflows/release-container.yml`: for each `v*` tag (or by hand, for an existing tag), builds the server image, runs the MCP-over-HTTP smoke test against it with a read-only root filesystem, and pushes `ghcr.io/subhams07/gisindia4logistics` (`X.Y.Z`, `X.Y`, and `latest` for the newest release only). The first push creates a private package; make it public once in the package settings.

### Changed
- MCP tool answers are compact JSON (no indentation): about 40% fewer bytes. Resources stay indented.
- `gis_plan_highway_route` over MCP simplifies the route line to at most 1,000 points and says so in `route_geometry_note` (a Leh–Kanniyakumari route with full geometry was ~117,000 tokens, now ~5,000); REST keeps the full line.
- `gis_calculate_intermodal_freight_cost` takes major-port aliases and UN/LOCODEs as `target_port`; a non-major port (Mundra) gets a hint naming the 12 major ports instead of "use gis_search_places".
- `gis_get_freight_statistics` `entity_code` also takes a major port's name or alias ("Paradip").

### Fixed
- An unknown district in `gis_plot_villages_map` returned "An internal routing error occurred"; it is now `location_not_found` with a hint.

## [2.4.0] - 2026-12-06

Road network release: the NH layer is rebuilt from a current OpenStreetMap extract, keeps real junctions, and the routing graph gains corridor shortcuts on state roads where the NH network alone detours. Stage 4 run `linux-2026-12-06-run14`; village and sub-district access tables regenerated. Data version `2026.12`.

### Changed — the NH layer (`scripts/fetch/fetch_nh_network.py`)

- **Built from the OSM India extract of 2026-12-05** (download.openstreetmap.fr), not the 2026-08 Overpass snapshot: ways with an NH ref on motorway to tertiary roads (no slip roads). `scripts/fetch/osm_extract.py` downloads and caches the extract (`data/raw/osm/`, resumable) and the parsed roads, so the fetch, the gap fill and the detour review need no manual step; pyosmium is in `requirements.txt` (and the `fetch` extra), left out of the server image.
- **National Expressways** (`NE-4` Delhi–Mumbai, `NE-8` Ahmedabad–Dholera, NE1–NE8) are part of the layer, with `nh` values `NE4`, `NE8`; OSM now tags them NE rather than NH, so an NH-only rule dropped them.
- **Foreign highways removed**: the 2026-08 Overpass box had taken ~19,900 km of roads outside India, mostly Nepal's highways (numbered NH01–NH80); routes could run through Nepal. Ways more than 1 km outside the Survey of India outline next to a land border are dropped (coastal ones, like NH27 in the Rann of Kutch, stay).
- **Real junctions**: lines are simplified (0.0005°) only between OSM nodes that two included roads share, so a junction in the middle of a line is a vertex of both and the graph joins them there. Simplification had dropped many such junctions, which caused part of the gaps 2.3.0 closed with links.
- 141,382 NH segments (179,610 km, 641 routes) against 141,990 (194,128 km, of which ~19,900 km abroad).

### Changed — the routing rows (`scripts/fetch/fill_nh_gaps.py`)

- **Corridor shortcuts**: between district points (as Stage 4 takes them) and logistics hubs up to 150 km apart, the shortest route on motorway, trunk, primary and secondary roads (state highways) is compared with the graph's; where the graph is over **2x** longer and at least 30 km longer, the parts of the road route the graph lacks are added. At 1.3x the step added ~70,600 km (most of the state-highway grid), at 1.5x ~45,000 km; 2x keeps the clear detours. The search repeats until a pass adds nothing (at most 4): each pass's roads can become the nearest road to a district point without meeting the NH where it needs to. This reaches gaps no loose end points to (Bhalukpong–Bomdila for Tawang and West Kameng) and state roads a strategic route needs (Kottayam–Ernakulam).
- **Dead ends pruned**: added roads that dead-end, and networks of added roads that meet the NH rows at one node at most, are removed. Stage 4 connects a district to the nearest node of each network piece, and a dangling added road near a district point drew its routes along it (Dhamtari's nearest station became one 167 km away; Vizianagaram to Visakhapatnam 4.3 h).
- Links and shortcuts are simplified like the layer; OSM ways across a land border are kept out of every search.
- 62,579 routing rows (~57,000 km: trunk 22,700, primary 23,300, secondary 9,000, motorway 1,300, tertiary 600): 12,759 local links, 2,568 major-road links, 802 shortcut pairs, 3 NH stretches (`docs/review/nh_gap_links.csv`). The graph has 561,223 nodes (506,214 in 2.3.0); Stage 4 took 28 min with a 1.06 GB peak.

### Results (Stage 4 run14 against run13)

- **Long detours** (road over 3x the straight line and 100 km longer) to the nearest facility: 125 pairs in 68 districts -> 45 pairs in 32 districts (2.2.0: 346 in 188). The reviewed list (`docs/review/nh_long_detours.csv`) holds 37 real (Siliguri corridor, Ladakh, Manipur), 7 network and 1 unverified (2.3.0: 55, 59, 11).
- **Median drive time** to the nearest port 10.40 -> 10.02 h, ICD 3.00 -> 2.88 h, MMLP 4.00 -> 3.84 h, air cargo 3.51 -> 3.26 h, expressway 4.89 -> 3.97 h (National Expressways are back); 6,158 of 9,360 port-matrix cells faster by more than 0.1 h, 423 slower.
- Examples: Kottayam to Cochin 260 -> 74 km; West Kameng to Darranga ICP 560 -> 194 km (8.1 -> 3.9 h); Tawang 740 -> 371 km; Bichom's nearest station 537 -> 196 km; New Delhi to JNPT 20.3 -> 16.7 h (NE-4); North Goa to Mormugao 51 -> 48 km.
- **Slower**: 146 district–facility pairs in 74 districts by more than 0.3 h, at most 1.4 h (Salumbar to Attari ICP 13.9 -> 15.3 h; Kodagu to Mangaluru ~1.1 h; Hamirpur UP to ICD Kanpur 1.0 h): routes that used Nepal's highways or the 2026-08 layer's simplified geometry, and districts that now attach to a different nearby road. Stage 4's nearest-node snapping is the remaining sensitivity (backlog).
- Village distance to an NH (NH rows only) changed by more than 0.5 km for 10,490 of 658,248 villages: 9,435 nearer (NHs and National Expressways mapped since 2026-08), 1,055 farther (598 in Bihar near the Nepal border, whose nearest "NH" had been in Nepal).

### Added

- `scripts/fetch/osm_extract.py` (`ensure_extract`, `extract_date`, `OsmRoads` with `select`, `subset`, `way_midpoints`, `way_coords`).
- `fill_nh_gaps.py --shortcut-report` (every shortcut pair with straight, graph and road km) and `--no-shortcuts`.
- Audit: NH numbers may be National Expressways (`NE4`).
- Tests in `tests/test_fill_nh_gaps.py` for the extract rows, the land-border rule, shortcuts, junction keeping and pruning.

## [2.3.0] - 2026-12-06

Highway graph release: the routing graph behind every drive time and road distance now closes the gaps that made modelled routes detour for hundreds of kilometres (North Goa to Mormugao was 546 km for 22 km straight; it is 51 km). Stage 4 run `linux-2026-12-06-run13`. Data version `2026.12`.

### Added — gap filling (`scripts/fetch/fill_nh_gaps.py`)

The NH layer keeps OSM ways whose `ref` names an NH (2026-08 snapshot). Bridges without the ref (the Zuari bridge of NH66), stretches tagged with another ref (NH66 at the Kerala–Tamil Nadu border runs on ways tagged MDR928 and M928), NHs mapped since the snapshot and unnumbered trunk and primary roads left the graph in 413 pieces. From an OSM India extract of 2026-12 (download.openstreetmap.fr), the script appends `gap_fill` rows to `data/roads/india_nh_network.{geojson,parquet}`:

- **801 NH stretches** (1,427 km) the snapshot lacks: NH-referenced ways more than 150 m (median) from every layer line. Nearer uncovered ways (8,700 km, the other carriageway or a redrawn line) are left out.
- **4,217 links** joining the graph's loose ends (nodes with one physical neighbour) to graph nodes that are close in a straight line but far, or unreachable, on the graph (more than 5x the straight line and 5 km): **2,637 local links** within 5 km on any main road (motorway to tertiary, at most 2x the straight line or +2 km, 10 km), and **1,580 major-road links** within 30 km on motorway, trunk and primary roads only (at most 1.5x or +3 km, 45 km). Only real roads that join the two points are added, so nothing crosses water without a bridge.
- Rows keep the OSM way id, name, `ref` and class (slip roads take their road's class); `nh` comes only from the way's own ref, so a state road is never labelled an NH. About 17,500 km of road in 24,754 rows; the review list of every stretch and link is `docs/review/nh_gap_links.csv`.
- Existing rows are byte-identical; re-running the script replaces the earlier `gap_fill` rows. Needs pyosmium for this script only.

### Changed

- **Routing graph**: 316,930 → 506,214 nodes, 413 → 61 connected pieces. Speeds gain `secondary` 45 km/h and `tertiary` 35 km/h (links only; NH rows are motorway, trunk or primary); the Stage 4 manifest's fixed speeds follow.
- **Stage 4** (run13 against run12): districts with a long detour to their nearest facility 188 → 68 (pairs 346 → 125). Median drive time to the nearest port 12.44 → 10.40 h, ICD 3.72 → 3.00 h, MMLP 5.18 → 4.00 h, air cargo 4.57 → 3.51 h, cargo terminal 3.11 → 2.54 h; 8,894 of 9,360 port-matrix cells faster by more than 0.1 h. Examples: Alappuzha to Cochin 303 → 75 km, Chengalpattu to Chennai 334 → 79 km, Kancheepuram to Chennai 298 → 88 km, Nellore to Krishnapatnam 294 → 116 km, Narmada to Hazira 535 → 212 km.
- **Slower in 22 districts** (63 district–facility pairs by more than 0.3 h): Stage 4 connects a district to the nearest node of each separate network piece, which let some districts reach a cut-off piece directly; once the pieces join elsewhere, a gap the method cannot close shows. Largest: Tawang, West Kameng and Bichom (up to +6 h; the Bhalukpong–Bomdila road is primary without an NH ref in OSM and has no loose end to start from), Ujjain (+5 h to the NH752D expressway), Mandsaur (+3.5 h), Mangan (+1.6 h). They are in the backlog.
- **What counts as a National Highway**: village distance to an NH and the expressway layer (`nearest_facility.py`), Stage 4 expressway targets, the audit's oracle and the toll fetcher's NH numbers skip `gap_fill` rows (`standardize.national_highways_only`); village access tables are unchanged.
- Long-detour caveat text: "a road missing from the strategic highway graph" instead of "a gap in the highway graph".

### Added — audit

- `audit_route_detours`: every district whose route to its nearest facility is over 3x the straight line and more than 100 km longer (the MCP caveat rule) must be in `docs/review/nh_long_detours.csv` with a reason; a new one fails the audit, a resolved one warns. `scripts/audit/review_long_detours.py` writes the list with evidence: the shortest route on the full OSM road network (motorway to tertiary) from the same district point. Of 125 routes, 55 are **real** (the full network is no more than 20% shorter: Mizoram and Tripura via the Siliguri corridor, Ladakh, Manipur), 59 are **network** (state and district roads would shorten them, e.g. Kottayam to Cochin) and 11 are **unverified** (no full-network route found from the district point).
- NH layer checks: link rows carry a main road class, an OSM way id and an `nh` from their own ref; a layer with link rows needs the reviewed detour list.

## [2.2.0] - 2026-12-06

MCP analysis release: 13 new tools (23 in all) that reach the national tables the server already had, plus server instructions, resources, prompts, tool titles, input-error hints, and a caveat on modelled routes much longer than the straight line. The evaluation behind it is `docs/review/mcp_evaluation_2026-12.md`. Existing tools keep their names and arguments. Stage 4 run `linux-2026-12-06-run12` (closure files changed: `server/models/phase1.py` and the version); its seven artifacts are identical to run11. Data version stays `2026.11`.

### Added — MCP analysis tools

The analysis lives in `server/services/logistics_insights.py` (outside the Stage 4 closure, reusable by the REST API and SDK); it reads the published tables or calls the existing routing engine. Tool vocabulary (metric keys, facility and place types) is in `server/models/insight_vocabulary.py`, which imports only Pydantic, so `initialize` and `tools/list` still load no pandas or data.

- **`gis_search_places`**: states, districts, sub-districts, villages (within a state), facilities, railway stations and toll plazas by name, part of a name, a district's Census 2011 name (Gurgaon finds GURUGRAM; 75 districts renamed since 2011), an alias (`location_aliases.yaml`, e.g. Nhava Sheva) or a code (LGD district, sub-district or village code, station, hub or toll code, UN/LOCODE); with `place_type: "district"` and a state and no query, the state's districts. Text inputs of the new tools are capped at 200 characters.
- **`gis_locate_point`**: a coordinate's state, district (LGD code), sub-district and nearest village.
- **`gis_list_facilities`**: 14 facility types filtered by state, text and category (toll plazas by NH number, stations by NSG category), with codes, coordinate precision, operator and source; paged.
- **`gis_get_state_profile`** (also resource `gis4l://states/{state}`): population, districts, facilities by type, population-weighted village access, best- and worst-connected districts.
- **`gis_rank_districts`**: rank districts nationally or within a state by one of 47 registered metrics (resource `gis4l://metrics`), with national and state percentiles.
- **`gis_compare_districts`**: 2-50 districts scored on registered metrics with optional weights (the Phase 1 `DistrictComparisonRequest`/`Response` contract); strengths and gaps per district.
- **`gis_get_port_options`**: one district's drive time and road distance to the 12 major ports, the nearest of all 22 ports, its gravity-model hinterland and modelled road, rail and DFC cost to its target port.
- **`gis_get_facility_catchment`**: districts and population within a drive time of a major port (Stage 4 port matrix) or an MMLP (4/8/12/24 h isochrones).
- **`gis_find_underserved_villages`**: a district's villages farthest from a facility type, with the count and share beyond a distance.
- **`gis_route_toll_plazas`**: highway route plus the OpenStreetMap toll plazas within `buffer_m` of it, in order along the route, priced at modelled vehicle-class rates (the Phase 1 `TollSummary` contract). Plazas mapped as several points within 1.5 km along the route count once (`also_matched`).
- **`gis_distance_matrix`**: drive time and road distance for up to 10 x 10 origins and destinations (50 pairs), with the nearest origin per destination.
- **`gis_plot_district_map`**: PNG choropleth of a registered metric by district for a state or all India, returned inline; no-data districts hatched; Survey of India indicative-boundary note.
- **`gis_get_dataset_info`**: catalogue entries (source, licence, vintage, quality status) for citing data.

### Added — MCP protocol

- **Server instructions** in the `initialize` result (what the server covers, which tool to start with, what the figures mean).
- **Resources:** `gis4l://metrics`, `gis4l://limitations`, `gis4l://catalog`, `gis4l://licence`, `gis4l://version` and the template `gis4l://states/{state}` (`resources/list`, `resources/templates/list`, `resources/read`; unknown URIs answer `-32002`).
- **Prompts:** `district_logistics_brief`, `port_selection`, `compare_districts`, `underserved_villages`, `route_check` (`prompts/list`, `prompts/get`; missing or unknown arguments answer `-32602`).
- **Tool titles** (`title` and `annotations.title`) on all 23 tools; `serverInfo.title`.
- **Input-error hints:** the first content block keeps the fixed `{"status","code","message"}` contract; a second block `Hint: ...` names the field or rule to fix (missing field, unknown metric, unknown state, `hub_type` missing from a hub location). Hints never echo submitted values. Analysis input errors answer `422 invalid_request`.

### Changed

- **Long-detour caveat:** where a modelled road route is over 3x the straight line and more than 100 km longer, rankings, comparisons (`DistrictMetricResult.caveat`, a new optional field), port options and matrix cells carry a `caveat`, and district maps count the affected districts. Port options and matrix cells also give `straight_line_km`. Some of these routes are real geography (Arunachal, Tripura via the Siliguri corridor); others are gaps in the National Highway graph (North Goa to Mormugao 546 km modelled for 22 km straight), listed in the evaluation as a follow-up.
- **`gis_find_nearest_facilities`** takes an optional `facility_types` filter.
- **Village map PNGs** carry the Survey of India indicative-boundary note (`plot_villages.MAP_FOOTER`).
- **`gis_highway_route_and_tolls`** and **`gis_find_nearest_facilities`** descriptions say what they return and point to the newer tools.
- **Docs:** README MCP table, User Manual section 7, the skill guide (`skills/gisindia4logistics/SKILL.md`) and `scripts/audit/smoke_mcp_http.py` (now also checks search, comparison, toll plazas, a district map, a resource and a prompt) cover the 23 tools.

### Added — server

- **`gisindia4logistics serve --env-file .env`** loads settings such as `GIS4LOGISTICS_MCP_API_KEYS` from a KEY=value file before anything reads them; variables already set in the environment win. Uses python-dotenv, which pydantic-settings already installs.

### Fixed

- **`scripts/audit/smoke_mcp_http.py` no longer sends requests for a local server through a proxy.** With a machine-wide `HTTP(S)_PROXY` and no `NO_PROXY`, urllib routed `localhost` to the proxy, which answered 400. Loopback hosts now bypass proxies; other URLs (Cloud Run) still use the environment's proxy settings.

## [2.1.0] - 2026-12-02

MCP for teams: the same 10 tools over HTTP from one shared server (a laptop or Google Cloud Run), one Docker image for both, and the MCP sharing improvements and Survey of India ruling of 2026-11-26 (section below). Backward compatible with 2.0.0. Stage 4 run `linux-2026-12-02-run11` (closure files changed: the version, and the graph-retry fix); its seven artifacts are identical to run10. Tag `v2.1.0`; no PyPI release.

### Added — MCP over HTTP and the server image

- **`POST /mcp`** (`server/routers/mcp_http.py`, mounted on the REST app): one JSON-RPC message per request, answered with JSON (Streamable HTTP without SSE or sessions); notifications get `202`, `GET`/`DELETE` get `405`.
  - **Auth:** Bearer tokens, one per colleague (`GIS4LOGISTICS_MCP_API_KEYS="alice:tok1,bob:tok2"`, 16+ characters), compared in constant time; only the label is logged. Without a key `/mcp` answers `503`; with `GIS4LOGISTICS_MCP_REQUIRE_AUTH=true` the server refuses to start.
  - **Limits:** requests carrying a non-listed `Origin` get `403` (`GIS4LOGISTICS_MCP_ALLOWED_ORIGINS`; MCP clients send none); bodies over 256 KiB get `413`; a per-token sliding-window limit (`GIS4LOGISTICS_MCP_RATE_LIMIT_PER_MINUTE`, default 120, per instance) answers `429` with `Retry-After`; an unsupported `MCP-Protocol-Version` header gets `400`.
  - **`GIS4LOGISTICS_MCP_ONLY=true`:** only `/mcp` and `/health/*` answer; the REST API, `/` and `/docs` return 404.
  - **`GIS4LOGISTICS_WARM_START=true`:** data and the highway graph load at startup, before the server takes traffic.
- **Village maps over HTTP** render into a temporary directory, come back only as an inline PNG (the default format there; HTML is refused) and are deleted, so a shared server keeps no files and reveals no paths. Stdio is unchanged.
- **One map at a time per process** (`plot_villages.render_village_map` holds a lock): matplotlib's pyplot is not thread-safe, and a large district holds several hundred MB while it renders.
- **`Dockerfile`** (rewritten): bakes in `data/`, builds the highway graph cache at build time, needs no system GDAL (the wheels bundle it), runs as an unprivileged user on `$PORT` (default 8080) and writes only to `/tmp`. Measured here: 649 MB compressed, ready 7 s after start, about 615 MB memory after a Uttar Pradesh district map. `docker-compose.yml` runs it with Cloud Run-like limits (read-only root, `/tmp` in memory, 2 GiB, 2 vCPU) and reads settings from `.env` (template: `.env.example`; `.env` is gitignored). An optional `extra_ca` build secret supports building behind a TLS-inspecting proxy.
- **`scripts/audit/smoke_mcp_http.py <url>`:** end-to-end check of a running server (auth, handshake, five tools, inline map); the same check for a laptop or a hosted URL.

### Fixed

- **A failed highway graph build is retried** on the next routing call instead of failing until restart (`DataStore.ensure_highway_graph` cleared its flag before building).
- **User Manual** MCP section: 10 tools (was 7), the launcher-based stdio config and the HTTP setup; Docker section rewritten for the new image.

### Added & Changed — MCP sharing improvements & Survey of India public-data ruling (2026-11-26)

- **Maintainer ruling (2026-11-26) on Survey of India boundary maps:** all Survey of India administrative and village boundary products (ABDB and portal/NWDP village boundaries) are treated as public data available for distribution with SoI attribution, DST 2021 Geospatial Guidelines compliance, indicative-boundary disclaimers, and remove-on-request (`DATA_LICENSE.md`, `docs/legal_compliance.md`, `docs/decision_log.md`, `docs/sources.md`, `catalog.yaml`, `README.md`, `AGENTS.md`). The standalone 2016 DataMeet railway station base remains flagged separately as unclear/unresolved.
- **MCP startup & graph latency (`mcp_server/server.py`, `server/dependencies.py`, `server/app.py`):**
  - Deferred heavy runtime imports (`fastapi`, `server.dependencies`, `mcp_server.tools`, `geopandas`/`scipy`) in `mcp_server/server.py` until `tools/call` dispatch so `initialize` / `ping` / `tools/list` never load GIS dependencies or touch `DataStore`.
  - Deferred highway graph construction in `DataStore.initialize_store(load_graph=False)` until first routing access (`DataStore.ensure_highway_graph()` via `get_highway_snapshot()` and `/health/ready` / `/`), removing the ~5–6 s graph build from non-routing MCP tools (requires Stage 4 code-hash manifest refresh on Linux because `server/dependencies.py` is in `code_hashes`).
- **MCP protocol, annotations, inline images & portable plugin launcher:**
  - Negotiates `2024-11-05`, `2025-03-26`, and `2025-06-18` (default `2025-06-18`); attaches standard tool `annotations` (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`) on all 10 tools.
  - `gis_plot_villages_map` preserves `content[0]` JSON metadata and appends an inline MCP `image` content block (`image/png`, base64) when a PNG map is generated.
  - Added stdlib cross-platform `plugins/gisindia4logistics/launch_mcp.py` and wired `plugins/gisindia4logistics/plugin.json` to it so `.venv` and `GIS4LOGISTICS_DATA_PATH` resolve automatically from any working directory.
- **Stage 4 run `linux-2026-11-26-run10`:** `server/dependencies.py` is a code-closure file, so the manifest was regenerated; all seven artifacts are byte-identical to run9. Measured on Linux: MCP `initialize` 1.0-1.5 s -> 0.2 s, first scorecard call 5.6 s -> 1.3 s, first routing call 5.0 s (graph built on demand).
- **3 new bounded read-only MCP tools (`mcp_server/tools.py`, `mcp_server/server.py`, `skills/gisindia4logistics/SKILL.md`):** `gis_get_subdistrict_profile`, `gis_get_subdistrict_census`, and `gis_get_freight_statistics`.

## [2.0.0] - 2026-11-25

Release after the November 2026 audit (all 61 decision items resolved; see `docs/review/decision_proposals_2026-11.md`). Major version because the REST API, SDK and MCP interfaces changed incompatibly; data version stays `2026.11`. Published outputs are Stage 4 run `linux-2026-11-25-run9` (the version bump edits two Stage 4 code-closure files). Tagged `v2.0.0`; no PyPI release (the publish workflow is manual-only and the Survey of India redistribution question is still open).

Breaking changes since 1.1.0 (details in the sections below):

- **REST errors** have one shape, `{"detail": {"status", "code", "message"}}`, for router, domain and validation errors and unknown paths.
- **Removed:** `share_villages_within_5km_rail` from scorecards (it held the 10 km value; use `..._10km_...`), `commodity_name` from the freight-cost SDK and MCP tool, the OSM habitation layer and `fetch_border_habitations.py`, `india_subdistricts_lgd.geojson`, the `freight_terminals.operator` column (`industrial_nodes.district_code` now holds the LGD code of the containing district).
- **Village maps:** one implementation (`plot_villages.render_village_map`) shared by SDK and MCP, with the same file names and result keys.
- **Data schemas:** district codes are official LGD codes; `sub_district_code` is text (342 alphanumeric ABDB codes such as `05330N001`); hub files gain `hub_code`, `coord_precision` and (ports) `unlocode`; toll plazas gain `toll_id`, `osm_node_id` and a per-row OSM `source_url`; village files share one attribute schema with text codes.
- **Server:** `server/__init__.py` no longer imports the app (import it from `server.app`); `gisindia4logistics serve` reads `GIS4LOGISTICS_HOST` / `GIS4LOGISTICS_PORT`.

### Fixed & Changed — PR #29: railway stations review, ports/airports/GCTs verification, and toll-plaza refresh (Stage 4 run `linux-2026-11-24-run8`)

- **Railway stations & categories (PR #18 review resolved; `data/rail/railway_stations.csv` + `.parquet`, `data/rail/station_categories.csv`, `scripts/clean/assign_station_states.py`, `docs/review/`):**
  - **23** station coordinates fixed to OSM `railway=station`/`halt` nodes (18 from `railway_station_state_review.csv` + 5 from `station_category_state_review.csv`), **0** left pending; `ALJ` renamed `ALAI` → `ALIGANJ`; **0** duplicate `(latitude, longitude)` pairs remain across all 8,697 rows; `source_state` preserved verbatim; `railway_stations.parquet` regenerated.
  - **32** category state labels fixed in `station_categories.csv` (all 42 category review rows resolved: 32 `label_fixed`, 9 `coords_fixed`, 1 documented `code_collision` `TDK` Tadoki CG vs Taduku AP, 0 unresolved).
  - **2** international stations (`DSN` Darsana and `DHCA` Dhaka Cantt., Bangladesh Maitree Express) explicitly registered in `INTERNATIONAL_STATIONS`, kept with blank `state`, and excluded from India bbox/polygon checks; all 189 station review rows resolved (169 `label_ok_polygon_correct`, 18 `coords_fixed`, 2 `international_excluded`, 0 pending).
- **Gati Shakti cargo terminals (`data/rail/freight_terminals.csv`):**
  - **6** remaining greenfield GCTs geocoded via OpenStreetMap (`Vadalapudi`, `Ramnagar FCI GCT Terminal`, `Phulbasiya`, `Ghuggus`, `Moorsa`, `Dinegaon`) → **84/84 geocoded, 0 pending**, all 84 verified inside their own state polygon.
- **Ports & air cargo (`data/logistics_hubs/ports.csv`, `air_cargo.csv`, `data/aliases/location_aliases.yaml`, `scripts/clean/add_hub_codes_precision.py`, `docs/review/hub_site_check.csv`):**
  - **22/22** ports and **25/25** air cargo terminals now cite official non-Wikipedia URLs (**0** Wikipedia URLs remain).
  - **10** non-major port UN/LOCODEs populated from the UNECE list → **22/22** unique UN/LOCODEs (`location_aliases.yaml` corrected for Hazira `INHZA` and Dhamra `INDMQ`).
  - **2** Andhra Pradesh ports relocated onto verified OSM `industrial=port` features (`PRT-010` Visakhapatnam, `PRT-018` Gangavaram).
  - **8** ports (at existing coordinates, plus the 2 relocated → **17/22** `site`, 5 `unverified`) and **4** airports (`BLR`, `HYD`, `AMD`, `LKO` → **25/25** `site`) upgraded to `coord_precision = site`, with Overpass evidence recorded in `docs/review/hub_site_check.csv`.
- **Toll plazas (`data/roads/toll_plazas.csv` + `.parquet`, `scripts/fetch/fetch_toll_plazas.py`, `server/models/schemas.py`):**
  - Overpass refresh **1,536 → 1,585** clusters (`1,120 national_highway`, `102 expressway_toll`, `363 highway_toll`), upgraded to the 12-column schema adding deterministic `toll_id` (`TPL-0001`..`TPL-1585`), unique representative `osm_node_id`, and per-row OSM `source_url` (`https://www.openstreetmap.org/(node|way)/<osm_node_id>`); `--from-cache` CLI option added; `TollPlazaItem` schema updated; `data/audit_baseline.json` updated (`roads:toll_plazas`: `1536 → 1585`).
- **Audit (`scripts/audit/audit_all.py`):** enforces the 12-column toll schema, `toll_id`/`osm_node_id`/`source_url` invariants and `>= 1,500` rows; checks `DSN`/`DHCA` international exclusion and zero duplicate station coordinates; enforces 84/84 geocoded GCTs, 22/22 port UN/LOCODEs, and zero Wikipedia URLs in `ports.csv` and `air_cargo.csv`.
- **Stage 4 & village access regenerated (Stage 4 run `linux-2026-11-24-run8`):** `nearest_facility.py --all`, `subdistrict_access.py` and `stage4_generate` rerun on Linux after merging `main` (#27, #28, #30). Of 658,248 villages, the nearest-facility distance changed for 2,371 (rail station), 27,827 (freight terminal), 62,677 (port) and 23,698 (toll plaza); no other village column changed. Stage 4: 130 of 780 rows of `nh_district_travel_time_summary.csv`, 391 of `district_port_hinterland_catchment.csv` and 50 of `district_freight_modal_split.csv` changed (1 district changed optimal mode); the Visakhapatnam column of `nh_district_port_matrix.csv` moved with the port. `producer_manifest.json` input hashes are current and `source_identity_disclosures` is empty.

### Fixed — sub-district ABDB carveout codes preserved (audit item 18)

- **`india_subdistricts_lgd.{gpkg,parquet}` and `india_subdistrict_access.csv` (6,636 rows):**
  - Root cause: `scripts/clean/process_panindia_boundaries.py` previously truncated `SUBDIS_LGD` with `str.extract(r"^(\d+)")` and cast to `Int64`, stripping `N001`–`N009` carveout suffixes off 342 sub-districts and creating 577 colliding rows across 241 codes.
  - Added `normalize_sub_district_code()` in `scripts/clean/process_panindia_boundaries.py` (strips leading zeros on pure digits, preserves alphanumeric carveout codes verbatim as nullable strings, maps `"NOT AVAILABLE"` / `"NEW MANDAL"` / blanks to null) and updated `process()` to emit `sub_district_code` as nullable `"string"`.
  - Added idempotent CLI `scripts/clean/restore_subdistrict_codes.py` to match 100% of the 6,636 committed rows 1:1 against raw SoI ABDB `Sub_district Boundary.shp` and restore `sub_district_code` in both GPKG and Parquet with zero geometry or other-column changes: **6,557** non-null codes (**79** null), **6,554** unique codes (up from 6,221), **342** alphanumeric carveout codes preserved (`341` `^\d+N\d+$` + `1` raw `07314NOO1`), **0** within-state duplicates, and only the **3** genuine raw ABDB cross-state collisions (`3606`, `6148`, `6479` = 6 rows total; `6479` pairs raw `"6479"` Khoie J&K with `"06479"` Keonjhar Sadar Odisha after leading-zero normalization).
  - Updated `scripts/analyze/subdistrict_access.py` to keep `sub_district_code` as nullable `"string"` (writing pure LF with blank `""` for nulls) and regenerated `data/analysis/india_subdistrict_access.csv`.
  - Tightened `scripts/audit/audit_all.py` (`audit_boundaries()`) to assert 0 within-state duplicate `sub_district_code`s, national duplicates strictly limited to `{"3606", "6148", "6479"}`, and exact `.gpkg`/`.parquet` code parity; added `tests/test_subdistrict_codes.py`.
- **No Stage 4 regeneration required:** neither `india_subdistricts_lgd.*` nor `india_subdistrict_access.csv` is in Stage 4's input or code closure.

### Added — Census 2011 sub-district PCA & Table A-01 + LGD sub-district directory (audit item #10)

- **`data/demographic/census2011_subdistrict_key_indicators.csv` (5,988 rows, 30 columns, GODL-India, `verified`):**
  - Built by `scripts/fetch/fetch_subdistrict_census2011.py` from official ORGI Census Digital Library (NADA) workbooks `#42559` (Primary Census Abstract) and `#42526` (Table A-01: area sq. km, inhabited/uninhabited villages, towns), parsed with Python stdlib `zipfile` + `xml.etree.ElementTree` (zero extra dependencies; raw `.xlsx` cached under gitignored `data/raw/census2011/`).
  - Joins Total, Rural, and Urban rows per sub-district with composite primary key `(census_state_code, census_district_code, census_subdistrict_code)` (zero-padded 2/3/5-digit strings). Flags the 30 `99999` `"Area not under any Sub-district"` rows via `is_non_subdistrict_area` (34 distinct non-`99999` sub-district codes span 2–3 districts: 32 × 2 + 2 × 3 = 70 rows, +36 extra; `5,922 + 36 + 30 = 5,988`).
  - Hard validation gate reconciles 100% exactly: `5,988` rows, unique composite key, total population `1,210,854,977`, `male + female == population`, `rural_population + urban_population == population`, literacy/worker identities, and `640/640` districts matching `census2011_district_key_indicators.csv` with `0` diff.
- **`data/administrative/lgd_subdistricts.csv` (7,112 rows, 7 columns, GODL-India, `verified`):**
  - Built by `scripts/fetch/fetch_lgd_subdistricts.py` from the official LGD web service (`lgdirectory.gov.in/webservices/lgdws/subdistrictList`) across all 790 official LGD districts (788 populated; urban-only Kolkata `315` and Mumbai `482` have 0 sub-districts in LGD).
  - Covers `7,112` unique LGD `sub_district_code`s across all 36 states/UTs, joining `6,094/6,215` pure-numeric ABDB sub-district codes (`98.05%`; `6,094/6,557 = 92.94%` of all coded features once Audit Item #18 restores the 342 alphanumeric ABDB carveout codes, vs `6,427/6,557 = 98.02%` prior to #18). `5,568/7,112` rows (`78.29%`) carry a 5-digit zero-padded `census2011_code`, of which `5,567/5,568` (`99.98%`) join directly to `census2011_subdistrict_key_indicators.csv`.
- **Audit, baseline, and unit tests:** added sub-district PCA and `lgd_subdistricts.csv` checks to `scripts/audit/audit_all.py` (`audit_demographics`), added `"demographic:subdistricts": 5988` to `collect_counts()` and `data/audit_baseline.json` (zero existing counts altered), and added `tests/test_subdistrict_census.py` (8 tests verifying format, keys, reconciliation, and gate rejection on perturbations).
- **No Stage 4 regeneration required:** neither new dataset nor any edited script is in Stage 4's input or code closure.

### Changed — governance archive, non-Stage-4 provenance fixes & village map palette (PR #27)

- **Governance docs archived on `main`:** added `docs/adr/007-district-identity-and-population.md` and `docs/decision_log.md` (recording the 2026-11-24 rulings keeping UP/MP village files unsplit, the DSN/DHCA Maitree Express exception, and merged remote branch cleanup).
- **`pm_mitra_parks.csv` & `scripts/fetch/build_industrial_nodes.py`:** replaced all 7 broken `texmin.nic.in/pm-mitra-*` URLs with content-verified HTTP-200 Ministry of Textiles PIB release `PRID 2297501` (11 Aug 2026 Lok Sabha reply naming all 7 approved sites; original 7-state announcement `PRID 1908052`), keeping `industrial_nodes.csv` unchanged and exact LGD `district` / `district_code` intact.
- **`fci_depots.csv`:** removed all 10 Instagram links (Safidon, Midnapur, Hirakud, Baripada, Ujjain, Niwari, Shahdol, Durg, Whitefield, Koppal); the rows now cite `https://fci.gov.in/` like the other 67. Their "recognised in FCI best-depot awards" notes came from that social-media post and are flagged as unconfirmed: PIB PRID 2274785 (Depot Darpan felicitation, 18 Jun 2026) names none of these depots.
- **`scripts/analyze/plot_villages.py`:** replaced the neon `RdYlGn` colors in both the Leaflet interactive map (`getColor(d)` + legend) and Matplotlib static PNG colormap with the **Koraput × Ganjam (South Odisha)** accessibility palette (`#1E5468`, `#3E5C45`, `#D99B38`, `#C15B47`, `#7D2434`, no data `#A89F94`).
- **No Stage 4 regeneration required:** none of the modified datasets or scripts belong to `data/analysis/producer_manifest.json`'s inputs or `code_hashes`.

### Fixed — industrial nodes verification (audit item 49, complete); builder/audit hardening & unit tests

- **`industrial_nodes.csv` (20 rows, now `verified` in `catalog.yaml`):**
  - Replaced "Integrated Manufacturing Cluster (IMC) Praghurajpur / Fatehpur" with **Integrated Manufacturing Cluster (IMC) Prayagraj** (Naini / Prayagraj, `25.37867, 81.87312` — flagged as Naini industrial-area approximation, `PRAYAGRAJ` LGD code `120`, 352 acres; cites PIB PRID 2232996).
  - Updated Zaheerabad (`12,600 → 3,245`), JPMIA (`6,500 → 1,578`), Kopparthy (`6,700 → 2,596`), and Orvakal (`5,000 → 2,621`) `area_acres` to match Cabinet-approved Phase-1 areas in PIB PRID 2232996 and cited PRID 2232996 on each row.
  - Corrected Orvakal Industrial Node corridor from `VCIC / HBIC` to official **`HBIC`** (per PIB PRID 2232996 S. No. 9).
  - Replaced all 19 unverified/broken `nicdc.in/project/...` and `gidb.org/mbsir` URLs with content-verified HTTP-200 official SPV/state portals (`dholera.gujarat.gov.in`, `auric.city`, `vikramudyogpuriujjain.com`, `iitgnl.com`, `gidb.gujarat.gov.in`) and PIB releases (PRIDs 2049312, 2232996, 1684631, relid 87421).
- **Builders & audit hardening:** `scripts/fetch/build_industrial_nodes.py` and `scripts/fetch/build_agri_logistics.py` now call `assign_node_districts.assign_file()` automatically so rebuilds pass audit (`Bengaluru Rural` → `Bengaluru (Rural)` fixed in `build_agri_logistics.py`). `scripts/audit/audit_all.py` loads `india_districts_lgd.parquet` once across all four node tables and handles invalid coordinates safely.
- **Tests:** added `tests/test_node_districts.py` covering LGD district assignment, idempotency, invalid/out-of-state coordinate rejection, audit mismatch checks, and end-to-end builder outputs.
- **No Stage 4 regeneration required:** none of the four node tables or edited scripts are in Stage 4's input or code closure.

### Fixed — industrial nodes review (audit item 49, partly); LGD districts for the node files

- `industrial_nodes.csv` loses the "Kakatiya Mega Textile Park (Warangal)" row (21 → 20). Its own status read "PM MITRA Node", and it sits 2.9 km from the PM MITRA Warangal park, which `pm_mitra_parks.csv` already lists.
- `industrial_nodes`, `pm_mitra_parks`, `cold_chain_storages` and `enam_mandis` now carry the current LGD `district` and `district_code` of the polygon each point falls in (`scripts/clean/assign_node_districts.py`). 7 district names change:
  - Dighi Port: Raigarh (a Chhattisgarh district) → Raigad.
  - Neemrana: Alwar → Kotputli-Behror (formed 2023).
  - AURIC: Aurangabad → Chhatrapati Sambhaji Nagar.
  - Bengaluru Rural Cold Hub (Hosakote): Bengaluru Rural → Bengaluru (Rural).
  - Three spelling variants: Tiruvallur, Y.S.R. and Kamrup Metro.
  - The audit checks every row.
- Not checked against NICDC, because nicdc.in fails certificate verification from the build environment. The per-row project URLs, the corridor labels and the "IMC Praghurajpur / Fatehpur" row are unchanged; no place of that name could be found. The catalog now marks the file `unverified`.

### Changed — batch F: hub codes and coordinate precision, test tidying, audit archive (Stage 4 run `linux-2026-11-23-run7`)

- **Hub identifiers (#52).** The 7 transport hub files gain `hub_code`, a stable ID assigned by the repository (`PRT-001`, `ICD-017`, …; not an official code).
  - `ports.csv` gains `unlocode` for the 12 major ports. The 10 non-major ports are blank until checked against the UNECE list.
  - Locations resolve by `hub_code` or UN/LOCODE (e.g. `{"hub_type": "port", "code": "INNSA"}`).
  - `location_aliases.yaml`: Haldia now carries INCCU (one row covers Kolkata and Haldia), and Mumbai Port/Bombay Port aliases are added.
- **Coordinate precision (#46).** `coord_precision` says what each point is, and is set from evidence only (`scripts/clean/add_hub_codes_precision.py`):
  - `site`: 7 ports and 21 airports, each confirmed against an OSM port/harbour or aerodrome feature within 3 km (`docs/review/hub_site_check.csv`).
  - `station` / `village` / `town`: the OSM node a row was re-located to.
  - `city`: an approximate point. That covers 76 of 77 FCI depots, 23 of 44 ICDs, and 15 of 20 MMLPs, which share a city-centre point with another hub.
  - `unverified` otherwise, and `pending` where coordinates are missing.
  - The catalog names the 15 MMLP isochrones that start from a city point.
- **Population: DNH&DD was never scaled.** The Census table already uses the merged UT name, which never matched the state-group label, so Dadra and Nagar Haveli and Daman and Diu stayed at 575,790 instead of its 2011 total of 586,956. The national total now matches Census 2011 to rounding (1,210,854,974 vs 1,210,854,977). Found while extracting the blend and scaling steps into tested functions.
- **Tests.**
  - The oracle bundles are built once per session (73 s → 35 s for that file).
  - The audit-batch tests import scripts as a package, with no `sys.path` edits.
  - The population helpers have unit tests.
  - The proposed trimming of duplicate tests was reviewed and not done, because each test guards a different layer.
- **Audit archive.** `docs/review/` now holds the November 2026 audit findings and decision proposals, with a resolution table for all 61 items.

### Fixed — population allocation keys; empty hub columns; audit baseline (Stage 4 run `linux-2026-11-23-run6`)

- **Population estimates: two pooling bugs in `allocate_population.py`.** State totals are unchanged.
  - **Uncoded districts were pooled.** Every grouping on (state, district_code) treated all of a state's uncoded districts as one district: Delhi's Nazul and Shahdara, and J&K's Mirpur and Muzaffarabad. Their villages were also never counted. Each current district now has its own key: the LGD code, or state + name where there is no code.
  - **2011 parents with the same name were pooled across states.** The 2011 parent key was the district name alone, and 10 names belong to districts of two states: Aurangabad, Bijapur, Bilaspur, Hamirpur, Pratapgarh and Raigarh, and Delhi's and Sikkim's East, North, South and West. Their village shares were split across both states, and the parent-population merge counted each pair twice. The key now includes the state.
  - **Sikkim now sums back to its 2011 parents.** Mangan was 12,481 and is now 41,404 (North Sikkim: 43,709). Gangtok + Pakyong is 280,313 (East: 283,583).
  - **Other changes:** Delhi's districts move by up to ±50% (they had been pooled with Sikkim), with smaller shifts in Chhattisgarh, Maharashtra and UP.
  - **Mirpur and Muzaffarabad** now take their J&K villages' Census 2011 population, which is 0: Census 2011 did not enumerate those areas.
  - **Counts by method:** census2011 485, village_census 155, blended 140.
- **Empty hub columns dropped:** `freight_terminals.operator` (empty in all 84 rows) and `industrial_nodes.district_code` (filled in 1 of 21 rows, with a non-LGD float). `docs/data_standards.md` now documents the hub file schemas.
- **Audit baseline:** grows from 96 to 142 series. It now covers toll plazas, DFC stations and network, the NH network, all district and sub-district access summaries, modal split, hinterland and both isochrone files. The new counts are read from file metadata, so no geometry is loaded.
- **Regenerated:** the access summaries (population weights only; 7 states) and Stage 4 run 6. Only `pop_2011` changes (186 districts); routing, the hinterland categories and primary ports, modal split and isochrones are identical.

### Changed — real OSM DFC alignments & verified freight tables (Wave 1)

- **Dedicated Freight Corridors (`data/rail/dfc_network.geojson` + `.parquet`).** Replaced the schematic straight-line station-to-station polylines with real surveyed single-track centerlines extracted from OpenStreetMap relations `12145132` (WDFC, 1,460.0 km geodesic vs 1,506 km official) and `11154478` (EDFC, 1,256.6 km geodesic vs 1,337 km official, plus the 43.3 km Dadri–Khurja link). Validated on re-read in both GeoJSON and GeoParquet (`quality_status: verified`, `license: ODbL`).
- **Annual freight flow tables (`data/freight/`).** Re-sourced all three freight tables from authoritative Government of India publications, replacing earlier hand-compiled tables and incorrect PIB PRIDs:
  - `rail_freight_annual.csv` (66 series, FY 2019-20 to 2024-25): Ministry of Railways revenue-earning originating freight loading by 10 commodity groups from Economic Survey Statistical Appendix Table 1.27A (excl. KRCL; 1,588.06 MT in FY23-24, 1,614.9 MT provisional in FY24-25). Removed the 16 unverified/inconsistent zone rows.
  - `port_throughput_annual.csv` (65 series, FY 2019-20 to 2023-24): MoPSW Basic Port Statistics / IPA 12 major ports series (784.31 MT in FY22-23, 819.23 MT in FY23-24; Paradip #1 at 145.38 MT).
  - `road_indicators_annual.csv` (11 series, FY 2019-20 to 2023-24): cross-checked against Economic Survey Table 1.28 and MoRTH Annual Report NH totals (146,145 km in FY23-24).
  - Every commodity and port breakdown reconciles to its national total within 0.05% (`build_freight_tables.py` enforces a hard gate; `audit_all.py` upgrades freight consistency from `WARN` to `FAIL`; `catalog.yaml` flips both tables from `unverified` to `verified`).
- **No Stage 4 regeneration required:** neither `dfc_network` nor `data/freight/*` is in Stage 4's input or code closure.

### Fixed — reading village codes and text the same way on pandas 2 and 3

- **API village codes lost their leading zeros.** `/admin/villages` (and the map's code fallback) read the village access CSVs with pandas' defaults. Where a state's codes were all digits, pandas parsed them as numbers, as floats wherever the column also had blanks. Zero-padded codes therefore came back wrong: `071955` was returned as `71955`. That is 27,754 codes: Himachal Pradesh 20,680, J&K 6,425, Uttarakhand 343 (its mixed column was parsed chunk by chunk), Ladakh 241, Delhi 54, Kerala 8 and Lakshadweep 3. `scripts/analyze/village_access_io.read_village_access_csv` now reads these tables with explicit dtypes: text as `string`, district codes as `Int64`, and only empty cells as missing.
- **"Not available" markers stored as text are now null** in the village files, the way the NWDP files store `999999`. The markers are `NA` (1,929 MP village codes, 8 Haryana categories), `Null` / `<Null>` (Odisha, Gujarat, Puducherry, Uttarakhand, West Bengal) and `Not available` (Karnataka codes; 17 village names in J&K, Karnataka and Uttarakhand): 2,534 values in 9 files. pandas read `NA` and `null` as missing from CSV but as text from Parquet, so the two formats disagreed. Similar-looking real names (Punjab's `NAN` and `NONE`, Hapur's `Nan`) are kept. The audit fails on any marker that comes back.
- **`.astype(str)` → `.astype("string")`** in the NWDP village fetcher, the station-category enrichment and one audit check. On pandas 2, `.astype(str)` writes a missing value as the text `"nan"`; on pandas 3 it stays missing.
- The village access tables are regenerated for the 9 states. Only `village`/`village_code` change; distances and summaries are unchanged.

### Fixed — village files: one attribute schema (audit item 14)

- All 36 village GeoJSONs and their GeoParquet twins now share one attribute schema (`scripts/clean/normalize_village_properties.py`). 26 files changed:
  - **`state`:** the LGD state name on every row. Before, Chandigarh's file had no `state` column, 14 Maharashtra rows were empty, one Delhi row read `'DELHI\r\n'`, and spellings differed per file (`MAHARASHTRA`, `Lakshadweep-UT`, `DADRA & NAGAR HAVELI & DAMAN & DIU`).
  - **Codes:** `state_code`, `district_code`, `sub_district_code` and `village_code` are text in every file. Goa's `district_code`, Tripura's `state_code` and Madhya Pradesh's `sub_district_code` were integers, so combining states mixed integers and strings.
  - **Text values:** line breaks and repeated spaces are collapsed in all of them, including 1,339 village names and 179 village codes (the same values batch C cleaned in the access tables).
- Geometry is unchanged byte for byte, in the GeoJSON text and in the Parquet WKB; 15 states keep the source's Z = 0.0. The REST village GeoJSON/map endpoints and anyone reading the files directly now see the corrected values.
- The audit checks all three properties for every file, in both formats.
- The village access tables and the Stage 4 outputs are unaffected.

### Changed — audit batch D: API consistency, server packaging, last hub locations (Stage 4 run `linux-2026-11-22-run5`)

- **Breaking for REST clients: one error body.** Router errors and unknown paths now answer `{"detail": {"status", "code", "message"}}`, like domain and validation errors (`candidates` added on a 409). Read `detail.message` where `detail` used to be a string.
- **Breaking for SDK users: one village-map implementation.**
  - `gis.plot_villages`, the MCP tool `gis_plot_villages_map` and `scripts/analyze/plot_villages.py` share `render_village_map`.
  - File names follow `<state>_<district>_village_<metric>_map.<ext>` under `outputs/maps`.
  - The result is `{..., "metric", "outputs": {"html_map_path", "png_map_path"}}`; the SDK's `files: {html, png}` is gone.
  - An `output_path` with a suffix other than `.html`/`.png`, or one the format does not write, is an error instead of being ignored.
  - The CLI no longer writes into `data/analysis`.
- **Labels.**
  - States use the LGD spellings everywhere. `clean_state_name` returned "Andaman And Nicobar Islands"; the Census 2011 state/district layers and the key-indicator table now use the same three spellings as the current layers (state values only).
  - Major ports use the `ports.csv` names, which the port matrix and `nearest_port_name` already used: "Jawaharlal Nehru Port (JNPT/Navi Mumbai)" and "Kolkata Port (Syama Prasad Mookerjee Port) incl. Haldia Dock Complex" replace the gravity model's labels in the hinterland output.
  - The old labels, "Nhava Sheva" and "Mumbai" are accepted as request aliases. An exact name beats a substring match, so "Mumbai" is Mumbai Port.
- **Filled fields.**
  - `state_code` (LGD) on `/admin/states` and `/admin/districts`.
  - District `area_sqkm` (ESRI:102028; India 3.27 M km²) and `subdistrict_count`.
  - Village `latitude`/`longitude`: the village access tables gain the representative point the distances are measured from.
  - Station NSG `category` by default (5,491 stations).
- **`custom_port_capacities`** on `sdk.simulate_port_catchment` and the MCP tool, as on REST.
- **Server packaging.**
  - `server/__init__.py` no longer imports the app, so the app, routers and `plot_villages` leave the Stage 4 code closure.
  - `gisindia4logistics serve` reads `GIS4LOGISTICS_HOST`/`GIS4LOGISTICS_PORT`, and the Dockerfile starts through it, so docker-compose's values apply and the data check runs. The unused `DEBUG` setting is removed.
- **Last hub locations.**
  - Five GCTs are placed on OpenStreetMap points inside their state: Kamalajari, Shivpur-Godawari and Ras Babra at their stations; New Makardhokda and Barabani at village level. 78 of 84 GCTs now have coordinates; the 6 greenfield sites remain pending.
  - Zorinpui ICP is at Hmawngbuchhuah village. Srimantapur ICP is approximated by Sonamura town.
  - Effects: 52,888 village freight-terminal distances fall (median −22 km) and 1,176 ICP distances fall (median −111 km). 58 districts get a new nearest GCT (median drive time 3.24 → 3.20 h) and 7 a new nearest ICP. 315 districts get a lower DFC cost in the modal split. The hinterland output is unchanged apart from the port labels.
- **Still open** (need a source): Census sub-district tables, real DFC alignments, re-sourced freight tables, the 6 greenfield GCT sites.

### Fixed — audit batch C: names, hub and station locations (Stage 4 run `linux-2026-11-22-run4`)

- **District and sub-district names.** The ABDB export's `@` (u) and backslash (i) legacy-font characters are decoded:
  - DEHRAD@N → DEHRADUN, BIRBH@M → BIRBHUM, `B\dar` → Bidar and about 100 sub-district names; `SOUTH 24PARGANAS` → SOUTH 24 PARGANAS.
  - The sub-district layer's district names now come from the district layer by code (295 rows were spelled differently, e.g. AIZWAL, RAYGAD).
  - `scripts/clean/patch_boundary_names.py` applied this to the committed layers, the population estimates, the code crosswalk and the toll table. Lookups such as `get_district("Dehradun")` now work.
- **ICPs and other hubs.** Several land-border ICPs sat outside India or in the wrong state:
  - Rupaidiha (in Nepal), Radhikapur (Bangladesh) and Mankachar (Meghalaya) take OpenStreetMap station or town points inside their state, and Demchok moves about 185 km south to the village.
  - Zorinpui (in Myanmar) and Srimantapur (which repeated Agartala) have no verified location and are coordinate-pending.
  - The Badarpur waterway terminal and FCI Niwari move into their own state. A typo in the Surat airport operator name is fixed.
  - The audit now checks every hub point against its state (5 km tolerance for coastal points). 228,053 village ICP distances change (median −8.5 km).
- **Railway stations.**
  - `state` is now the state polygon containing the station (8,695 of 8,697), and the old label is kept as `source_state`. The old labels had left 4,513 stations without a state and 176 in the wrong one, including 83 Telangana stations labelled Andhra Pradesh.
  - Station-category state spellings are normalised to the 36 canonical names.
  - Review lists are in `docs/review/`: 189 station rows and 42 category rows.
- **Access tables:** village names and codes no longer contain line breaks (1,339 names, 179 codes), and the audit fails on any that come back.
- **Metadata.**
  - The boundary GeoJSONs name Survey of India's ABDB, the LGD code source and the boundary disclaimer.
  - `data/version_manifest.json` is refreshed (`scripts/clean/refresh_version_manifest.py`): data version 2026.11, API version 1.1.0 (the package version), current feature counts and the village layer.
- **Stage 4 run 4:** the four renamed districts carry their new names.
  - The median drive time to an ICP is 9.44 → 9.46 h.
  - High-circuity pairs go from 368 to 370.
  - Hinterland and modal split are unchanged.
- **Not done here:** #14 (the village files' `state` column and dtypes); done later, see "village files: one attribute schema".

### Changed — audit batch B (Stage 4 regenerated, run `linux-2026-11-22-run3`)

- **Gati Shakti terminal coordinates.** Five GCTs had coordinates in another state: Kamalajari (Assam) at an Odisha station, Shivpur-Godawari (Jharkhand) in Madhya Pradesh, New Makardhokda (Maharashtra) at a Karnataka port, Ras Babra (Rajasthan) in Kolkata, Barabani (West Bengal) at Barabanki, UP. These are now blank and coordinate-pending. Wadi (Karnataka) moves from a Chitradurga station to Wadi junction (Kalaburagi). Lajkura, Nipania and Samba carry the station's own state rather than the railway division's. 73 of 84 GCTs have coordinates. `build_gct_terminals.py` and `geocode_gcts.py` accept only candidates inside the row's state polygon, and the audit checks every GCT coordinate. Effects:
  - 86,107 villages (13.1%) get a new freight-terminal distance (median +51 km); the removed points had acted as false nearby terminals.
  - 73 districts get a new nearest GCT. The median district drive time to a GCT is 3.14 → 3.24 h.
  - High-circuity district–hub pairs go from 372 to 368.
- **Modelled tolls per plaza** rise strictly with vehicle class: LMV 120, LCV 195, 2-axle 280, MAV 340, 7-axle 410 INR. LCV, 2-axle and 7-axle previously all paid 220, so a 7-axle paid less than a MAV.
- **Gravity defaults** in code are now 0.85 / 1.65, the published and live values (they were 1.2 / 1.5). The limitations sidecar no longer contrasts two parameter sets.
- **Port-gravity simulation** (REST and MCP) joins population like the batch producer: (state, district_code), then (state, district). The four uncoded districts (Nazul, Shahdara, Mirpur, Muzaffarabad; 2.26 M people) were captured by no port before.
- **Breaking API changes:** `share_villages_within_5km_rail` is removed from scorecards (it carried the 10 km value), and `commodity_name` is removed from the freight-cost SDK and MCP tool (it was ignored).
- **Standalone producer CLIs** (`nh_travel_matrix`, `generate_isochrones`, `port_hinterland_model`, `intermodal_cost_engine`) write to `$GIS4LOGISTICS_OUTPUT_PATH` or `outputs/`. They refuse a directory holding `producer_manifest.json` unless given `--allow-manifest-dir`.
- **Server:**
  - Unloaded tables return 503, not 500.
  - The toll-plaza NH filter normalises `nh 44` / `NH44` / `44` and no longer matches NH 444.
  - `DataStore.get_instance` initialises once under a lock.
  - The store starts without population estimates.
  - `/admin/villages` caches the last four state tables per file modification time.
- **CLI and scripts:** `plot-villages` reports user errors without a traceback. `nearest_facility.py --all` does not rebuild the national composite after a failed state.
- **Audit** adds checks for `hub_type` values per hub file, catalog parse failure, vanished baseline series and GCT state agreement.
- **Removed:** the 34,954 OSM habitation points and `fetch_border_habitations.py` (superseded by the NWDP village polygons since #12).

### Changed — project-audit fixes (no Stage 4 regeneration)

- SDK, CLI and MCP raise a clear `DataNotFoundError` when the data directory is missing; the MCP `serverInfo.version` is the package version.
- India's official political map is the stated reference for all boundaries and territorial wording. The audit checks five reference points (Aksai Chin and Gilgit in Ladakh, Muzaffarabad and Mirpur in Jammu and Kashmir, Tawang in Arunachal Pradesh) on both state layers. "PoK" labels are reworded.
- Removed: `india_subdistricts_lgd.geojson` (20.7 MB; the GPKG and Parquet layers remain), the duplicate Pune village extract, `data/rail/stations_raw.csv`, the Ambala village map, unused images, the tracked `*.egg-info/` directories and the legacy `gis4logistics` skill and plugin. Finished planning documents move to `docs/archive/`.
- The freight tables are `unverified` in the catalog: their parts do not add up to the national rows. `build_freight_tables.py` reports this instead of asserting its own anchors, and the audit adds a WARN check. The DFC layers are `sample` (schematic station-to-station lines). The hand-compiled hub files carry mixed licence terms.
- Fetch and clean scripts take `--help` instead of running on bare invocation. The toll fetcher uses scipy instead of scikit-learn. `enrich_rail_stations.py` drops a hard-coded cache path. `make_demo.py` matches the census row by state as well as name.
- Packaging and Docker: no LFS rule for parquet, PEP 639 licence metadata, no unused `reports` extra, PyPI publishing is manual-only, and Docker mounts `data/` instead of baking it into the image.
- Tests: the AST pin hashes `ast.unparse` (stable on Python 3.13), the CLI test does not depend on `PATH`, MCP maps go to `tmp_path`, routing fixtures are shared in `tests/routing_helpers.py`, one highway-graph cache serves all subprocess tests, and the audit checks that every village GeoParquet twin matches its GeoJSON.
- Docs: the user manual, skill examples (official LGD codes), ADR status notes, contract examples, catalog, sources, data standards and legal text match the current data.

### Fixed — geodesic highway lengths and drive times

- The National Highway graph measured every edge as a Euclidean length in EPSG:7755. That projection is conformal: its scale is ~0.98 around 24°N, so highway lengths and drive times were ~2% short across central and north India, and up to ~3% long in the far south. Edge lengths are now WGS84 geodesics (`graph_builder.geodesic_m` / `edge_lengths_km`) and drive times are those lengths over the same class speeds. The same applies to the snap feeders (hub and district to the highway, inclusive 150 km), highway access distance, `*_straight_km`, and the routing API's feeder-excess diagnostic. EPSG:7755 is still used for snapping, KD-tree search (with a 1.06 margin, then the geodesic test) and geometry.
- Topology is unchanged: the 350 m junction-bridge heuristic still selects endpoint pairs by projected separation (932,722 directed edges, as before). A geodesic 350 m threshold would have dropped 1,198 bridges in north India and disconnected real junctions; for example, Katihar to Jogbani ICP went from 124 km to 277 km. Bridge lengths are reported geodesically, so they can measure up to ~357 m.
- Graph cache version 6 → 7; cached graphs are rebuilt.
- Stage 4 outputs regenerated (run `linux-2026-11-22-run2`). District road distances and drive times change by a median +1.85% (1st–99th percentile about −1.3% to +2.0%, positive between the projection's standard parallels at 12.5°N and 35.2°N, negative south of 12.5°N). Mean road distance to the nearest port is 877 → 893 km. Nearest-hub identities change in 14 of 7,020 district–category cells. Median district drive time to a major port is 12.2 → 12.4 h; to an ICD 3.67 → 3.72 h; to a Gati Shakti terminal 3.09 → 3.14 h.
- Port hinterland: Highly Contested 688 → 690, Dominant 59 → 57; captive districts stay at 29. Freight modal split: Rail 324 → 323, Road 172 → 173; mean modal-shift saving 27.0% → 27.3%. The 372 high-circuity district–hub pairs are unchanged in number. Isochrone polygons change because reachable node sets shrink by ~2%; all 108 are still `ok`.
- Pune → JNPT (LCV, REST/SDK/MCP/CLI parity test): 131.19 → 133.25 km.
- Not changed: isochrone buffers stay 8 km in EPSG:7755. That is 7.8–8.2 km on the ground, below the 500 m simplification tolerance.

### Added — village polygons for the 9 border/NE states

- Survey of India village polygons for Arunachal Pradesh, Assam, Himachal Pradesh, Jammu & Kashmir, Ladakh, Manipur, Meghalaya, Mizoram and Nagaland (72,097 villages), from SoI's files on the National Water Data Portal (NWIC, Ministry of Jal Shakti), standardized by `scripts/fetch/fetch_village_boundaries_nwdp.py` into the same `*_soi_villages` schema plus Census 2011 `population_2011` and `households_2011`. Village populations sum to the Census 2011 state totals. All 36 states/UTs are now analysed at village level (658,248 villages); the OSM habitation points remain in the repo but are no longer used.
- Population estimates: in these 9 states a district's population is now the sum of its villages' Census 2011 populations (`village_census`, 153 districts), replacing area/village-count blends that were far off (e.g. Srinagar 0.32 M -> 1.23 M, Leh 186 k -> 133 k; Census 2011: 1.24 M and 133 k).
- Headlines now cover all 36 states: population-weighted mean distance to a rail station 15.9 km and to an ICD 131.2 km (previously quoted for 27 states); village medians 6.6 km to a National Highway and 13.4 km to a railway station.
- Audit: expects village files for all 36 states and checks NWDP village populations against Census 2011 state totals; district coverage is counted from the spatial assignment.

### Fixed — district codes are now official LGD codes

- `district_code` in the current boundary layers was not the LGD code: the SoI ABDB source numbers 635 of 780 districts by their Census 2011 code and 142 newer ones by a scheme of its own; only 10 carried their real LGD code. Checked against the Local Government Directory's own district list (790 districts, lgdirectory.gov.in web service). Example: Pune is LGD 490 (Census 521); Himachal's Bilaspur is LGD 15 (Census 30); Puducherry's Karaikal is LGD 598, the number the old layer gave Kerala's Alappuzha (Census 598, LGD 554).
- New `data/administrative/lgd_districts.csv` (official snapshot, `scripts/fetch/fetch_lgd_directory.py`) and `data/administrative/district_code_crosswalk.csv` (`scripts/clean/apply_lgd_codes.py`: 638 districts by Census code, 123 by name, 11 by spelling variant, 8 by hand). `district_code` is now the LGD code in the district and sub-district layers (GeoJSON, Parquet, GPKG) and everything derived from them; the source value is kept as `abdb_district_code`, and the district layer adds `census2011_code`. LGD codes are unique nationally.
- Dadra & Nagar Haveli and Daman & Diu move to LGD state code 38 (was 26, the pre-2020 Dadra & Nagar Haveli code).
- Four districts have no LGD code: Mirpur and Muzaffarabad (Jammu and Kashmir), Delhi's Nazul, and Shahdara, which the LGD directory no longer lists after Delhi's 2025 reorganisation.
- Population estimates: villages are now counted per current district by point-in-polygon instead of by the village files' own district codes, which mix Census, LGD and older numbering and had credited villages to the wrong district (e.g. 1,075 villages to Assam's Tamulpur, for which no SoI village file exists). Area shares are measured in an equal-area projection (ESRI:102028) instead of EPSG:7755. 101 districts change by more than 5%; state totals still equal the Census 2011 totals.
- API examples and schema descriptions now cite Pune as LGD 490.
- Audit: new checks that every district code is an official LGD code of its state, that `census2011_code` matches the directory, that codes are unique, and that only the four districts above lack one.

### Fixed — geodesic village distances

- Village and sub-district access distances (`dist_*_km` in `data/analysis/*_village_access.csv`, the district summaries and `india_subdistrict_access.csv`) are now geodesic on the WGS84 ellipsoid. They were measured in EPSG:7755, a conformal projection whose scale runs from ~0.980 (24°N) to ~1.03 (6.7°N), so distances were up to ~2% short in central and north India and up to ~2% long in the far south. Median change +1.9% (1st–99th percentile −0.7% to +2.0%). EPSG:7755 now only narrows the candidates; the nearest facility is the one with the smallest geodesic distance, which changes the named facility for 0.02–0.25% of villages per type.
- Headline figures: population-weighted mean distance to a rail station 14.8 → 15.1 km and to an ICD 125.4 → 127.4 km (27 village-level states); median village distance to a National Highway 6.6 → 6.7 km and to a railway station 13.3 → 13.5 km.
- Audit: the Haryana reproducibility check is replaced by a brute-force geodesic recomputation of rail-station and port distances for 40 villages each in Haryana, Kerala, Andaman & Nicobar and Sikkim (tolerance 0.006 km).
- Highway routing, drive times and the other Stage 4 outputs still measure in EPSG:7755; they are corrected separately.

### Fixed — Dhule duplicate / district code 598

- `india_districts_lgd` had two Maharashtra "DHULE" polygons (codes 498 and 598) covering the same ~6,929 km². The source sub-district layer tags Dhule's four talukas (Dhule, Sakri, Shirpur, Sindkhede) with district code 598, which is Kerala's Alappuzha; `reconcile_districts()` took the unknown (Maharashtra, 598) pair for a new "Malegaon" district and dissolved those talukas into a second Dhule. The source contains no Malegaon district (Malegaon taluka is in Nashik, 516). `process_panindia_boundaries.py` now corrects the code to 498 (`SUBDISTRICT_DISTRICT_CODE_FIXES`), and `reconcile_districts()` raises instead of deriving when a name already exists in the state or a code belongs to another state.
- Districts: 781 → **780** (Maharashtra 37 → 36). Sub-district layers (GPKG, GeoJSON, Parquet) carry 498 for Dhule. Code 598 now means only Alappuzha.
- `district_population_estimates.csv` regenerated. The duplicate counted Dhule's ~2.04 M people twice, and Maharashtra's state-total scaling then took that from every other Maharashtra district (about 1.8% each). Only Maharashtra rows change; the national total is 1,210,846,213.
- Maharashtra and national district access summaries (CSV/Parquet) regenerated: population weights and the Maharashtra `__STATE__` means change; village distances do not.
- Stage 4 outputs regenerated (run `linux-2026-10-19-run4`): 780 rows; the DHULE/598 row is gone and Maharashtra `pop_2011` changes; isochrones and all routing values are unchanged. Hinterland: Highly Contested 688 (was 689). `producer_limitations.json` now has no source-identity disclosures.
- API: `/api/v1/admin/districts/Dhule?state=Maharashtra` resolves (previously 409 ambiguous) and code 598 resolves to Alappuzha without a state.
- National audit on the published tree: 5,359 checks, 0 FAIL, 12 WARN (the four Alappuzha/Dhule disclosure WARNs are gone).

### Fixed — village-access district identity

- Village-access tables (`data/analysis/*_village_access.csv`), per-state and national district summaries (`india_district_access_summary.csv` / `.parquet`) and `india_subdistrict_access.csv` now carry current LGD district codes and names, assigned by spatial join of each village's representative point to `data/administrative/india_districts_lgd.parquet`. Previously the village files' older SoI codes and legacy-font names were copied through, so 91 districts did not join on (state, district_code), 14 joined to the wrong district, and some districts were split across several summary rows. Distances are unchanged.
- District summaries have one row per current district (780 + 36 `__STATE__` rows), a new `district_code` column, and population weights joined exactly on (state, district_code). The previous fuzzy name match mis-weighted 12 state rows.
- `scripts/analyze/make_readme_figures.py` joins the rail map directly on (state, district_code) from the national access summary instead of re-grouping village rows by fuzzy district name (removed ~130 lines); it now stops if a code-matched row names a different district. All 780 districts have a value.
- The village map loader (`plot_villages`) aligns access rows by row order and accepts current or source district names. Stage 4 producer outputs were regenerated for the code-closure change (run `linux-2026-11-21-run1`).

### Changed — village-access tables

- Village-access CSVs gain `district_assignment` (`within`/`nearest`/`district_centroid`), `source_district` and `source_district_code`; `district_code` is written as an integer.

## [1.1.0] - 2026-10-19

### Data — national analysis refresh

- Regenerated all seven Stage 4 analysis outputs in `data/analysis/` (district travel-time summary CSV/Parquet, district–port matrix, freight modal split, port hinterland catchment, major-port and MMLP isochrones) with the reviewed producers. Added `producer_manifest.json` (input/code hashes, configuration, library versions) and `producer_limitations.json`, produced at the 1.1.0 code (run `linux-2026-10-19-run3`). No input data changed; all differences come from reviewed code and parameters. National audit (including code-closure validation): 5,367 checks, 0 FAIL, 16 WARN (15 source disclosures plus 1 informational note). Details: `docs/stage4_drift_linux-2026-10-18-run1.md`.
- Highway access, distances and drive times now use canonical, component-aware routing. Highway access decreases in 62 districts (largest: the Andaman islands); road distances shift by a median of about 0.1%. Drive times are stored to 0.1 minute.
- Isochrone thresholds are now 4/8/12/24 h (major ports) and 4/8/12 h (MMLPs), previously 1/2/4/8 h and 1/2/4 h. Features carry provenance properties (`status`, `coverage_method`, `snap_feeder_km`, `snap_component_node_count`, …).
- Port hinterland populations come from `data/demographic/district_population_estimates.csv` for every district. This fixes a code-collision bug (Alappuzha) and zero populations for uncoded rows.

### Fixed

- Isochrone hubs now snap to a supported highway component (at least 1,000 nodes) within 150 km instead of the nearest vertex of any fragment. JNPT, Mumbai, Chennai and Visakhapatnam ports, plus six MMLPs including Jammu, now have real catchments instead of fragment-sized or missing ones.


### Known limitations (disclosed)

- The gravity model uses α = 0.85, β = 1.65, unchanged from earlier releases and the live API default. These values are **uncalibrated**; a sensitivity table is in the drift report.
- MIRPUR and MUZAFFARABAD (Jammu and Kashmir; no LGD code and no Census 2011 enumeration) and NAZUL populations are `area_share` estimates from the source population file.
- 372 district–hub pairs have road distance more than 3× the straight-line distance, a pre-existing graph-fragmentation issue under investigation.
- Highway-access values for Lakshadweep and Nicobars are over-sea distances above the 150 km snap limit.
- Isochrone hub snapping (nearest highway component of at least 1,000 nodes within 150 km) is a modelling policy, not a measured property. Hubs whose nearby components are all smaller (e.g. Andaman, parts of Arunachal) would be reported as unsupported; no current hub is affected. API responses do not yet carry routing warnings at the point of use; see `producer_limitations.json`.

### Added

- GitHub community, security, support, citation, and review templates.
- Regression tests for API semantics, validation, geodesic distance, MCP lifecycle, and map metric safety.
- MCP initialization and ping support.
- Configurable CORS origins and generated-output directory.
- Distance columns in the district-to-port matrix.

### Changed

- Package classifier is now `Development Status :: 4 - Beta`; `tabulate` added to the `dev` extra (needed by the audit report writer). `catalog.yaml` analysis entries updated (vintage 2026-10, isochrone bands, hinterland counts, disclosures).
- The freight modal-split CSV has the same columns in a different order. `pop_2011` is now float64 in the analysis tables.
- Recurring push/PR CI (`ci.yml`) and the weekly deep-audit workflow are removed. Tests and the national audit were run locally for this release (3,508 tests passed; audit 0 FAIL).
- Nearest-facility calculations use WGS84 geodesic distance instead of degree-distance approximation.
- Requested target ports now select their own matrix-backed distance and drive time.
- Highway route distance is summed from path edges rather than inferred from a fixed average speed.
- Map-generation inputs and embedded values are validated and escaped.
- The 10 km rail-access score is exposed under a matching field name.

### Security

- MCP errors no longer return Python tracebacks.
- Generated MCP maps are written outside the committed data tree.
- Wildcard credentialed CORS is no longer the default.

## [1.0.0] - 2026-08-29

Tagged baseline (`v1.0.0`). It is the state of the repository after the August 2026 build: administrative boundaries (Survey of India ABDB and DataMeet 2011), Survey of India village boundaries for 27 states/UTs, the national highway network, rail stations and categories, Gati Shakti cargo terminals, logistics hubs, Census 2011 demographics, freight tables, all-India village accessibility, the national highway travel-time engine, the REST API, SDK, CLI and MCP server. This changelog was started after the tag; the build history is in `AGENTS.md` (phases 1–E).
