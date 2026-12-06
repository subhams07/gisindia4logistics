# MCP server evaluation and improvements (December 2026)

Evaluation of the GISIndia4Logistics MCP server as shipped in 2.1.0 (10 tools), and what release 2.2.0
changes. The question was how an AI client (Claude Code, Claude Desktop, Codex, Antigravity) can get more
out of the data, which tools are missing, and what else would make answers better.

**Method.** Every tool was called over stdio and over HTTP against the committed data, from the point of view
of an assistant that knows nothing about the repository: can it find the place the user means, answer the
common questions in one or two calls, recover from a mistake, and say what the numbers are?

## 1. Findings on 2.1.0

| Area | Finding |
|---|---|
| Finding places | Tools needed exact district names or coordinates. There was no way to search a name, list a state's districts, find a facility by code or turn a coordinate into a district. A misspelt or ambiguous name ended the conversation. |
| National tables | The Stage 4 and access tables already answer "which districts are best/worst at X", "compare these candidate districts", "which port for this district", "who does this port or MMLP serve within N hours". None of them was reachable: only one district at a time through the scorecard. |
| Villages | Village distances were only visible as a map. "Which villages in Gaya are more than 25 km from a station?" had no answer. |
| Facilities | Only "nearest to a point". No listing by type, state, NH number or category. |
| Routes | Tolls were a distance-based count (one plaza per 65 km), not the plazas on the route, although 1,585 OSM toll plazas and full route geometry exist. No way to compare several origins and destinations. |
| Maps | Village maps only; no district-level map of any metric. Village PNGs lacked the indicative-boundary note required for Survey of India boundaries. |
| Protocol | No server instructions, resources, prompts or tool titles. Every input error returned the same fixed message, so the assistant could not tell what to fix. |
| Answer quality | Some modelled road routes are far longer than the straight line (below), and nothing told the assistant so. |

### Long modelled routes

Comparing each district's modelled road distance with the straight line to the same facility (Stage 4 run11):

| Facility | Median ratio | Districts with road > 3x straight and > 100 km longer |
|---|---|---|
| Nearest port | 1.45 | 32 |
| Gati Shakti cargo terminal | 1.62 | 51 |
| ICD | 1.52 | 47 |
| MMLP | 1.56 | 76 |
| Air cargo airport | 1.52 | 38 |
| Expressway | 1.58 | 46 |
| Land-border ICP | 1.42 | 15 |
| Railway station | 1.38 | 19 |
| Toll plaza | 1.43 | 22 |

Many are real: Arunachal and the hill districts, Tripura and Mizoram routing through the Siliguri corridor
(Agartala to Kolkata by road is about 1,600 km), Majuli. Others are gaps in the National Highway graph that force
a detour: North Goa to Mormugao is 546 km modelled for 22 km straight; Alappuzha and Kottayam to Cochin, Chengalpattu
and Kancheepuram to Chennai, Nellore to Krishnapatnam, Narmada to Hazira are 4-6x. Rankings and comparisons
used these figures without comment (North Goa ranked behind inland districts for port access).

## 2. What 2.2.0 adds

| Proposal | Status | Where |
|---|---|---|
| Place search (states, districts, sub-districts, villages, facilities, stations, toll plazas; names, part names, Census 2011 district names, aliases, LGD and other codes) | Done | `gis_search_places` |
| Coordinate to district, sub-district and nearest village | Done | `gis_locate_point` |
| Facility listing by type, state, text and category (14 types) | Done | `gis_list_facilities` |
| Filter for nearest facilities | Done | `gis_find_nearest_facilities` `facility_types` |
| State profile | Done | `gis_get_state_profile`, resource `gis4l://states/{state}` |
| Metric registry (47 district metrics: drive times, road distances, village access shares and medians, population, density, modal saving, port contestability) | Done | `server/models/insight_vocabulary.py`, resource `gis4l://metrics` |
| District ranking | Done | `gis_rank_districts` |
| District comparison (the Phase 1 `DistrictComparisonRequest`/`Response` contract) | Done | `gis_compare_districts` |
| Port options per district (12 major ports, nearest of 22, hinterland, modal split) | Done | `gis_get_port_options` |
| Port and MMLP catchments | Done | `gis_get_facility_catchment` |
| Underserved villages | Done | `gis_find_underserved_villages` |
| Toll plazas matched to the route (the Phase 1 `TollSummary` contract, modelled tariffs) | Done | `gis_route_toll_plazas` |
| Origin-destination drive-time matrix | Done | `gis_distance_matrix` |
| District choropleth | Done | `gis_plot_district_map` (inline PNG; hatched no-data districts; boundary note) |
| Dataset sources and licences | Done | `gis_get_dataset_info`, resources `gis4l://catalog`, `gis4l://licence` |
| Server instructions | Done | `initialize` → `instructions` |
| Resources | Done | metrics, limitations, catalog, licence, version, state template |
| Prompts | Done | `district_logistics_brief`, `port_selection`, `compare_districts`, `underserved_villages`, `route_check` |
| Tool titles | Done | `title` and `annotations.title` on all 23 tools |
| Input-error hints | Done | second content block `Hint: ...`; the first block keeps the fixed contract |
| Long-detour caveat | Done | `caveat` on rankings, comparisons (`DistrictMetricResult.caveat`), port options and matrix cells; count on district maps |
| Boundary note on village PNGs | Done | `plot_villages.MAP_FOOTER` |

