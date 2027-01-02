# Requirements shared by 3.2–4.0

[Overview](README.md) · Contract of the planning operations

**State: built in 3.2.0, with gaps in S07** ([details](status.md#shared-requirements)). "Proposed" below means proposed when this was written.
All entry points of the table came in one release, and all four studies also have REST endpoints.

## S01 · Carry one calculation through every interface

Put analysis in [server/services](../../server/services/). Follow [ADR 001](../adr/001-phase1-service-boundaries.md).
The browser, SDK, REST, CLI and any MCP tool pass typed requests to that implementation. The browser may sort
display rows and draw maps. It must request fresh results for changes to rates, eligibility, sites or routes.
Data producers stay independent of the server. Keep shared freight formulas in the existing freight core.

The following names and limits are proposals. Keep current endpoints, envelopes and defaults compatible.
A new operation needs a documented request, successful response, empty result, partial result and error example
before its first public release.

| Entry point | Input | Result | First delivery |
|---|---|---|---|
| `POST /api/v1/planning/freight` | [Freight case](3.2-freight.md) | Price components, rankings and sensitivities | 3.2 SDK, CLI, REST and local form |
| `/atlas` | [Public filters and selections](3.3-atlas.md) | Local browser views of existing services and planning results | 3.3 browser |
| `POST /api/v1/planning/warehouses` | [Candidate and demand records](3.4-warehouses.md) | Ranked site sets and assignments | 3.4 SDK, CLI and local browser |
| `POST /api/v1/planning/resilience` | [Baseline and changes](3.5-resilience.md) | Paired outcomes and affected demand | 3.5 SDK, CLI and local browser |
| `plan_network` | [Local input bundle](4.0-network.md) | Reconciliation, allocations and decision brief | 4.0 local SDK, CLI and loopback browser |

Private planning operations are disabled on shared deployments by default. Never accept a client-supplied server
file path. Public MCP access to user shipment data is outside scope. A local run must work with no external calls.

## S02 · Resolve locations consistently

- Reuse [LocationReference](../../server/models/phase1.py) and the service resolver. Match exact names, codes,
  recognised aliases and former codes. Present ambiguous candidates for selection. Fuzzy search can suggest,
  never silently choose. Reject conflicting identifiers.
- Join current districts by `district_key()` or canonical state and district together. Keep missing LGD codes
  null. Preserve village and subdistrict codes as text. Keep 2011 districts separate from current districts.
  Use the village access reader and join in village-file order.
- Keep station identity through recoding. Retain all baseline stations and detect lost, duplicate or reassigned
  aliases. Keep `hub_code`, external codes and project-local IDs separate. An estate is a candidate area, a
  station is a location, and neither proves availability of a warehouse or cargo service.
- Record whether a point represents a district, verified site, approximate facility or user pin. Preserve source
  precision. An unverified point cannot acquire site precision from a successful route. A routable input needs
  valid coordinates or a resolvable reference. An island with no land connection remains visible as unavailable.

## S03 · Make every answer reproducible

Return the following fields in each new analytical result. The version of this proposed contract is `planning.v1`.
A comparison always includes a baseline. The service returns the effective assumptions after defaults and overrides.

| Field | Required meaning |
|---|---|
| `schema_version`, `operation`, `run_id` | Contract version, operation name and opaque ID for this execution |
| `metadata` | Existing [response metadata](../adr/005-response-versioning.md), including package, data and model versions, generation time, vintages and limitations |
| `provenance` | Relevant source IDs, Stage 4 run ID when used, graph fingerprint when routed, reference date, rate sources and solver settings when applicable |
| `inputs` | Normalised public inputs and units. For private results use local IDs and counts in the summary. Keep full inputs only in the private run bundle |
| `cases[]` | Unique `case_id`, baseline reference, effective changes, status, result rows, totals and exclusions. Each changed case starts from the same baseline |
| `warnings[]` | Stable code, affected case or row, meaning, effect on the decision and a suggested check |

Use `complete` when all requested units are evaluated, `partial` when some cannot be evaluated and `unavailable`
when none can. A known service restriction is an evaluated exclusion. A proven infeasible optimisation has a
separate solver status. Never fill a missing cost, route, population or observation with zero.

Save a local UTF-8 JSON run bundle with the normalised request and result. CSV downloads include stable row keys,
units in column names, case IDs, eligibility and warning codes. Include the run metadata alongside the tables.
Prevent spreadsheet formula execution in exported text fields. Preserve exact identifiers in JSON. A printed
brief includes the question, baseline, alternatives, evidence gaps, date and units. On re-opening a run with
different input versions, show the saved result as historical and offer an explicit rerun under a new ID.

## S04 · Compare like with like

Use hours, geodesic kilometres, metric tonnes and INR. State the period for all volume, capacity and fixed costs.
Compute at source precision. Round at display, show exact ties and use stable identifiers to order equal rows.
For a comparable metric, `delta = scenario − baseline`. Percentage change is null for a zero or missing baseline.
Return absolute change whenever both values exist. Label a gain as a saving only for the same work and cost scope.

Distinguish a measured value, model output, default, user assumption and missing observation in the result.
A rank is conditional on eligible alternatives. Show excluded choices and reasons. A quality warning must remain
attached in the table, map, printout and export. Never infer shipments from population or gravity probabilities.

## S05 · Handle routes and maps safely

Use the [routing service](../../server/services/routing_service.py), a consistent graph snapshot and bounded
source batches. Keep the four-candidate, component-aware routing policy. The public distance matrix keeps its
existing ten-per-side and 50-pair limits. Larger jobs need a separate batched service with progress and cancellation.
Do not build a dense nationwide all-pairs matrix. Keep public and private caches separate.

- Report geodesic distances and equal-area areas per [project rules](../../AGENTS.md). GeoJSON uses WGS84
  longitude then latitude. Distinguish straight-line proximity, modelled highway time, approximated rail distance
  and hypothetical links. Show a caveat when road distance exceeds both three times the straight line and the
  straight line plus 100 km. Never promote routing-only connectors to National Highways.
- Use the project’s Survey of India political boundaries throughout. Show Aksai Chin and Gilgit-Baltistan in Ladakh,
  Mirpur and Muzaffarabad in Jammu and Kashmir, and Arunachal Pradesh in full. Exclude defence features. Every
  map and map export carries attribution, date, legend and “Indicative boundaries”. See [compliance](../legal_compliance.md).
- Preserve geometry checks after simplification and on re-read. No outside basemap may substitute different
  administrative boundaries. Use the locked village renderer for village maps.

## S06 · Protect private inputs and recover from failure

Run private imports on the user's machine. Do not send coordinates, rates, shipments, identifiers or files to
analytics, hosted geocoders, AI services or third-party tiles. Keep access logs free of request bodies and sensitive
query parameters. Use temporary working storage isolated by run. Clear it on completion, cancellation or failure.
Only an explicit local save creates a durable private bundle. A restart must clean abandoned temporary work.
Do not commit private fixtures, runtime output or credentials.

Validate the complete input before expensive work. Refuse oversize requests with the observed count, allowed
limit and corrective action. Invalid requests use the [existing error contract](../../server/services/error_contract.py)
through [installed handlers](../../server/error_handlers.py). Keep candidate fields allowlisted. Include safe row
numbers and field names for file errors. Never echo a private value. Distinguish missing data from a disconnected
route. An interrupted run cannot replace the last complete result.

## S07 · Verify a release

| Check | Acceptance evidence |
|---|---|
| Repeatability | Two runs with the same inputs, versions and settings give the same deterministic rows after excluding timestamps and run IDs. A time-limited solver reports its bounds and termination separately |
| Interface parity | Shared fixtures match for all enabled clients, including units, eligibility, unrounded ordering and warnings. Existing 3.1 calls keep their behaviour |
| Identity and errors | Bilaspur requires disambiguation. Delhi’s Nazul works without an LGD code. AWB still resolves to its recoded station. An island has no fabricated mainland route. Invalid values and private text never leak in errors |
| Usability | Keyboard access, readable focus and text alternatives for every chart or map. Test narrow and desktop layouts, missing data, failed requests, cancellation and retry |
| Scale | Record machine, dataset, cold and warm elapsed time, peak memory and case size. Exercise the published limit and one over it. Show bounded failure rather than truncating results |
| Regression | Run the full Python suite, pandas 2 and 3 parity checks for changed tables, and the fast audit. Record local evidence if CI is unavailable |
| Data publication | Follow [AGENTS.md](../../AGENTS.md) and [data licensing](../../DATA_LICENSE.md). Add source, licence, vintage and quality to the catalogue. Audit official totals, geometry, state, IDs, station retention and twin files. Regenerate the complete Stage 4 set if any hashed input or producer changes, compare changes before publication, then run the full audit with zero failures, refresh the version manifest and affected figures |
| MCP and packaging | If a tool name, schema or description changes, refresh the tests, manual, README and skill, repeat the [blind selection and payload evaluation](../review/mcp_tool_eval_2026-12.md), and retain lightweight startup. Keep replies below about 25,000 tokens and inline PNGs below 1 MB. Verify the read-only, unprivileged Linux image, authenticated HTTP smoke test and tools before a release |

Keep generated user scenarios out of `data/analysis/`. Only the Stage 4 publication procedure writes the seven
official outputs. Release tags and deployment changes remain with the maintainer.

### Proposed performance tests

Benchmark one local user on a documented four-core, 16 GB machine, with the graph and data already loaded.
Record the actual hardware, software and data versions. Report cold start separately. These are pilot targets
to test and revise with measurements. They carry no hosted availability commitment.

| Workload | Initial target | If the target is missed |
|---|---|---|
| One district, 22 ports, baseline plus five rate cases using the published matrix | 95th percentile under 3 seconds across 20 runs | Check repeated dataset reads and per-port routing before adding caches |
| Atlas exploration | See [A01 and A08](3.3-atlas.md) | Measure transfer size and rendering separately. Retain a usable table |
| Up to 5,000 site–demand pairs | Show progress within 2 seconds, update at each batch and honour cancellation by the next batch. Re-select sites on a cached matrix in under 2 seconds | Record route and selection time separately and lower the advertised input limit if necessary |
| One infrastructure change | Show preparation, affected pairs, rerouting and comparison stages. Keep peak process memory below 8 GB on the reference workload | Reduce routing batch size. Retest isolation and avoid copying the full graph per origin |
| One 4.0 study | Default solver budget of 120 seconds per case. Return solve status, best feasible result if any, gap when available and elapsed time | Report a limit explicitly. Preserve the baseline and offer a user-controlled rerun with a different budget |
