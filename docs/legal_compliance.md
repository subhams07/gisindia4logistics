# Legal & Policy Compliance (India Geospatial)

This repository is published from India by Indian persons/entities under the
self-certification regime of the **Guidelines for Acquiring and Producing
Geospatial Data and Geospatial Data Services including Maps** (Department of
Science & Technology, 15 February 2021).

**This document is a good-faith compliance summary, not legal advice.**
For authoritative texts see the links at the end.

## Why this repo is in the unrestricted category

| Guideline rule | This repo's status |
|---|---|
| Civilian geospatial data freely producable/publishable by Indian entities | All datasets are civilian: boundaries, roads, rail, ports, ICDs/ICPs, airports, census |
| Accuracy thresholds — regulated if finer than ~1 m horizontal / 3 m vertical (DEM/terrain), 1 milli-gal gravity | No DEM/terrain/gravity datasets. Committed geometry is simplified to ~50–100 m; coordinate precision ~1 m. Fetch scripts return OSM road/rail geometry of similar class |
| Negative List of Attributes (defence/security installations) must not be marked | No defence/military features collected or accepted (enforced via CONTRIBUTING checklist) |
| Negative List of Areas — ground survey/verification needs SoI permission | No ground truthing performed; repo only aggregates openly published data |
| Foreign entities — license only for high-accuracy/restricted data | All data here is unrestricted class; publication on global platforms is permitted |

## Boundary depiction (important)

The boundaries in this repo are **indicative, not authoritative**. The current
state, district, sub-district and village layers are simplified derivatives of
Survey of India products (ABDB and the village boundary database); the Census
2011 state and district layers are DataMeet-derived. None of them is a
certified Survey of India boundary, and none may be used as an official depiction of India's boundaries. Authoritative depiction is the
prerogative of the Survey of India, in its own published maps. Maps and notebooks in this repo carry this
disclaimer, and derived works should too.

**India's official political map is the reference.** All boundaries, maps and
territorial descriptions in this repository follow the Survey of India
depiction of India. National and state outlines are never taken from sources
that draw India differently (OpenStreetMap administrative boundaries, Natural
Earth, GADM). The committed layers were checked on 2026-11-14 with five
reference points: Aksai Chin and Gilgit fall in Ladakh, Muzaffarabad and Mirpur
in Jammu and Kashmir, and Tawang in Arunachal Pradesh, in both the current
layer (`india_states_lgd`) and the Census 2011 layer (`india_states.geojson`).
A location is described as outside India only when it falls outside these
polygons. `scripts/audit/audit_all.py` re-checks the five points on both layers
(`official map: ...` checks, severity FAIL).

## Survey of India boundary data — redistribution posture

Covers BOTH the "Village Boundary Data Base of Entire India" page
(surveyofindia.gov.in/pages/village-boundary-data-base-of-entire-india)
and the **Administrative Boundary Data Base (ABDB)** — the state/district/
sub-district layers ("PAN INDIA" archive) are SoI's own ABDB product, as
confirmed by official ISO 19115 metadata (see `docs/metadata/abdb/`):
provider "DIRECTOR, NGDR & UGID, SURVEY OF INDIA", lineage from the 1:50,000
Digital Topographical Database, harmonized with ORGI 2024–2025, published
2026-05-06, horizontal accuracy RMSE ±12.5 m.

**Official constraints (per metadata):** accessConstraints = copyright;
useConstraints = copyright; otherConstraints = "Geospatial Guidelines 2021
to be followed. Any violation of the Guidelines will be dealt under the
applicable laws." No explicit open-data license is granted.

