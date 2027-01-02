# Data Standards

All datasets in this repository follow these conventions.

## Geometry & CRS

- Canonical CRS: **EPSG:4326 (WGS 84)**.
- Derived/analysis outputs may additionally use EPSG:7755 (India NSF LCC) or
  relevant UTM zones, named with a `_ projected` suffix.
- EPSG:7755 is conformal, not equidistant or equal-area (scale 0.98-1.03 over
  India). Report distances and lengths as WGS84 geodesics (`pyproj.Geod`;
  `scripts/clean/graph_builder.geodesic_m` for EPSG:7755 points) and areas in
  an equal-area CRS such as ESRI:102028; use EPSG:7755 only for indexing,
  snapping and geometry construction.
- Formats: GeoJSON (committed small vector), CSV (attribute tables),
  GeoPackage (multi-layer analysis outputs), Parquet (large tabular).

## Join keys

- Use **Local Government Directory (LGD)** codes for states and districts where available.
  - `state_code` — 2-digit LGD state code
  - `district_code` — LGD district code (unique nationally), from the official
    directory snapshot `data/administrative/lgd_districts.csv`
    (`scripts/fetch/fetch_lgd_directory.py`). The SoI ABDB source numbers
    districts differently (Census 2011 codes for older districts, its own scheme
    for newer ones); the boundary layers keep that value as `abdb_district_code`,
    and the district layer also carries `census2011_code`. The mapping is
    `data/administrative/district_code_crosswalk.csv`
    (`scripts/clean/apply_lgd_codes.py`). Four current districts have no LGD code.
    For these, use the state and exact district name together.
- Survey of India identifiers need additional checks.
  - `sub_district_code` — stored as nullable text (`string`) in
    `data/administrative/india_subdistricts_lgd.{gpkg,parquet}` and
    `data/analysis/india_subdistrict_access.csv`. Pure numeric codes are
    normalized without leading zeros (e.g. `"00285"` → `"285"`), while the 342
    alphanumeric SoI ABDB carveout codes (341 `N001`–`N009` suffixes such as
    `"00285N001"` plus raw `"07314NOO1"`) are preserved verbatim; placeholders
    (`"NOT AVAILABLE"`, `"NEW MANDAL"`) are null (blank `""` in CSV). Codes are
    unique within every state (0 within-state duplicates); nationally only 3
    genuine raw ABDB cross-state collisions exist (`3606`, `6148`, `6479`).
    Numbers up to 5924 generally correspond to Census 2011 sub-districts and LGD.
    Survey of India assigned most higher numbers independently. Of the 6,094
    numeric matches with LGD, 771 point to another state. Check the state and
    the place name even for lower numbers. See [the catalogue](../catalog.yaml)
    for known exceptions.
  - `village_code` is a Survey of India identifier. Values can repeat even within a state.
  - In the village files every code column is text (as the source pads them,
    e.g. `"055"`, `"05614"`), and `state` is the LGD state name on every row
    (`scripts/clean/village_files.py`; the audit enforces both).
    A value that is not available is null, never the text `NA` or `Null`.
    Match access rows to that state's village file by row order. Use
    `scripts.analyze.village_access_io.read_village_access` for CSV or Parquet
    to preserve leading zeros and the village named `NA`.
- Census 2011 uses its own state/district codes; a crosswalk table is provided
  in `data/administrative/census2011_lgd_crosswalk.csv`.
- Village rows are assigned to the district polygon that contains them
  (within their own state). `district` / `district_code` hold that polygon's
  values; the village source's own district name and code are kept in
  `source_district` / `source_district_code`.
- Railway stations join on `station_code` (Indian Railways alpha codes).

## Attribute naming

- snake_case, ASCII, no spaces.
- Names of places keep official spellings (e.g., `Puducherry`).

## Road classification

OSM `highway` tags mapped to Indian road-type classes:

| OSM highway | Indian class |
|---|---|
| motorway / trunk | National Highway (NH) |
| primary | State Highway (SH) |
| secondary | Major District Road (MDR) |
| tertiary | Other District Road (ODR) |
| unclassified / residential | Village road / street |

Ref-tagged roads (`ref=NH…`, `ref=SH…`) take precedence over the generic class.

## Rail categories

