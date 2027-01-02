---
name: gisindia4logistics
description: >-
  Logistics intelligence for India from the gisindia4logistics MCP server: place search, district
  scorecards, rankings and comparisons, port options and catchments, multi-hub site optimization,
  highway routes with toll plazas, drive-time matrices, freight cost and CO2 emissions by mode,
  underserved villages, and district, village, route or catchment maps, across all 36 States/UTs,
  780 districts and 658,000+ villages.
---

# GISIndia4Logistics skill guide

Use the `gisindia4logistics` MCP tools for questions about logistics, connectivity and freight in India:
where things are, how far and how long, which district or port is better, and where access is poor.

## Pick the tool

| The user wants | Call |
|---|---|
| The exact name or code of a place ("Gurgaon or Gurugram?", "which Aurangabad?") | `gis_search_places` first, then the tool they need |
| What district a coordinate is in | `gis_locate_point` |
| A profile of one district | `gis_get_district_scorecard` (+ `gis_get_port_options` for ports and freight mode) |
| A profile of a state | `gis_get_state_profile` |
| "Which districts are best/worst at ..." | `gis_rank_districts` (metric keys: resource `gis4l://metrics`) |
| Compare candidate locations | `gis_compare_districts` (2-50 districts, optional weights) |
| A map of a metric across districts | `gis_plot_district_map` |
| A map of villages in one district | `gis_plot_villages_map` |
| A map of a highway route with tolls and DFC | `gis_plot_route_map` |
| A drive-time isochrone or port hinterland catchment map | `gis_plot_catchment_map` |
| Villages far from a station, highway, ICD, ... | `gis_find_underserved_villages` |
| Which port for a district; who a port serves | `gis_get_port_options`; `gis_get_facility_catchment` |
| Warehouse / DC hub locations (a good set, not a proven best one) | `gis_optimize_hub_locations` |
| Lists of facilities (ICDs in Gujarat, toll plazas on NH48, NSG2 stations) | `gis_list_facilities` |
| Facilities near a point | `gis_find_nearest_facilities` |
| A route, its time and its toll plazas | `gis_route_toll_plazas` (or `gis_plan_highway_route` for a quick estimate or the route line) |
| Closest of several origins to several destinations | `gis_distance_matrix` |
| Road, rail and eligible DFC costs and CO2 emissions to any of the 22 commercial ports | `gis_calculate_intermodal_freight_cost` |
| Hinterland shares across 22 commercial ports (`scope="major"` for 12 IPA major ports) | `gis_simulate_port_catchment` |
| Sub-district figures | `gis_get_subdistrict_profile`, `gis_get_subdistrict_census` |
| Rail loading, port throughput, road length by year | `gis_get_freight_statistics` |
| Where a number comes from, its licence or vintage | `gis_get_dataset_info` |

The server also has prompts for common jobs (`district_logistics_brief`, `port_selection`, `compare_districts`,
`underserved_villages`, `route_check`) and resources (`gis4l://metrics`, `gis4l://limitations`,
`gis4l://catalog`, `gis4l://licence`, `gis4l://version`, `gis4l://states/{state}`).

## Arguments that trip people up

Route tools take location objects, not strings:
```json
{"type": "district", "district": "Pune", "state": "Maharashtra"}
{"type": "district", "district_code": 490}
{"type": "hub", "hub_type": "port", "name": "JNPT"}
{"type": "hub", "hub_type": "port", "code": "INNSA"}
{"type": "place", "query": "Chakan MIDC", "state": "Maharashtra"}
{"type": "coordinate", "latitude": 18.52, "longitude": 73.86}
```
`hub_type` is required for hubs (port, icd, mmlp, freight_terminal, rail_station, air_cargo, iw_terminal, icp,
fci_depot, cold_chain, mandi).
For a railway station or freight terminal, use its full name or code. A town name alone can point to a different station.
Use `place` for an industrial estate or a known name, alias or code. If the match is ambiguous, use
`gis_search_places` to show the choices and confirm which one the user means.