**Current repository posture (maintainer rulings 2026-08 and 2026-11-26):** all
Survey of India boundary maps in the repository (ABDB state/district/sub-district
layers, the 27-state SoI portal village boundaries, and the 9-state NWDP SoI
village boundaries) are treated as **public data available for distribution**,
based on their free, login-free publication on official Government of India
portals under the 2021 DST Geospatial Guidelines and no longer block downstream
distribution, plugin listings, or hosted services. The ABDB GeoJSONs embed
"Administrative boundaries: Survey of India, Administrative Boundary Database
(ABDB), 2024-25; district codes: Local Government Directory (lgdirectory.gov.in).
Simplified and indicative; not an authoritative depiction of India's boundaries",
the SoI portal village files name "Village boundaries: Survey of India,
Government of India" and the NWDP village files name Survey of India and the
National Water Data Portal (in the Parquet metadata, `attribution`); the other
Parquet and GeoPackage files and the DataMeet layers embed none. Survey of India attribution, DST 2021 Geospatial Guidelines
compliance, and the indicative-boundary disclaimer remain mandatory, and if SoI
objects to any file, affected files will be removed promptly.

Grounds and mitigations:
- The 2021 Geospatial Data Guidelines (the stated governing constraint)
  encourage wide availability of unrestricted civilian geospatial data; this
  dataset is unrestricted-class (administrative boundaries, no negative-list
  attributes or areas), and the repo follows the Guidelines.
- No circumvention is involved: the same public URLs the scripts use are
  linked from SoI's page without registration or terms-clickthrough.
- Attribution is preserved per file; raw SoI zips/rars are NOT committed —
  only standardized derivatives (reprojected to EPSG:4326, simplified
  ≥50 m, which stays within the source's ±12.5 m RMSE at district+ scales).
- The nine border/NE states (Arunachal Pradesh, Assam, Himachal Pradesh,
  Jammu & Kashmir, Ladakh, Manipur, Meghalaya, Mizoram, Nagaland) are not on
  SoI's village portal. Their village polygons come from SoI's own files as
  published by the National Water Informatics Centre (Ministry of Jal
  Shakti) on the National Water Data Portal ("Village Boundary" dataset,
  https://nwdp.nwic.gov.in/dataset/9bad17f2-9d88-428d-98ad-831ef01ae2e4;
  source agency "Survey of India (SOI)" in every file). Maintainer decision
  (2026-11-21): treat them as Government of India open data and credit
  Survey of India and NWIC in each file's attribution. The portal's licence
  page could not be read when the files were fetched (expired TLS
  certificate); re-check it when the portal is reachable. Do not source
  these boundaries from third-party re-hosts.

## License obligations per dataset

Maintained per dataset in `catalog.yaml` (`license` field) and
`docs/sources.md`. Key rules when redistributing:

- **OSM-derived files** (e.g., `data/roads/pune_sample_roads.geojson`,
  anything produced by `fetch_roads.py` / `fetch_rail.py`): ODbL —
  attribute "© OpenStreetMap contributors" and keep derived databases
  under ODbL.
- **Census data**: Government Open Data License — India (GODL-India);
  attribute "Government of India, Census 2011".
- **DataMeet boundaries**: CC BY 4.0 — attribute "India boundaries by DataMeet
  India community".
- **Hub coordinates sourced from Wikipedia/Wikidata**: CC BY-SA 4.0
  (per-row `source_url` attribution is included).
- **Survey of India village boundaries**: no explicit license stated;
  redistributed in good faith per the decision above with attribution
  ("Village boundaries: Survey of India, Government of India").

## Rules for future contributions (enforced via CONTRIBUTING checklist)

1. No defence, military, intelligence, or strategic-installation features —
   cross-check additions against the DST negative list of sensitive attributes.
2. No DEM/terrain/gravity data finer than the 2021 thresholds without
   documented SoI clearance.
3. No ground-truthing/survey inside notified Negative List of Areas.
4. Every dataset documents source, license, and vintage; ambiguous-license
   data is not committed.
5. Maps must carry the boundary-disclaimer footer.

## References

- Guidelines (full text, SoI): https://onlinemaps.surveyofindia.gov.in/GeospatialGuidelines.aspx
- PIB press release (Feb 2021): https://www.pib.gov.in/PressReleasePage.aspx?PRID=1814067
- DST — List of Features/Installations and their sensitive attributes:
  https://dst.gov.in/news/list-featuresinstallations-and-their-sensitive-attributes-reference-guidelines-acquiring-and
- DST Geospatial Division: https://dst.gov.in
