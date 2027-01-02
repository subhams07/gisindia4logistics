# Pilot and verification plan

[Overview](README.md) · [Freight comparison](3.2-freight.md) · [Shared checks](shared.md)

**State.** The model checks run with the tests (`tests/test_planning_freight.py`) and hold on Stage 4 run 30 as on run 22. Run 30
moved some facilities, which changed the rail price of 3 districts and the corridor price of 30, but no figure on this page.
The field work at the end has not started.

**Purpose.** Establish whether a planner can reproduce a quote shortlist, identify fragile assumptions and
verify service availability. The reference calculations below are reproducible model checks. The field checks
are proposed work. No carrier quote, booking or real shipment is implied.

## Ten cases to investigate

Use the published district representative point, the fastest port by modelled road time and the default 3.1
rates for the first replay. Keep that port fixed in the full-distance test. Rail means conventional rail.
The kilometre column is the modelled road distance to the listed freight terminal, even on rows where the
winning mode is road or DFC. The DFC feeder uses a separate station calculation.

| Case | State and district | LGD | Fixed port | Terminal km | Published → full distance | What to check |
|---|---|---:|---|---:|---|---|
| P01 | Madhya Pradesh · Bhopal | 396 | Dahej | 363.8 | Rail → Road | Investigate nearer loading points and the feeder threshold |
| P02 | Madhya Pradesh · Indore | 410 | Dahej | 357.9 | Road → Road | Compare candidate western ports and a 15% road line-haul increase |
| P03 | Madhya Pradesh · Gwalior | 407 | Dahej | 241.0 | DFC → DFC | Verify DFC access and repeat with DFC excluded |
| P04 | Madhya Pradesh · Jabalpur | 411 | Dahej | 302.6 | Rail → Rail | Retain a narrow cost lead without overstating certainty |
| P05 | Madhya Pradesh · Rewa | 424 | Kolkata / Haldia | 223.0 | Rail → Rail | Compare a faster eastern port with western DFC alternatives in a separate run |
| P06 | Maharashtra · Pune | 490 | JNPT | 56.3 | Road → Road | Short-haul control. The feeder cap should have no effect |
| P07 | Bihar · Gaya | 196 | Kolkata / Haldia | 105.5 | Road → Road | Confirm this destination has no DFC price |
| P08 | Punjab · Ludhiana | 36 | Deendayal | 25.8 | DFC → DFC | Compare a second eligible port and verify DFC handling conditions |
| P09 | Uttar Pradesh · Kanpur Nagar | 157 | Kolkata / Haldia | 110.2 | Rail → Rail | A separate all-port screen favours Dahej under default assumptions. Check cargo and onward feasibility |
| P10 | Telangana · Hyderabad | 507 | Krishnapatnam | 129.1 | Rail → Rail | The full-distance margin is less than ₹1/t. Display a near tie even when rounded rupee values match |

Use P01–P08 to refine the product. Keep P09 and P10 as regression challenges. If calibrating rates, obtain
**new** held-out observations with no role in selecting parameters. These published cases are unsuitable as
blind evidence of predictive accuracy.

## How to reproduce the model checks

Pin the [Stage 4 run](../../data/analysis/producer_manifest.json) (number 22 when this was written) and its input and code hashes. Use
[travel times](../../data/analysis/nh_district_travel_time_summary.csv), the [port matrix](../../data/analysis/nh_district_port_matrix.csv)
and [published mode costs](../../data/analysis/district_freight_modal_split.csv). Join one to one on state
and district and verify LGD where present. Keep island records for the completeness check.

1. Verify 780 matched districts, 776 with mainland access and four island exclusions. Recompute each published
   default from [the cost core](../../scripts/analyze/freight_cost_core.py) using the modelled terminal road
   distance and [district DFC station distance](../../scripts/analyze/producer_io.py). Check the winning mode
   and each available unit cost to the published precision of ₹0.10/t.
2. For the port experiment, evaluate each of the 22 [commercial port columns](../../scripts/analyze/port_hinterland_model.py)
   using its own distance, time and DFC eligibility. Take the lowest available mode cost **within each port**,
   then sort distinct ports. With all commercial ports allowed, 48 of 776 origins have a lowest-cost port that
   takes longer by road than the fastest one. (It differs from the published nearest port in 53: five of them have two
   ports at the same published time.) In 363 districts the second port costs at most 1.05 times the first.
   These 17,072 comparisons assume no further commercial restrictions.
