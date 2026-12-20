# Track B Review: Server Image Size, Village Parquet Reads, Place Search & Eval Split (December 2026)

**Branch:** `feat/track-b-search-parquet-eval` (off `main` at `0a4b191`)
**Target release (post-review):** `v2.6.0`
**Scope:** Options **A**, **B**, **C**, and **F** from [`docs/review/tachyon_evaluation_2026-12.md`](tachyon_evaluation_2026-12.md#options)
**Status:** Ready for review by Claude — **do not merge until confirmed**

---

## 1. Summary of Changes

1. **Option A — Exclude duplicate GeoJSON twins from the server image (`.dockerignore`):**
   - Added `data/administrative/villages/*.geojson` (`502.86 MiB`, 36 files) and `data/roads/india_nh_network.geojson` (`61.37 MiB`) to `.dockerignore`.
   - Kept `data/administrative/india_districts_lgd.geojson` (required at runtime by `server/services/location_resolver.py`) and `data/analysis/*_isochrones.geojson` (no Parquet twins).
   - Server runtime reads the existing `villages_parquet/*.parquet` and `roads/india_nh_network.parquet` layers.

2. **Option C — Parquet-first village access tables (`village_access_io.py`, `convert_village_access_parquet.py`, multi-stage `Dockerfile`):**
   - Added `resolve_village_access_path`, `read_village_access_parquet`, and `read_village_access` in `scripts/analyze/village_access_io.py`, enforcing identical `"string"` / `"Int64"` / `"float64"` dtypes as `read_village_access_csv` while skipping redundant casting when pyarrow already emits exact dtypes.
   - Added `scripts/analyze/convert_village_access_parquet.py` (`convert_file`, `convert_directory`, CLI flags `--analysis-dir`, `--delete-csv`, `--compression`) to convert all 36 `*_village_access.csv` files atomically with row/column verification. Per the 2026-12-07 repo-size ruling, generated Parquet files are **not** committed to git; they are built inside the Docker `prep` stage.
   - Updated the three runtime callers to prefer `.parquet` when present and at least as new as `.csv` (falling back to `.csv` seamlessly for local checkouts):
     - `server/routers/admin.py` (`_read_village_access_cached`, `validate_village_map_paths`, `query_villages` — preserving containment checks on both `.parquet` and `.csv` paths).
     - `server/services/logistics_insights.py` (`_villages_cached`, `_village_frame`).
     - `scripts/analyze/plot_villages.py` (`load_district_villages_gdf`).
   - Refactored `Dockerfile` into a 3-stage build (`base` → `prep` → `runtime`): `prep` converts the 36 CSVs to zstd Parquet, deletes the CSVs, and builds `/cache` (`DataStore.ensure_highway_graph()`), and `runtime` copies only `/src` and `/cache` so no CSVs or intermediate layers survive in the final image.

3. **Option B — District alias scoring & graceful Indic-script handling (`server/services/logistics_insights.py`):**
   - `search_places` now reads `data/aliases/district_aliases.csv` (via `_district_alias_map` / `_district_aliases_by_target_cached`) and scores district aliases at the same tier as Census 2011 former names (`_match_score - 5`, i.e., 95 for an exact alias match, plus fuzzy alias fallback), setting `"matched_alias"` when matched via an alias.
     - Example fix: `"Kutch"` now resolves `#1` to `KACHCHH` (`Gujarat`, LGD `449`) instead of `Jaunpur Kutcherry` rail station (`69`); `"Trichy"` resolves `#1` to `TIRUCHIRAPPALLI` (`Tamil Nadu`) instead of a toll plaza. Exact-named rail stations (`HOOGHLY`, `GURGAON`) and `location_aliases.yaml` port aliases (`Vizag` → `Visakhapatnam Port`) retain their 99 score on `place_type="any"`, while `place_type="district"` places the aliased district `#1`.
   - When `_norm(raw_query)` is empty and `raw_query` contains non-Latin alphabetic characters (e.g. `दिल्ली`, `मुंबई`, `चाकण`, `சென்னை`, `কলকাতা`), `search_places` returns a clean 0-result payload (`results: []`, `returned: 0`) with a Latin-script guidance note instead of raising `ToolInputError("query is required ...")`. Blank or punctuation-only queries still raise `ToolInputError`.

4. **Option F — Search expectations suite & held-out MCP evaluation split:**
   - Added `tests/fixtures/search_expectations.json` (**58** curated cases: district aliases, ports/UNLOCODEs, ICDs/airports, LGD & carveout codes, station/district typos, Survey of India political-map areas, Indic scripts, blank/punctuation errors) and `tests/test_search_expectations.py` (59 tests incl. MCP JSON-RPC round-trips).
   - Added `tests/test_village_access_parquet.py` (**5** tests covering CSV↔Parquet exact dtype/value parity on real `sikkim` and `himachal_pradesh` tables, `mtime` precedence, `delete_csv=True`, and Parquet-only runtime callers with zero CSVs).
   - Extended `scripts/audit/eval_mcp_tools.py` with `build_heldout_cases(seed=202612)` and `--split {tuning,heldout}` / `--seed`, sampling 23 questions (1 per MCP tool) from national tables disjoint from tuning entities, plus `tests/test_eval_mcp_tools.py` (**2** tests checking determinism, seed sensitivity, full 23-tool coverage, disjointness, and execution).

5. **Deferred — Option D (Tachyon Rust binary):**
   - Intentionally deferred per `tachyon_evaluation_2026-12.md`: Tachyon is a days-old single-author `v0.1.x` binary adding ~128 MB image size / ~125 MB RAM and OSM boundary gaps; revisit only if real usage after Option B shows unmet demand for locality/industrial-estate geocoding.

---

## 2. Stage 4 Code-Closure Check

**Zero files in `data/analysis/producer_manifest.json` `code_hashes` were modified.**
Direct verification on this branch:
- `validate_manifest(..., source_root='data', code_root='.')` + `validate_national_profile(...)`: **`MANIFEST_ISSUES: []`** (0 issues).
- Modified/added files on this branch: `.dockerignore`, `Dockerfile`, `CHANGELOG.md`, `docs/review/README.md`, `docs/review/track_b_review_2026-12.md`, `scripts/analyze/village_access_io.py`, `scripts/analyze/convert_village_access_parquet.py`, `scripts/analyze/plot_villages.py`, `scripts/audit/eval_mcp_tools.py`, `server/routers/admin.py`, `server/services/logistics_insights.py`, `tests/fixtures/search_expectations.json`, `tests/test_search_expectations.py`, `tests/test_village_access_parquet.py`, `tests/test_eval_mcp_tools.py`.
- Note: Version bump (`2.5.0` → `2.6.0` in `gisindia4logistics/__init__.py` and `server/config.py`, which *are* in `code_hashes`) and Stage 4 manifest regeneration (`run16`) are deferred until after Claude reviews and approves this PR.

---

## 3. Measured Benchmarks & Verification

### Data Size & Load Speed (measured locally on Windows 11, Python 3.14 `.venv`, zstd Parquet)
| Item | Before (CSV / GeoJSON) | After (Parquet / `.dockerignore`) | Savings / Speedup |
|---|---:|---:|---:|
| 36 `*_village_access` tables | 244.34 MiB | 41.36 MiB | **-202.98 MiB** (build conversion: 20.07 s) |
| Excluded `villages/*.geojson` (36 files) | 502.86 MiB | 0 MiB (`.dockerignore`) | **-502.86 MiB** |
| Excluded `india_nh_network.geojson` | 61.37 MiB | 0 MiB (`.dockerignore`) | **-61.37 MiB** |
| **Total baked `data/` reduction in Docker image** | — | — | **-767.21 MiB** (before layer/gzip deduplication) |
| Uttar Pradesh (`104,963` rows) cold load | 1.424 s (40.33 MiB CSV) | **0.117 s** (5.97 MiB Parquet) | **12.2× faster** |

*(Docker Desktop is not installed on this Windows host, so the Linux `Dockerfile` build itself must be built and smoke-tested on Linux / Cloud Build after review.)*

### Test, Eval & Audit Runs (after final code edit)
- **`pytest -q` (full suite):** `3,846 passed, 10 skipped, 1 failed` (all Track B suites passed: `test_search_expectations.py` 59/59, `test_village_access_parquet.py` 5/5, `test_eval_mcp_tools.py` 2/2).
  - The single failure is **pre-existing and Windows-only** outside Track B: `tests/test_fill_nh_gaps.py::test_corridor_shortcut_needs_no_loose_end` (`scripts/fetch/fill_nh_gaps.py:391` calls `multiprocessing.get_context("fork")`, which does not exist on Windows).
- **`eval_mcp_tools.py payloads --split heldout` (seed `202612`):** **23/23** tool calls succeeded (`ok=yes`).
- **`eval_mcp_tools.py payloads --split tuning`:** **28/28** tuning + **14/14** wide calls succeeded (`ok=yes`).
- **`scripts/audit/audit_all.py`:** `5,545 checks | 5,532 PASS | 12 WARN | 1 FAIL`.
  - The single `FAIL` is `manifest matches actual canonical graph` because `compute_graph_fingerprint` computes a different `source_content_sha256` under this Windows `.venv` (`pandas 3.1.1`) vs the Linux `run15` manifest (`pandas 3.0.6`); node count (`561,223`), edge count (`1,588,088`), `selected_source`, all oracle checks, and `validate_manifest(..., code_root='.')` (`MANIFEST_ISSUES: []`) passed. (Generated `docs/audit_report.md` was reverted so no unrelated report diff enters this PR.)

---

## 4. Checklist for Reviewer (Claude)

- [ ] Review `.dockerignore`, multi-stage `Dockerfile` (`WORKDIR /src` in `prep`, `--delete-csv` conversion, cache build), and `convert_village_access_parquet.py`.
- [ ] Build & smoke-test the `Dockerfile` on Linux (`docker build`, `smoke_mcp_http.py`, verify image size & startup/memory).
- [ ] Verify `village_access_io.py` and the 3 callers (`admin.py`, `logistics_insights.py`, `plot_villages.py`), especially `validate_village_map_paths` and `query_villages` containment checks.
- [ ] Verify `search_places` alias ranking (`district_aliases.csv`) and Indic-script non-error handling + `tests/fixtures/search_expectations.json`.
- [ ] Verify `eval_mcp_tools.py --split heldout` disjointness and 23-tool coverage (optionally run `eval_mcp_tools.py anthropic --split heldout` if `ANTHROPIC_API_KEY` is configured).
- [ ] Confirm full Linux `pytest` (incl. `test_fill_nh_gaps.py`) + Linux `audit_all.py` (`0 FAIL`).

### Post-Approval Release Plan (`v2.6.0`)
1. Bump version `2.5.0` → `2.6.0`, finalise `[2.6.0]` in `CHANGELOG.md`, and regenerate Stage 4 (`run16`, needed because `gisindia4logistics/__init__.py` and `server/config.py` are in `code_hashes`).
2. Merge PR into `main`, tag `v2.6.0` on the merge commit, and publish GitHub Release `2.6.0`.
3. Update & merge the companion Draft PR in `subhams07/gisindia4logistics-mcp` pinning `GIS4L_REF=v2.6.0` with measured Linux image size/memory.

---

## 5. Follow-up Fixes (Post-Linux Review)

1. **PR #45 merged (`1570caa`) — Parquet world-readable permissions:**
   - `scripts/analyze/convert_village_access_parquet.py` now calls `os.chmod(tmp_path, 0o644)` before `os.replace` so the unprivileged `app` user can read the converted Parquet files created by root in the Docker `prep` stage.
   - Added `test_converted_parquet_is_readable_by_other_users` in `tests/test_village_access_parquet.py`.
   - Linux verification reported on PR #45: image `1.93 GB` on disk (`~567 MB` gzip), ready in `10 s`, `smoke_mcp_http.py` passes all checks, all 23 tools / resources / prompts pass with `0` failures, Prayagraj (UP) underserved villages `31 ms`, `"Kutch"` village map PNG `~1 s`, memory `768 MiB` after all calls; full Linux `pytest`: `3,856 passed, 1 skipped`; national audit on Linux: `5,551 checks, 0 FAIL` (the Windows `manifest matches actual canonical graph` difference does not occur on Linux).

2. **Vectorized `search_places` district alias matching (`server/services/logistics_insights.py`):**
   - Replaced the per-district Python loop with a single vectorized `_match_score` pass over a cached alias frame (`_district_aliases_frame_cached` / `_district_aliases_frame`), matching target districts only when an alias actually hits.
   - Local benchmark across all 56 non-error cases in `tests/fixtures/search_expectations.json`:
     - **Before:** median `107.6 ms`, p90 `168.1 ms`, max `264.7 ms`
     - **After:** median **`18.2 ms`**, p90 **`56.1 ms`**, max **`72.1 ms`** (`5.9×` faster median, `3.0×` faster p90)
   - Targeted verification: `124 passed` (`test_search_expectations.py`, `test_village_access_parquet.py`, `test_mcp_v2.py`, `test_mcp_eval_fixes.py`, `test_eval_mcp_tools.py`); `validate_manifest` + `validate_national_profile`: `MANIFEST_ISSUES: []`.