Station categories per Indian Railways: NSG1–NSG6 and suburban NSG1P–NSG5P
(`data/rail/station_categories.csv`). Freight terminals are a separate table
(`data/rail/freight_terminals.csv`).

## Hub types

`hub_type` ∈ {major_port, minor_port, icd, cfs, icp, air_cargo, mmlp,
iw_terminal, foodgodown}. The port isochrones carry the same `hub_type` as
`ports.csv` (`major_port` or `minor_port`). Seven hub files share the columns `name, hub_type,
state, city, latitude, longitude, operator, capacity_notes, source_url`; the
cold-chain, e-NAM, industrial-node and PM MITRA files have their own columns.

## Hub file schemas

The point files come in two families:

- **Transport hubs** (`data/logistics_hubs/` ports, icps, icds, air_cargo,
  mmlps, inland_waterway_terminals, fci_depots): exactly
  `hub_code, name, hub_type, state, city, latitude, longitude, coord_precision, operator, capacity_notes, source_url`,
  with `unlocode` after `hub_code` in ports.csv. The audit enforces these
  column lists. `hub_type` takes the values listed under "Hub types". A row
  without coordinates says "coordinate pending" in `capacity_notes`.
  - `hub_code` is assigned by the repository (`PRT`, `ICP`, `ICD`, `AIR`,
    `MMLP`, `IWT`, `FCI` + three digits), never reused or renumbered; it is
    not an official code. `unlocode` holds the official UNECE UN/LOCODE for
    all 22 ports (12 major and 10 non-major; unique `INXXX`, enforced by the
    audit).
  - `coord_precision` says what the point is: `site` (checked against a
    port, aerodrome, depot, border post or terminal in OpenStreetMap, with
    the reviewed point recorded in `docs/review/hub_site_check.csv`), `station`, `village` or `town` (the
    place the row was re-located to, from OSM or the Survey of India village
    layer; `capacity_notes` says which), `city` (approximate: a city centre,
    or another facility's point), `unverified`, or `pending` (no
    coordinates). Set by `scripts/clean/add_hub_codes_precision.py`. A row
    without evidence is `unverified`, never `site` by default.
  - A `site` point has the name and coordinates recorded in
    `docs/review/hub_site_check.csv`; to move it, change both. Every other
    facility lies within 10 km of a place its name or town names, where the
    village layer or the station register has one (`scripts/audit/hub_places.py`,
    which also lists the exceptions with their points and reasons). The audit checks
    both, and names the facilities for which no place of the name is known:
    being inside the right state did not show that Attari's check post stood
    55 km away.
  - `source_url` must be a document that names the facility.
    `docs/review/hub_source_check.csv` records, for the 43 ICD, ICP, MMLP and
    waterway rows whose source was replaced or questioned, what the document
    says and when it was read; the audit compares it with the hub files.
- **Industrial estates** (`industrial_estates.csv` and `.parquet`): OSM areas
  of at least 0.05 km² whose name says they are an estate, park, zone or
  industrial township, or that carry a state agency's name (MIDC, GIDC, ...).
  Single plants, names that do not say which estate it is, and defence, space
  and nuclear sites are left out (`scripts/fetch/build_industrial_estates.py`;
  the audit applies the same rules). `hub_code` is `EST-NNNN`. It is what OSM
  maps, not a register of all estates.
- **Economic and agri nodes** (industrial_nodes, pm_mitra_parks,
  cold_chain_storages, enam_mandis): `name, state, district, city, latitude,
  longitude, ..., source_url`, with type-specific columns in between
  (`corridor`/`node_type`, `area_acres`, `status`, `capacity_mt`,
  `commodities`, `market_type`, ...). `district` and the LGD `district_code`
  are the district polygon containing the point
  (`scripts/clean/assign_node_districts.py`; the audit checks them).

Gati Shakti cargo terminals (`data/rail/freight_terminals.csv`) have their own
schema: `name, terminal_type, zone, division, state, city, latitude, longitude,
capacity_notes, source_url, matched_station_code, coord_precision`. All 84 rows are geocoded
and verified inside their own state polygon.

