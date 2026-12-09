# Tachyon evaluation: what a dedicated geocoder teaches us (December 2026)

[Tachyon](https://github.com/marselnenaj/tachyon) is an OpenStreetMap geocoder: one Rust binary and one
memory-mapped index per country. It turns typed text into places (towns, localities, streets, objects, house
numbers) and serves a Photon-compatible HTTP API. Version 0.1.5, commit `c34c969`, MIT code, ODbL index.

We built it and indexed our own India extract (`data/raw/osm/india-latest.osm.pbf`, 2026-12-05). Then we put it
side by side with our `gis_search_places` on logistics-style questions. Three questions:

- Should the product search places this way?
- Can we be smaller?
- Can we be faster?

## Running it on India

| | Tachyon, India |
|---|---|
| Build | `tachyon build --pbf india-latest.osm.pbf --cc in`: 88 s, peak 1.0 GB RAM |
| Index | 126.5 MB: 1,367,685 entries (325,258 places, 140,749 streets, 901,678 objects), 72,600 house numbers |
| Binary | 2.1 MB, compiled in about a minute (`cargo build --release`) |
| Server | ready in about 1 s, 125 MB RSS, median 1.3 ms per query (max 6 ms) |

## Search quality: 40 logistics questions

The questions are in the session scratch scripts, summarised here. Each one has an approximate true location and a
tolerance: 15 km for a site or estate, 30 km for a city, 120 km for Kutch. Each engine's first answer is scored.

| Kind | Examples | Tachyon | `gis_search_places` |
|---|---|---|---|
| Industrial estates (12) | Chakan MIDC, IMT Manesar, SIPCOT Sriperumbudur, Taloja MIDC, Sri City | **9** | 1 |
| Ports, ICDs, CFS areas (8) | Nhava Sheva, Mundra Port, ICD Tughlakabad, Hazira port | 5 | **8** |
| Towns, common names (8) | Bhiwandi, Gurgaon, Kutch, Trichy, Vizag, Whitefield | **8** | 5 |
| Typos (4) | Ludhiyana, Coimbtore, Vishakapatnam, Jamshedpr | **4** | 3 |
| Hindi script (3) | दिल्ली, मुंबई, चाकण | 1 | 0 (error) |
| Company sites (2) | Maruti Suzuki Manesar, Tata Steel Jamshedpur | 0 | 0 |
| Streets (3) | MG Road Bengaluru, Sector 18 Noida, Andheri Kurla Road | **3** | 0 |
| **All 40** | | **30** | **17** |
| Median time per query | | 1.3 ms | 36 ms |

Each engine fails in its own way.

- **Our search knows our own facilities and their aliases.** It finds ICD Tughlakabad, Hazira and Paradip, all of
  which Tachyon misses or places 33 km off. It knows nothing about localities, industrial estates or streets: the
  index holds only states, districts, sub-districts, villages, our hubs, stations and toll plazas.
- **Combined, the two reach 32 of 40.** The rule: take our answer when every word of the query is in its name,
  otherwise take Tachyon's.
- **Most of Tachyon's remaining misses are about how a query is worded, not missing data.** "Sanand GIDC" finds
  nothing, "Sanand" finds the town. "Pithampur industrial area" goes to Delhi, "Pithampur" finds the city.
  "Butibori MIDC" fails, "Butibori" works. Retrying without the generic words (MIDC, GIDC, SIPCOT, industrial
  area, port, ICD) would fix these.
- **Company names don't resolve, even with a location hint.** "Maruti Suzuki" near Manesar returns dealerships in
  Gurugram and Delhi. "Tata Steel" near Jamshedpur returns offices in Hyderabad and Ghaziabad.
- **Devanagari mostly fails.** Tachyon transliterates Greek and Cyrillic, not Indic scripts. Our search goes further
  wrong: it strips every non-Latin letter, then raises "query is required".

### Bugs this found in our own search

- **Search ignores the district alias table.** "Kutch" returns Jaunpur Kutcherry railway station in Uttar Pradesh.
  "Trichy" returns a toll plaza. Both names are in `data/aliases/district_aliases.csv` (2.5.0), but only the tools'
  district inputs read that table, not `search_places`.
- **A query in Hindi or another Indic script raises an error** with a misleading message, instead of matching or
  giving a hint.

## Boundaries: the hard rule

Tachyon labels each place's state and district from OpenStreetMap's boundaries. That breaks our rule that
boundaries follow the Survey of India.

- **Inside the area OSM draws as India, the labels agree with ours.** For all 35 answers, OSM's state matched the
  Survey of India state from `gis_locate_point`.
- **Outside it, the extract has gaps.**
  - "Muzaffarabad" and "Mirpur" return same-named villages in Uttar Pradesh and Punjab.
  - "Gilgit" lands on a village in Jammu and Kashmir.
  - "Aksai Chin" finds nothing.

So any use of it has two conditions. We keep only its coordinates and re-derive the state and district from our
layers. Places in these areas come from our own district and village layers.

## Size: what we ship and what we read

| | Size | What reads it |
|---|---|---|
| `data/` committed | 1,118 MB | |
| GeoJSON | 617 MB | 503 MB is the 36 village files, 64 MB the NH layer. The server reads their Parquet copies and uses the GeoJSON only as a fallback. |
| CSV | 262 MB | Mostly the 36 village access tables (UP alone 42 MB), read on the first village-level call. |
| Parquet | 217 MB | The server's main inputs |

**Experiment: the 2.5.0 image without the village and NH GeoJSON files** (two lines in `.dockerignore`).

| Image | On disk | Download (gzip) | Ready | Memory after every tool |
|---|---|---|---|---|
| 2.5.0 as released | 2.84 GB | ~667 MB | 15 s | ~710 MiB |
| without the GeoJSON twins | **2.15 GB** | **~568 MB** | 11 s | ~705 MiB |

All checks pass on the smaller image: the HTTP smoke test, every one of the 23 tools, the resources and the
prompts. Its first start took 35 s (a cold disk); the next one took 11 s, against 15 s for the full image.

**Village access tables as Parquet.** The Uttar Pradesh table is 7 MB as Parquet instead of 42 MB as CSV. It loads
in 0.05 s instead of 0.6 s.

## Speed

Steady-state calls are fast: underserved villages for Prayagraj takes 14 ms once loaded. The cost is the first
call, 1.4 to 5.7 s:

- the location resolver builds district centroids from `india_districts_lgd.geojson` (0.75 s);
- the state's village CSV is read (0.4 to 0.6 s);
- the district table is built.

Tachyon's answer to this is to pay at build time: a compact index that is mapped into memory, never parsed at
start. For us the same idea is Parquet instead of GeoJSON and CSV on the request path, plus preloading under
`GIS4LOGISTICS_WARM_START`.

## Lessons from how Tachyon is built and run

1. **Sealed question sets.** Its accuracy questions are drawn at random from the data and kept unseen during
   tuning; tuning uses another seed. Our MCP eval (`eval_mcp_tools.py`) tuned descriptions against the same 28
   questions it scores. A held-out set generated with a fixed seed would keep the result honest.
2. **An expectations file.** `tachyon check --expect` runs a list of query → expected-answer pairs. A few hundred of
   those for search, aliases and district resolution would catch regressions like the Kutch one.
3. **One free-text entry point.** Every Tachyon query is plain text. Our routing, matrix, toll and nearest-facility
   tools take structured locations (district, hub code or coordinates). A location type
   `{"type": "place", "query": "Chakan MIDC"}`, resolved by search, would let an assistant pass what the user
   wrote.
4. **Operations on a shared server.**
   - `/metrics` (Prometheus): we have none.
   - Overload shedding, `503` with `Retry-After`: we only have per-token rate limits.
   - Gzip responses: minor for us now that answers are compact JSON.
5. **Multi-architecture images.** Its GHCR image is `linux/amd64` and `linux/arm64`. Ours is amd64 only, which runs
   emulated, and slowly, on Apple Silicon laptops.

## Options

| Option | Gain | Cost or risk |
|---|---|---|
| A. Leave the GeoJSON twins out of the server image | −690 MB on disk, −100 MB to download | Two `.dockerignore` lines; checks already pass |
| B. Fix search: read the district aliases, handle non-Latin queries | Kutch and Trichy right; no error on Hindi | Small; outside the Stage 4 closure |
| C. Village access tables as Parquet inside the image (converted at build), read Parquet first | About −200 MB more, about 10x faster first village calls | A converter step in the Dockerfile; reader change outside the closure |
| D. Tachyon as a search fallback for localities, estates and streets | 17 → about 33 of 40 on logistics place questions | A pinned third-party binary at v0.1.x (one author, days old); +128 MB in the image, ~125 MB RAM; state and district re-derived from Survey of India layers; places missing for the areas OSM doesn't draw as India |
| E. A `place` location type in the routing, matrix, toll and nearest tools | Assistants pass free text instead of coordinates | Builds on B (and D) |
| F. Sealed eval set and search expectations file | Honest scores, regressions caught | Test code only |
