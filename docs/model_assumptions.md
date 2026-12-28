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
- the truck leg to the DFC station is charged at the straight-line distance × 1.4 (the median ratio of road to straight-line distance over 554 districts) and at the feeder rate and handling of conventional rail;
- a port is a rail terminal, so it needs no last-mile truck. For a shipment between two inland places the truck leg at the destination is charged as well, for rail and for DFC, which makes the cost the same in both directions;
- `break_even_distance_km` is the first distance where rail costs no more than road. It is `0` if that holds at the origin and `null` if it never holds.
- inventory holding cost expressed in INR per tonne-hour;
- all 22 commercial ports use the district-to-port highway matrix for distance and time. Omitting the destination selects the port with the shortest modelled drive time.
- rail route length is approximated from road distance rather than a complete rail-network path.

Defaults are scenario parameters, not market quotations. Users should override them with dated, cited commercial assumptions and run sensitivity analysis.

## 4. Port hinterland model

The current Huff/Reilly-inspired endpoint computes utility from port throughput capacity and drive-time friction. It then assigns each district to the port with the highest utility.

The parameters (α 0.85 on capacity, β 1.65 on drive time) are **uncalibrated**: the repository has no observed district-to-port cargo flows, and fitting them to port throughput would be circular. The ranking depends almost entirely on the ratio α/β. This table (measured on the pre-PR #8 781-district table; current layer has 780 districts) counts districts whose primary port differs from the 0.85/1.65 result:

| α \ β | 1.0 | 1.5 | 1.65 | 2.0 | 2.5 |
|---|---|---|---|---|---|
| 0.50 | 2 | 79 | 112 | 158 | 168 |
| 0.85 | 84 | 17 | **0** | 29 | 72 |
| 1.00 | 105 | 54 | 35 | 2 | 35 |
| 1.20 | 134 | 73 | 60 | 28 | 12 |
| 1.50 | 190 | 105 | 92 | 65 | 28 |

The batch table (`district_port_hinterland_catchment.csv`) records normalized fractional Huff probabilities (`primary_port_probability`, `secondary_port_probability`, `contestability_index`). The live port-gravity simulation endpoint (`/api/v1/simulate/port-gravity` / `simulate_port_catchment`) aggregates winner-take-all primary-port district counts and captured population; despite the `market_share_districts_pct` field name retained for API compatibility, it reports assigned primary-port shares rather than fractional probability-weighted district splits.

## 5. Population and accessibility

Current-district population fields combine official Census 2011 values with documented allocations for post-2011 administrative geography. Consult `data/demographic/district_population_estimates.csv` for the method and flags attached to each district.

Village accessibility tables use WGS84 geodesic straight-line distance unless a field explicitly identifies NH graph road distance or drive time.

## 6. Boundary and source limitations

Administrative boundaries are indicative and not authoritative Survey of India boundary certifications. Source licenses, vintages, and redistribution conditions remain attached to each upstream dataset; see `catalog.yaml`, `docs/sources.md`, `DATA_LICENSE.md`, and `docs/legal_compliance.md`.