3. For the independent feeder experiment, **hold the original target port fixed**. For listed distance `d`
   and cap `c`, add `4.20 × (min(d, c) − min(d, 100))` INR/tonne to the published conventional rail cost.
   For the full-distance case, use `d` instead of `min(d, c)`. Keep road, DFC and all other charges fixed.
   Compare unrounded costs, excluding unavailable modes. The published CSV provides a separate rounded check.
4. Record the counts below. If a future data version differs, investigate source changes before replacing the
   reference. These numbers were worked out on run 22; run 30 gives the same.

| Feeder policy | Road | Rail | DFC | Changes from published | Changes in Madhya Pradesh |
|---|---:|---:|---:|---:|---:|
| Published 100 km cap | 252 | 385 | 139 | 0 | 0 |
| 150 km cap | 285 | 352 | 139 | 33 | 6 |
| 200 km cap | 312 | 325 | 139 | 60 | 11 |
| Full listed distance | 334 | 303 | 139 | 82 | 24 |

The listed truck leg exceeds 100 km in 538 mainland districts. P01 illustrates why that matters.
At Bhopal the register points to Kalmeshwar, 363.8 modelled road km away. Published rail cost is
₹2,348.2/t against ₹2,756.0/t for road. The additional 263.8 km cost ₹1,107.96/t, bringing rail to
approximately ₹3,456.2/t. The alternatives tie around 197.1 km. Neither assumed distance proves how
far a particular exporter trucks its cargo.

## Evidence review before changing the model

The [current catalogue](../../catalog.yaml) carries 84 geocoded sites from a
[March 2023 Ministry of Railways proposal list](https://www.pib.gov.in/PressReleasePage.aspx?PRID=1910049).
A [July 2026 parliamentary answer](https://elibrary.sansad.in/server/api/core/bitstreams/bad5e457-b169-4768-90ad-46eb7460f74a/content#page=99)
reported 142 commissioned Gati Shakti Cargo Terminals, and a [release of September 2026](https://www.pib.gov.in/PressReleasePage.aspx?PRID=2310608)
150. These are different populations. Do not infer missing
facilities by subtraction or assume that every earlier proposal opened.

Start with Bhopal. West Central Railway's 2023–24 report recorded container loading at Mandideep ICD. The railway has since
taken the file off its site (checked on 30 December 2026), so this counts as a lead, not as evidence, and it is not in the
terminal register. The [station register](../../data/rail/railway_stations.csv)
contains MDDP. Check the ICD identity, handling point, cargo, public access, date and actual onward services
separately. Do not copy the station coordinate to the ICD or infer a Dahej service from a historical loading record.

## Field protocol and decision to proceed

| Step | Record | Pass condition |
|---|---|---|
| 1. Define the shipment | Case ID, actual pickup area, cargo, period, tonnes, permitted ports, service time and handling constraints | A reviewer can distinguish a district screening case from an actual shipper's lane |
| 2. Verify facilities | Document naming each facility, observation date, coordinates and precision, operating status, cargo, access and unresolved conflicts | Every option has evidence or a visible gap. No unsupported option is labelled documented |
| 3. Collect comparable quotes | With permission, capture anonymised dated quotes or historical charges and times for the same work. Separate shipment cost, time value, terminal fees, taxes and any ocean leg | Compare only equivalent domestic scopes. Missing or non-comparable prices stay out of the error metric and are counted |
| 4. Evaluate | Report number of matched observations, median absolute ₹/t error, median absolute time error, and whether the lowest observed eligible option appeared in the model's first two. Report ties and exclusions | Keep denominators alongside every metric. A rank comparison needs two or more comparable options. Do not fit or score against the same observations |
| 5. Test usefulness | Ask two planners independently to select two quotes, change an assumption and explain the result without code. Record time, errors and missing information | Proposed target is completion within ten minutes each. Both can name a material limitation and identify an unverified option |
| 6. Release review | Record each case as reproduced, field-checked, unsupported or awaiting evidence, with the reason and next check. Retain the original assumptions and comparison | Require all ten model replays and shared regression checks for the feature. If field evidence is missing, describe the release as experimental screening and state actual coverage |

The maintainer owns scope and release decisions. A domain reviewer checks the facility and quotation evidence
when available. Keep private observations outside the public repository. Publish only permissioned, aggregated
findings. A pilot on ten cases can expose failure patterns. National accuracy or realised savings require a
separate representative evaluation.
