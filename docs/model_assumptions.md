# Analytical model assumptions and limitations

This document describes what the service calculates. It is not a validation certificate, commercial quotation, or official transport model.

## 1. Nearest-facility proximity

`GET /api/v1/hubs/nearest` and the equivalent SDK/MCP operation calculate WGS84 geodesic straight-line distance between the query coordinate and facility coordinates.

They do not calculate road distance, border crossing feasibility, ferry access, operating hours, vehicle restrictions, or travel time.

## 2. National Highway routing

The route engine is a strategic accessibility model built from the committed highway layer: National Highways and National Expressways, plus `gap_fill` rows of other real roads that join the network and shorten its longest detours.

Current assumptions:

- network geometry is projected to EPSG:7755; edge lengths are WGS84 geodesic;
- modeled speeds are 90 km/h for motorway, 70 km/h for trunk, 55 km/h for primary, and 50 km/h for unclassified fallback edges;
- nearby disconnected nodes may be bridged at up to 350 m and modeled at 35 km/h;
- real network edges take precedence over synthetic bridges;
- origins and destinations are snapped to up to four nearby nodes of each graph component within 150 km, and the route uses the pair with the shortest total time, feeder legs included (no forced mainland membership);
- off-network feeder access is modeled at 35 km/h;
- returned route distance sums the selected graph-path edge lengths plus feeder access;
- one-way restrictions, turn restrictions, live traffic, height/weight limits, closures, ferries, and local-road navigation are not modeled.

The modelled toll figure of a route is an estimate from average 65 km spacing, not a count of plazas on the route; the answer names the method. The MCP tool `gis_route_toll_plazas` instead matches the OpenStreetMap toll plazas along the route. Both price a plaza at modelled rates, not official tariffs.

Only a few nearby nodes are tried, and the feeder leg to each is a straight line, not a mapped road. Do not read the result as the best door-to-door route.

Appropriate use: national and regional accessibility comparison, high-level logistics scenarios, and analytical screening.

Inappropriate use: dispatch, navigation, statutory route planning, invoicing, or safety-critical decisions.

## 3. Freight-cost scenarios

The freight endpoint compares modeled generalized cost per tonne for road, conventional rail, and—where eligible—Dedicated Freight Corridor movement.

Main assumptions include:

- configurable road line-haul, handling, average toll spacing, and payload;
- rail first-mile trucking, terminal handling, telescopic tariff, commercial speed, and yard detention;
- DFC only where a corridor station lies within 150 km of the origin and the port is on the Western DFC or its Gujarat feeder lines (JNPT, Mumbai, Kandla, Mundra, Pipavav, Hazira, Dahej). The Eastern DFC ends at Sonnagar in Bihar, about 490 km from Kolkata, so freight to Kolkata gets no DFC price. If station data is missing, the model falls back to corridor states;
- station distances use the 52 located entries in the [DFC sample](sources.md#station-locations-and-codes). Eight have site evidence and 44 have approximate coordinates. Two records with pending coordinates are excluded. 21 of the approximate entries are not in the official station list and matter for the price of 62 districts. Confirm the station and access route before using an estimate.
- the truck leg to the DFC station is charged at the straight-line distance × 1.4 (the median ratio of road to straight-line distance over 554 districts) and at the feeder rate and handling of conventional rail;
- a port is a rail terminal, so it needs no last-mile truck. For a shipment between two inland places the truck leg at the destination is charged as well, for rail and for DFC, which makes the cost the same in both directions;
- `break_even_distance_km` is the first distance where rail or the DFC costs no more than road. It is `0` if that holds at the origin and `null` if it never holds.
- inventory holding cost expressed in INR per tonne-hour;
- all 22 commercial ports use the district-to-port highway matrix for distance and time. Omitting the destination selects the port with the shortest modelled drive time.
- rail route length is approximated from road distance rather than a complete rail-network path;
- the hours of rail and DFC are those of the train and of the yard (by default 12 h, on the DFC 3 h). The truck leg to the terminal costs money in the model but no time, so the hours are a lower bound: at 35 km/h a leg of 100 km adds about 3 hours.

### Freight CO2 emissions

The freight cost engine computes per-tonne and total-shipment emissions in kg CO2. Road and conventional rail use factors from **NITI Aayog & Rocky Mountain Institute (RMI), *Fast Tracking Freight in India* (June 2021)**. The DFC factor is a model assumption. All three are configurable.

| Parameter | Default (g CO2 / tonne-km) | Basis |
|---|---|---|
| `road_co2_g_per_tkm` | **101.0** | Road HDV diesel freight (NITI Aayog & RMI 2021) |
| `rail_co2_g_per_tkm` | **11.5** | Conventional Indian Railways freight (NITI Aayog & RMI 2021) |
| `dfc_co2_g_per_tkm` | **9.5** | Electrified heavy-haul double-stack DFC (model assumption) |

Feeder truck legs (first-mile and, for inland-to-inland trips, last-mile) are charged at `road_co2_g_per_tkm`:

- Road: `road_km × road_co2_g_per_tkm / 1000` kg CO2/tonne
- Conventional rail: `(rail_km × rail_co2_g_per_tkm + (first_mile_km + last_mile_km) × road_co2_g_per_tkm) / 1000` kg CO2/tonne
- DFC: `(dfc_km × dfc_co2_g_per_tkm + (dfc_first_mile_km + dfc_last_mile_km) × road_co2_g_per_tkm) / 1000` kg CO2/tonne

`co2_savings_kg_per_ton` and `co2_savings_pct` are the CO2 of road trucking minus that of the lowest-cost mode. They are `0.0` when road is the cheapest and negative when the cheapest mode emits more than a truck, which custom rates or factors can bring about (no published district does). Defaults are scenario parameters, not audited corporate carbon accounting factors; override them with carrier- or corridor-specific factors for reporting. The road and rail factors are those of the report above; the DFC factor is an assumption of this project.

Defaults are scenario parameters, not market quotations. Users should override them with dated, cited commercial assumptions and run sensitivity analysis.

## 4. Port hinterland model

The current Huff/Reilly-inspired endpoint computes utility from port throughput capacity and drive-time friction. It then assigns each district to the port with the highest utility.

Two port universes are supported via `scope`:

- **`scope="commercial"` (default):** all **22 commercial ports** — the 12 IPA major ports (cargo of FY 2023-24 in MMT, as in `data/freight/port_throughput_annual.csv`) plus the 10 non-major commercial ports listed below.
- **`scope="major"`:** the **12 IPA major ports** only (legacy baseline).

### Non-major commercial port capacity baselines (`NON_MAJOR_PORT_DATA`)

| Port | Matrix Column | Baseline (MMT) | Source / Notes |
|---|---|---|---|
| Mundra Port | `drive_hours_to_mundra` | **180.0** | APSEZ FY24 official cargo volume (FY25: 200.7 MMT) |
| Krishnapatnam Port | `drive_hours_to_krishnapatnam` | **59.0** | APSEZ FY24 official (FY25: 55.0 MMT) |
| Dhamra Port | `drive_hours_to_dhamra` | **43.0** | APSEZ FY24 official (FY25: 46.0 MMT) |
| Gangavaram Port | `drive_hours_to_gangavaram` | **37.0** | APSEZ FY24 official |
| Hazira Port | `drive_hours_to_hazira` | **26.0** | APSEZ FY24 official (FY25: 27.4 MMT) |
| Pipavav Port | `drive_hours_to_pipavav` | **12.5** | GPPL FY24 official: 808,464 TEUs × **10.5 t/TEU** (~8.49 MMT) + 2.71 MMT dry bulk + 1.29 MMT liquid bulk |
| Karaikal Port | `drive_hours_to_karaikal` | **12.0** | APSEZ FY24 official (FY25: 12.9 MMT) |
| Kattupalli Port | `drive_hours_to_kattupalli` | **12.0** | APSEZ FY24 official (FY25: 14.1 MMT) |
| Dahej Port | `drive_hours_to_dahej` | **10.3** | [APSEZ 2024–25, Dahej](https://connect.adani.com/annual_report/2025/apsez/ports.html) reports cargo handled at its facility. Its installed capacity is 16 MMT. |
| Vizhinjam International Seaport | `drive_hours_to_vizhinjam_international_seaport` | **10.5** | Phase 1 designed capacity equivalent (1.0 M TEU × **10.5 t/TEU**; commercial ops began Dec 2024; FY26 full year 1.296 M TEU) |

Container-to-tonnage conversions use **10.5 metric tonnes per TEU**. In `simulate_port_gravity`, passing `custom_port_capacities` for non-major ports remains accepted in `scope="major"` for backwards compatibility.

Vizhinjam uses design capacity. The other ports use annual cargo handled or an estimate based on it. The seven APSEZ values for 2023–24 are rounded to the nearest million tonnes.

**Dahej covers one operator.** The [port register](../data/logistics_hubs/ports.csv) identifies PRT-016 with Adani Ports. The baseline uses its 10.3 MMT for 2024–25. The Gujarat Maritime Board reports a wider total for Dahej of 36.08 MMT that year and 36.01 MMT in 2023–24 ([Ministry of Ports, Shipping and Waterways, Table 19](https://www.shipmin.gov.in/sites/default/files/BPS%202024-25_compressed.pdf#page=42)). Using the wider figure at a single terminal changes the model's geographic scope.

For a sensitivity check, use `custom_port_capacities={"Dahej Port": 36.08}` with the default 22 ports. Dahej moves from first in one district (Bharuch) to first in seven. Anand, Chhotaudepur, Kheda, Narmada, Panch Mahals and Vadodara move to it from Deendayal, Mundra or Hazira. It moves from second in no district to second in seven. Three districts change hinterland category. These are changes in model rankings. The calculation observes no cargo flows.

The parameters (α 0.85 on capacity, β 1.65 on drive time) are **uncalibrated**: the repository has no observed district-to-port cargo flows, and fitting them to port throughput would be circular. The ranking depends almost entirely on the ratio α/β. These tables count the districts, of the 776 with a road to a port, whose most likely port differs from the 0.85/1.65 result (Stage 4 run 28, 2027-01-02).

All 22 commercial ports (`scope="commercial"`):

| α \ β | 1.0 | 1.5 | 1.65 | 2.0 | 2.5 |
|---|---|---|---|---|---|
| 0.50 | 5 | 117 | 162 | 269 | 374 |
| 0.85 | 93 | 26 | **0** | 42 | 112 |
| 1.00 | 123 | 62 | 43 | 5 | 58 |
| 1.20 | 168 | 83 | 69 | 42 | 13 |
| 1.50 | 223 | 123 | 106 | 75 | 42 |

The 12 major ports only (`scope="major"`):

| α \ β | 1.0 | 1.5 | 1.65 | 2.0 | 2.5 |
|---|---|---|---|---|---|
| 0.50 | 3 | 84 | 119 | 210 | 248 |
| 0.85 | 65 | 16 | **0** | 30 | 79 |
| 1.00 | 82 | 45 | 28 | 3 | 43 |
| 1.20 | 115 | 58 | 51 | 28 | 9 |
| 1.50 | 155 | 82 | 71 | 54 | 28 |

With more ports close together the answer is less certain: with α 0.85, a β of 2.0 instead of 1.65 changes the port of 42 districts among 22 ports and of 30 among 12. Read the result as "which ports compete here", not as a share of cargo.

The batch table (`district_port_hinterland_catchment.csv`) records normalized fractional Huff probabilities (`primary_port_probability`, `secondary_port_probability`, `contestability_index`). The live port-gravity simulation endpoint (`/api/v1/simulate/port-gravity` / `simulate_port_catchment`) aggregates winner-take-all primary-port district counts and captured population; despite the `market_share_districts_pct` field name retained for API compatibility, it reports assigned primary-port shares rather than fractional probability-weighted district splits.

## 5. Population and accessibility

Census 2011 counted 640 districts; there are 780 today. `scripts/analyze/allocate_population.py` gives each current district its 2011 residents in the first of these ways that applies. The column `method` of `data/demographic/district_population_estimates.csv` says which.

| `method` | Districts | How | How good |
|---|---:|---|---|
| `village_census` | 153 | Nine states (Arunachal Pradesh, Assam, Himachal Pradesh, Jammu and Kashmir, Ladakh, Manipur, Meghalaya, Mizoram, Nagaland) whose village files carry the Census residents of every village: the sum of the villages that lie in the district with most of their land | The Census figures of the villages; each state's sum is within 0.03% of its Census total. The map decides which district a village is in: of 109 districts that were divided, 15 are more than 10% off the villages LGD lists for them and 4 more than 20% (Bajali, South Salmara, Niuland, Siang); the median is 1.4% |
| `census2011` | 408 | The district continues one 2011 district: the outlines agree by at least 90% both ways and no sub-district moved | The Census figure |
| `subdistrict_census` | 205 | Sum of the 2011 sub-districts that lie in the district today, for at least nine tenths of its residents | Within 0.1% of published figures where the district consists of whole sub-districts; where one was divided it can be far off, see below |
| `land_share` | 14 | Residents the Census lists under no sub-district that still exists (towns in West Bengal, blocks in Tripura), shared out by town land and other land | Within 10% in West Bengal, up to a third off in Tripura |

The villages come first also where a district looks unchanged, because villages did move: 72 of Upper Subansiri are in Kamle today. For the 41 districts of the nine states that by their outlines continue one 2011 district, the sum differs from the Census figure by 0.004% (median) and by 4.8% at most (Kiphire: 70,476 against 74,004).

A sub-district that was itself divided after 2011 counts whole where the old one lies. That is the main error of `subdistrict_census`, and it can be large. In the nine states the method can be compared with the sums of villages: of their 110 divided districts half are less than 4.7% off, one in three is more than 10% off and nearly one in four more than 20%. Sub-districts were divided more often there than elsewhere. Four districts of Tamil Nadu show it too. Their own pages (read on 2027-01-01) give for 2011:

| District | Its own page | Here | Difference |
|---|---:|---:|---:|
| [Chennai](https://chennai.nic.in/) | 6,748,026 | 7,355,047 | +9% |
| [Chengalpattu](https://chengalpattu.nic.in/) | 2,556,244 | 1,635,993 | -36% |
| [Kallakurichi](https://kallakurichi.nic.in/) | 1,347,191 | 1,694,258 | +26% |
| [Viluppuram](https://viluppuram.nic.in/) | 2,071,179 | 1,764,615 | -15% |

These pages are not used: they do not say how the figures were made, and the last two do not add up to their 2011 district. If a decision depends on the residents of a new district, ask its administration for the Census figures of its present taluks.

Two checks of the whole method (2026-12-30). Against published 2011 figures of new districts: 22 in Telangana are 0.5% off (median; 15% before 3.2.0) and 23 in Andhra Pradesh, Maharashtra, Tripura and West Bengal 0.6% (29% before). Against the sums of villages in the nine states that have them, where sub-districts were divided most often: the divided districts are 4.7% off (median; the former area and village shares were 16% off).

The sum is the Census total, 1,210,854,977, and every state adds up to its own Census total (states divided or joined after 2011 together). Three districts carry no residents: Mirpur and Muzaffarabad, which Census 2011 did not enumerate, and Nazul, the bed and banks of the Yamuna in Delhi, whose few residents are counted in the districts on both sides.

`pop_2026_projected` shares the official projection of each state (MoHFW, 2020 report) out in proportion to 2011. It assumes that all districts of a state grow alike, so it is too low for growing cities and too high for the countryside around them.

Village accessibility tables use WGS84 geodesic straight-line distance unless a field explicitly identifies NH graph road distance or drive time.

## 6. Planning studies

The operations under `server/services/planning/` answer a stated question from the data above and from what the user enters. They compare choices under the stated assumptions; none of them is a forecast, a quotation or a check that a service can be booked.

**Freight comparison.** The baseline uses the published district-port matrix and the freight model of section 3, so it reproduces the published cheapest mode of all 776 districts with a road to a port.

- The published model charges at most 100 km of trucking to the rail terminal. In 538 districts the listed terminal is further away. `feeder_policy="listed_distance"` charges the whole distance; that alone turns 82 districts from rail to road (24 of them in Madhya Pradesh). Neither is known to be what a particular exporter pays.
- Rail distance is taken from the road distance, not from a rail route.
- Volume multiplies the price per tonne. There are no volume discounts and no empty returns.
- A public notice that a terminal opened says nothing about which cargo, customers or destinations it serves. Rail therefore stays "verify service" until a document covers those too.
- "Within 5%" is a reminder to look at the second choice, not a confidence interval.

**Warehouse location.** Maximum coverage without capacities: a site within the time limit serves all of a customer's demand. All combinations are checked (up to 20 candidates and three openings), so the set shown is the best for the sites entered. Land, rent, stock and delivery rounds are not considered.

**Resilience.** One event per case. Traffic does not react: closing a road moves the listed trips to their next best route at free-flow speeds, without congestion on it. A closed section also closes the other carriageway beside it (a line with the same road number, or without number and name) and the assumed junction links that would let a route slip past. A road with another number beside it stays open, and the study warns when it runs along half of the closed length or more. A proposed road joins the network only at the interchanges entered. An interchange can also be a nearer way onto the old road than the baseline has; that alone is not counted, only what the new road saves. A new terminal changes truck access only; a cost effect appears only when the user supplies the onward service and its rates.

**Monthly network plan.** One month, known demand, rates and capacities as entered, at most one warehouse between origin and destination. The solver returns "proven optimal" only when it has closed the gap; when it runs out of time, the plan is labelled as the best found so far with its gap. The recorded assignment is replayed first, and a plan that serves less than it is not reported as a saving.

**Hub optimizer** (`/simulate/hub-locations`). A greedy search improved by exchanges, over highway hours with straight-line entry legs. Each district counts by its residents or, if asked, as one. It returns a good set, not a proven best one, and leaves demand without a road out of its percentages.

## 7. Boundary and source limitations

Administrative boundaries are indicative and not authoritative Survey of India boundary certifications. Source licenses, vintages, and redistribution conditions remain attached to each upstream dataset; see `catalog.yaml`, `docs/sources.md`, `DATA_LICENSE.md`, and `docs/legal_compliance.md`.