Design points:
- The analysis lives in `server/services/logistics_insights.py`, outside the Stage 4 code closure, so the REST API
  and SDK can reuse it. It only reads published tables or calls the existing routing engine.
- The tool vocabulary (metric keys, facility and place types) is in `server/models/insight_vocabulary.py`, which
  imports only Pydantic: `initialize` and `tools/list` still load no pandas or data.
- Distances are geodesic (pyproj); EPSG:7755 only collects candidates (toll matching). Districts are keyed by
  (state, LGD code), else (state, name).
- Search also finds the 75 districts renamed since 2011 by their Census 2011 name (Gurgaon finds GURUGRAM,
  Allahabad finds PRAYAGRAJ), facilities by the alias registry (Nhava Sheva, Kandla), and LGD, sub-district,
  village, station, hub and toll codes.
- Hints name fields and rules, never echo submitted values; hints from analysis errors are messages written in
  this project, and other failures get a fixed "use gis_search_places" note at most.
- OSM often maps one toll plaza as several points (one per carriageway, or split at a district line). Points within
  1.5 km along the route count once and list the others in `also_matched`. Pune to JNPT: 5 raw matches, 3 plazas.

Measured on the committed data with the data loaded (the first routing call builds the graph, about 5 s; the
hosted server builds it at start): route with toll plazas 0.14 s, 4-pair matrix 0.65 s, comparison of 3
districts 0.65 s, point lookup 0.24 s, search under 0.1 s (1.2 s for the first search, which loads the
sub-district table; a village search within a state 0.2 s), India district map 1.4 s, state map 0.2-0.7 s;
listing, ranking, port options and catchments under 0.1 s.

## 3. Not done, and why

| Proposal | Why not now | Suggested approach |
|---|---|---|
| Fix the highway-graph gaps behind the long detours | Done in 2.3.0 (`scripts/fetch/fill_nh_gaps.py`, Stage 4 run13): long-detour districts 188 → 68; the rest are reviewed in `docs/review/nh_long_detours.csv` and enforced by the audit | Remaining: state highways (Kottayam to Cochin) and shortcuts with no loose end (Bhalukpong–Bomdila) |
| `structuredContent` and `outputSchema` | Several clients pass both the text block and the structured copy to the model, doubling every answer's tokens; without an output schema there is little gain | Add once clients prefer `structuredContent`; start with the Phase 1 response models as output schemas |
| Official NHAI toll tariffs | No open, licensed national tariff table | Keep modelled rates; add per-plaza tariffs only from a source with clear terms |
| Door-to-door road routing | Needs the full OSM road network and a routing engine (OSRM or Valhalla), not the strategic NH graph | Separate service; keep the NH graph for national comparisons |
| Rail routing and terminal capacity | No rail graph with freight paths; GCT capacities not published | DFC and rail network routing as a later dataset |
| Facility location (where to put a depot to serve these districts) | Needs district-to-district times; only district-to-facility times are precomputed | p-median over candidate districts using `gis_distance_matrix` (50-pair cap) or a precomputed district matrix |
| Multi-stop routes (VRP) | Out of scope for strategic data | Not planned |
| Reports (PDF/XLSX, `GeneratedReport`) and the corridor planner (`CorridorPlanRequest`) | Contracts exist; rendering and storage need design for the hosted server | Build on the comparison and route tools |
| REST and SDK versions of the new tools | MCP first | Thin routers over `logistics_insights` |
| Population projections | Census 2011 is the only consistent district basis in the repository | Add official projections as a dataset, then a metric |
| `completion/complete` for prompt and template arguments | Small benefit until clients show completions | Complete state and district names from the LGD tables |
| Progress notifications | Only the first routing call is slow (graph build); warm start removes it on the hosted server | Not needed now |
| OAuth for the hosted server | Static per-colleague Bearer tokens fit a small team | Revisit if the server is shared beyond the team |
| Retire `gis_highway_route_and_tolls` | Overlaps `gis_plan_highway_route` and `gis_route_toll_plazas`; colleagues may use it | Deprecate in 3.0; its description now points to the newer tools |

## 4. Notes for clients

- `tools/list` is about 44 KB for 23 tools (roughly 11,000 tokens), most of it the location schemas of the three
  route tools and the 47-metric enums. Clients that load tools on demand (Claude Code's tool search) are not
  affected; others pay it once per conversation.
- The instructions are about 1,200 characters and are added to the assistant's context by clients that support
  them (Claude Code does).
- A good first move for any name is `gis_search_places`; the instructions and the not-found hints say so.