Toll plazas along a route, for a 20-tonne truck:
```json
{"origin": {"type": "district", "district": "Pune", "state": "Maharashtra"},
 "destination": {"type": "hub", "hub_type": "port", "code": "INNSA"},
 "vehicle_type": "MAV_20T", "buffer_m": 200}
```

Compare districts with custom weights (weights are normalised):
```json
{"districts": [{"district": "Pune", "state": "Maharashtra"}, {"district_code": 484},
               {"district": "Indore", "state": "Madhya Pradesh"}],
 "metrics": ["port_drive_time_hours", "freight_terminal_drive_time_hours", "rail_village_share_10km"],
 "weights": {"port_drive_time_hours": 0.5, "freight_terminal_drive_time_hours": 0.3, "rail_village_share_10km": 0.2}}
```

Rank a state's districts (worst first):
```json
{"metric": "rail_village_share_10km", "state": "Bihar", "order": "worst", "limit": 10}
```

Freight cost by mode defaults to the commercial port with the shortest modelled drive time, and reports
both INR costs and CO2 emissions (`co2_kg_per_ton`, `total_co2_kg`, `co2_savings_*`). The road and rail factors
are those of NITI Aayog & RMI 2021, the DFC factor is an assumption of this project; override them via
`road_co2_g_per_tkm`, `rail_co2_g_per_tkm`, `dfc_co2_g_per_tkm`.
Use `target_port` for a specific port.
```json
{"origin_district": "Indore", "target_port": "Jawaharlal Nehru Port (JNPT/Navi Mumbai)", "payload_tons": 24.0,
 "road_linehaul_rate": 3.60}
```

Multi-hub optimization, route maps and catchment maps (25 tools total):
```json
{"num_hubs": 3, "candidate_pools": ["mmlps", "icds"], "objective": "p_median", "weight_by": "pop_2026_projected"}
{"num_hubs": 1, "custom_candidates": [{"name": "Hosur", "latitude": 12.74, "longitude": 77.83},
 {"name": "Hubballi", "latitude": 15.36, "longitude": 75.12}], "demand_states": ["Karnataka", "Tamil Nadu"]}
{"origin": {"type": "district", "district": "Pune", "state": "Maharashtra"},
 "destination": {"type": "hub", "hub_type": "port", "name": "JNPT"}, "include_tolls": true, "include_dfc": true}
{"mode": "isochrone", "hub_name": "Mundra"}
{"mode": "hinterland", "scope": "commercial", "state": "Gujarat"}
```

Villages far from a railway station, and a village map:
```json
{"state": "Bihar", "district": "Gaya", "facility": "rail_station", "min_distance_km": 25}
{"state": "Bihar", "district": "Gaya", "metric": "dist_rail_station_km", "output_format": "png"}
```

Facilities: `{"facility_type": "toll_plaza", "state": "Gujarat", "category": "48"}` lists plazas on NH48;
`{"facility_type": "icd", "query": "Dadri"}` finds an ICD by name.
Use `industrial_estate` to list or search for industrial parks and estates.

## When a call fails

The first content block is a fixed error (`status`, `code`, `message`). A second block starting with `Hint:`
says what to fix (a missing field, an unknown metric, an unknown state). For `location_not_found`, search
with `gis_search_places` and retry with the exact name or LGD code; for `ambiguous_location`, pick from the
candidates or add the state.

## Say what the numbers are

- Village and facility distances are straight-line (geodesic). Drive times and road distances are modelled
  National Highway routes without congestion, port gates or border waits; not navigation.
- A result with a `caveat` (`long_detour`) has a modelled route over 3x the straight line: hills, water, the
  Siliguri corridor, or a limit of the strategic highway graph. Repeat the caveat; do not present the figure as
  exact.
- Tolls are modelled per-plaza rates, not NHAI or FASTag tariffs. Freight costs use illustrative parameters.
- Port hinterlands come from an uncalibrated gravity model. Population is Census 2011 allocated to current
  districts.
- Some facility points are town or city approximations (`coord_precision`).
- Boundaries follow the Survey of India depiction of India and are indicative. Credit road and toll data to
  © OpenStreetMap contributors (ODbL).