What is known about a terminal is kept apart from the list, in two tables
(`scripts/fetch/build_terminal_register.py`; the audit checks both):
- `data/rail/terminal_facilities.csv`: one row per terminal. `facility_id`
  (`GCT-0001`..) is ours, permanent and never given twice; the place search finds
  every terminal by it, and routes and studies accept it if the terminal has a
  coordinate. `roster_name` is the name in `freight_terminals.csv`. A terminal
  without a coordinate has `coord_precision` = `pending` and "coordinate pending"
  in `note`; the place of its serving station is not used instead. For a terminal
  added since the list of 2023, `note` also says why its serving station has no
  `station_code`.
- `data/rail/terminal_evidence.csv`: one row per dated statement of a public
  document, with a permanent `statement_id` (`GCE-0001`.. without a gap). `kind`
  is `status` (`proposed`, `approved`, `commissioned`,
  `closed`, or `unknown` when a list that could have named the terminal does
  not) or `service` (`cargo`, `handled` yes/no, `direction`, `access`,
  `destination`, `valid_until`). `observed_on` is the document's date,
  `effective_date` when it took effect, `checked` when it was read. A field the
  document does not give stays blank. Rows are never edited or removed. To add a
  statement, append a row with a blank `statement_id` and run the builder, which
  gives it the next one. To correct a statement, append the right one with the ID
  of the wrong one in `replaces`: the old row stays in the file and no longer
  counts. Of several statements about a terminal the one of the newest document
  (`observed_on`) counts, and two of the same date that disagree count as unclear.

Clustered OSM toll plazas (`data/roads/toll_plazas.csv` and `.parquet`) follow
a 12-column schema: `toll_id, osm_node_id, name, toll_type, nh_number, state,
district, district_code, latitude, longitude, booth_count, source_url`.
- `toll_id` is a repository ID (`TPL-0001`..`TPL-NNNN`), unique across the table
  and preserved across Overpass refreshes by `osm_node_id` (newly mapped plazas
  take the next free code rather than renumbering existing rows).
- `osm_node_id` is the unique, positive representative OpenStreetMap element ID
  for the cluster (preferring `node` over `way`, closest to the EPSG:7755
  cluster centroid, tie-breaking on lowest ID).
- `source_url` matches `https://www.openstreetmap.org/(node|way)/<osm_node_id>`
  for every row (enforced by `scripts/audit/audit_all.py`).

Every point lies in its own state (the audit allows 5 km on the coast).

## GeoParquet & Hybrid Storage Architecture

To provide both human-readable inspectability and high-throughput analytical query speeds, GISIndia4Logistics uses a **dual-tier hybrid pattern**:

1. **Human & Web Tier (`.geojson`, `.csv`)**:
   - Small administrative boundaries, points of interest, and demo outputs are stored in standard GeoJSON and CSV for direct browser/Leaflet rendering, `jq`/`curl` inspectability, and Git line diffs.
2. **Analytical & Big Data Tier (`.parquet`)**:
   - The 658k village polygons are stored only as **GeoParquet** (zstd), written by `scripts/clean/village_files.py`.
   - The other heavy spatial datasets (the National Highway network, 6.6k sub-districts) have a GeoParquet copy next to their GeoJSON or GeoPackage, exported with `scripts/clean/export_geoparquet.py`.
   - GeoParquet delivers **65%–80% smaller file sizes** and **10× faster load speeds** with column and bounding box predicate pushdown.

### Python GeoParquet Usage:
```python
import geopandas as gpd

# Blazing-fast reading of national highway network
nh_gdf = gpd.read_parquet("data/roads/india_nh_network.parquet")

# Direct reading of state village boundaries
villages_gdf = gpd.read_parquet("data/administrative/villages_parquet/haryana_soi_villages.parquet")

# A GeoJSON copy, for tools that do not read GeoParquet
villages_gdf.to_file("haryana_villages.geojson")
```

## Metadata

Every dataset has an entry in `catalog.yaml`:
`name, category, description, source_url, license, vintage, resolution,
provider, access (committed|script), path, fetch_script, quality_status,
quality_notes`.

`quality_status` values:
- `verified`: checked against an official total or reference by the audit.
- `community`: from a community source; plausible but not officially verified.
- `sample`: a partial extract or schematic, for demonstration.
- `unverified`: compiled by hand and known or suspected to be inconsistent; re-source before use.
