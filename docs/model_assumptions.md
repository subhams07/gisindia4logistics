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
- origins and destinations are snapped to the nearest node of each graph component within 150 km, and the route uses the best component pair (no forced mainland membership);
- off-network feeder access is modeled at 35 km/h;
- returned route distance sums the selected graph-path edge lengths plus feeder access;
- one-way restrictions, turn restrictions, live traffic, height/weight limits, closures, ferries, and local-road navigation are not modeled.

The modelled toll figure of a route is an estimate from average 65 km spacing, not a count of plazas on the route; the answer names the method. The MCP tool `gis_route_toll_plazas` instead matches the OpenStreetMap toll plazas along the route. Both price a plaza at modelled rates, not official tariffs.

The entry and exit nodes are the nearest compatible ones, chosen before the path is computed. A slightly farther node can therefore give a much shorter route: from New Delhi station to Jaipur the nearest node once gave 379 km where another gave 289 km. Do not read the result as the best door-to-door route.

Appropriate use: national and regional accessibility comparison, high-level logistics scenarios, and analytical screening.

Inappropriate use: dispatch, navigation, statutory route planning, invoicing, or safety-critical decisions.

## 3. Freight-cost scenarios

The freight endpoint compares modeled generalized cost per tonne for road, conventional rail, and—where eligible—Dedicated Freight Corridor movement.

Main assumptions include:

- configurable road line-haul, handling, average toll spacing, and payload;
- rail first-mile trucking, terminal handling, telescopic tariff, commercial speed, and yard detention;
- DFC eligibility by corridor-state membership, with configurable line-haul, handling, speed, and transfer delay;
- inventory holding cost expressed in INR per tonne-hour;
- requested Major Ports use the district-to-port highway matrix for distance and time;
- rail route length is approximated from road distance rather than a complete rail-network path.

Defaults are scenario parameters, not market quotations. Users should override them with dated, cited commercial assumptions and run sensitivity analysis.

## 4. Port hinterland model

The current Huff/Reilly-inspired endpoint computes utility from port throughput capacity and drive-time friction. It then assigns each district to the port with the highest utility.

The parameters (α 0.85 on capacity, β 1.65 on drive time) are **uncalibrated**: the repository has no observed district-to-port cargo flows, and fitting them to port throughput would be circular. The ranking depends almost entirely on the ratio α/β. This table counts the districts (of 781, October 2026) whose primary port differs from the 0.85/1.65 result:

| α \ β | 1.0 | 1.5 | 1.65 | 2.0 | 2.5 |
|---|---|---|---|---|---|
| 0.50 | 2 | 79 | 112 | 158 | 168 |
| 0.85 | 84 | 17 | **0** | 29 | 72 |
| 1.00 | 105 | 54 | 35 | 2 | 35 |
| 1.20 | 134 | 73 | 60 | 28 | 12 |
| 1.50 | 190 | 105 | 92 | 65 | 28 |

Despite the `market_share` field name retained for API compatibility, this is a winner-take-all district assignment—not a fractional probability allocation. Results should be described as assigned hinterland share unless the implementation is upgraded to normalized probabilistic shares.

## 5. Population and accessibility

Current-district population fields combine official Census 2011 values with documented allocations for post-2011 administrative geography. Consult `data/demographic/district_population_estimates.csv` for the method and flags attached to each district.

Village accessibility tables use WGS84 geodesic straight-line distance unless a field explicitly identifies NH graph road distance or drive time.

## 6. Boundary and source limitations

Administrative boundaries are indicative and not authoritative Survey of India boundary certifications. Source licenses, vintages, and redistribution conditions remain attached to each upstream dataset; see `catalog.yaml`, `docs/sources.md`, `DATA_LICENSE.md`, and `docs/legal_compliance.md`.
