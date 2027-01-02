# State of the requirements

[Overview](README.md) · 2 January 2027, version 3.2.0, Stage 4 run 30

"#52" says what pull request #52 had delivered: nothing (–), part of it, or all. "Now" is the state after the work that
followed. Tests are in `tests/`; the browser check is `scripts/audit/atlas_browser_check.mjs`
([results](../review/atlas_browser_check_2026-12.md)).

## Freight comparison · `server/services/planning/freight.py`

| ID | #52 | Now | Checked by (`test_planning_freight.py` unless named) |
|---|---|---|---|
| F01 | – | Built | `ports_are_resolved_before_they_are_counted`, `a_shared_district_name_needs_a_state`, `an_island_gets_an_explanation_and_no_price` |
| F02 | – | Built | `every_published_district_price_is_reproduced`, `pilot_port_comparisons` cover 776 mainland districts and all 17,072 district and port pairs |
| F03 | Part: CO2 | Built | The same, and `the_published_defaults_are_untouched` |
| F04 | – | Built. No service is documented in full yet, so `documented` leaves road only. The register holds no rates: a freight study takes them with a dated note, a network study with source, date, validity and charges | `evidence_decides_what_is_documented`, `the_newest_document_gives_the_status_of_a_terminal`; `test_terminal_register.py` |
| F05 | – | Built | `only_the_changed_input_moves`, `an_explicit_zero_is_a_value` |
| F06 | – | Built | `the_truck_leg_policies`, `the_bhopal_reversal`, `pilot_feeder_policies` and all ten `pilot_cases` |
| F07 | – | Built | `the_shortlist_lists_distinct_ports_and_never_pads`, `near_ties_say_the_gap`, `equal_costs_keep_a_fixed_order`, `equal_cost_distance_says_when_there_is_none` |
| F08 | – | Built | `test_planning_exports.py` |

## Atlas · `docs/explorer/`, `server/routers/atlas.py`

| ID | #52 | Now | Checked by |
|---|---|---|---|
| A01 | Part: map, without a table | Built | `test_explorer.py`: same districts and figures in list, map and services; browser: `speed`, `explore` |
| A02 | – | Built | `atlas_core.test.js`: both Bilaspurs, former codes, no guess taken for a match |
| A03 | Part: pop-ups | Built | Browser: `explore`, `keys` |
| A04 | – | Built | `atlas_core.test.js`: same scores as the service |
| A05 | – | Built | `atlas_core.test.js`: 24.9, 25.0, 25.1 km and missing; `test_estate_access.py`; browser: `estates` |
| A06 | Part: catchments | Built. Even the largest district, with 5,716 villages, is drawn, so the list stands beside the map and never in place of it | `test_explorer.py`: the villages on the map are those behind the figures; browser: `villages`, `route`, `explore` |
| A07 | – | Built | `atlas_core.test.js`: a link holds public choices only; browser: `links`, `print` |
| A08 | – | Built | Browser: `failures`, `keys`, `narrow`, `contrast` |

## Warehouse locations · `server/services/planning/warehouses.py`

| ID | #52 | Now | Checked by (`test_planning_warehouses.py` unless named) |
|---|---|---|---|
| W01 | – | Built. Sites and demand come from the form, a CSV file or a list of the atlas, filtered by state | `bad_studies_are_refused_with_the_field_named`; places from CSV in `test_planning_exports.py`; browser: `carry` |
| W02 | – | Built | `the_travel_table_equals_single_routes` |
| W03 | Another question: a heuristic for all of India | Built | `the_search_agrees_with_an_independent_oracle`, `the_largest_search_is_quick` (1,140 sets) |
| W04 | – | Built | `the_limit_is_inclusive`, `equal_sites_go_to_the_first_id_in_any_input_order`, `less_travel_time_breaks_a_coverage_tie` |
| W05 | – | Built | `two_sites_need_the_exact_answer_not_the_greedy_one`, `an_existing_site_changes_the_best_addition` |
| W06 | – | Built, with a map in the atlas | `a_study_reports_every_customer_and_reconciles`; `test_planning_api.py`: the map is for this computer only; browser: `sites` |
| W07 | – | Built | `a_new_limit_reuses_the_travel_times`; `test_planning_exports.py` |

## Resilience · `server/services/planning/resilience.py`, `graph_edit.py`, `terminal_access.py`

| ID | #52 | Now | Checked by (`test_planning_resilience.py`) |
|---|---|---|---|
| R01 | – | Built | `an_event_that_touches_nobody_reproduces_the_baseline_and_order_does_not_matter`, `a_saved_study_from_other_data_is_refused` |
| R02 | – | Built | `closing_a_port_diverts_45_and_leaves_15_unserved`, `a_missing_assignment_is_unknown_not_unexposed` |
| R03 | – | Built | `fixed_destinations_leave_all_60_unserved`, `the_limits_of_the_study_hold_for_a_diversion` |
| R04 | – | Built | `a_closed_road_forces_the_bypass_and_the_shared_graph_stays_whole`, `a_closure_is_not_jumped_by_entering_the_network_elsewhere`, `stale_unknown_and_assumed_sections_are_refused` |
| R05 | – | Built | `a_nearer_terminal_saves_40_km_and_168_rupees_a_tonne`, `without_onward_evidence_only_the_distance_is_reported` |
| R06 | – | Built. Vehicles that may use the road can be chosen | `a_road_crossed_without_an_interchange_gains_nothing`, `every_district_is_accounted_for_when_a_road_opens` (780) |
| R07 | – | Built, with a map in the atlas | The last one, also for the classes of the map; `test_planning_exports.py`; browser: `stop` |

## Supply-chain planning · `server/services/planning/network.py`, `network_import.py`, `solver.py`

| ID | #52 | Now | Checked by (`test_planning_network.py` unless named) |
|---|---|---|---|
| N01 | – | Built | `the_worked_example_is_ready_and_keeps_its_leading_zeros`, `limits_apply_before_parsing_and_after_path_expansion` |
| N02 | – | Built | `every_bad_row_is_named_once_with_a_remedy_and_without_its_value`, `a_column_of_another_name_can_be_mapped` |
| N03 | – | Built | `the_baseline_reconciles` |
| N04 | – | Built | `rows_that_do_not_fit_together_block_the_solve`, `a_closed_port_moves_only_the_shipment_that_may_use_another` |
| N05 | – | Built | `whole_shipments_match_an_exhaustive_search`, `split_shipments_match_an_exhaustive_search_in_five_tonne_steps`, `a_time_limit_and_a_failed_check_are_named_for_what_they_are`, `cancelling_ends_the_child_process` |
| N06 | – | Built. The page says what each change touches before anything moves | `a_closed_lane_leaves_40_unserved_and_claims_no_saving`, `changes_are_checked_and_a_new_rate_needs_its_source`; `test_planning_exports.py` |
| N07 | – | Built, with a map in the atlas | `the_fixed_cost_decides_and_a_tie_keeps_the_site_closed`; `--without` in `test_planning_clients.py`; `the_network_page_shows_flows_limits_and_what_a_change_touches`; browser: `network` |
| N08 | – | Built | `the_books_balance_by_shipment_lane_site_and_mode`; `test_planning_exports.py` |
| N09 | – | Built | `a_private_study_leaves_no_file_and_keeps_names_out_of_errors_and_inputs`; `test_planning_api.py`: only this computer, and no value in an error |

## Shared requirements

| ID | Now | Checked by |
|---|---|---|
| S01 | Built. Not offered over MCP, on purpose | `test_planning_clients.py`: SDK, REST and CLI give the same answer |
| S02 | Built | The resolver's own tests; `a_district_without_a_code_works`, `a_shared_district_name_needs_a_state` |
| S03 | Built | `a_second_analyst_reproduces_the_answer_under_a_new_id`, `a_study_from_other_data_opens_as_historical`, `a_formula_becomes_text_in_tables_and_stays_exact_in_the_bundle` |
| S04 | Built | `partial_service_is_a_service_change_first_and_never_a_saving`, `the_only_road_closed_is_lost_access_without_a_cost` |
| S05 | Built | `the_map_is_that_of_the_survey_of_india`, `a_map_of_most_of_india_shows_all_of_it`, `every_view_says_that_the_boundaries_are_indicative`, `roads_are_called_by_number_and_connectors_are_never_highways` |
| S06 | Built | `test_planning_api.py`, `test_planning_exports.py`: limits, cancelled and failed runs, nothing kept |
| S07 | Done, except that GitHub's own checks cannot run | See below |

**Open in S07.** GitHub's own checks do not run while the account's billing is locked, so tests and audit were run
locally.

**Done for S07.** The [blind test](../review/mcp_tool_eval_2026-12.md#the-25-tools-of-320-2026-12-31) of the 25 MCP tools was
repeated with fresh sessions of two models: 141 of 142 answers name the right tool, and five faults it showed are corrected. A later run on the final data named
the right tool in all 85 answers.

The Linux image was built and run in a virtual machine with Docker 29 on Debian 12, read-only, with 2 GB of memory and two
processors. The smoke test, all 25 tools and every file of the atlas passed. It was ready after 10 seconds and used 0.8 GB.
In MCP-only mode the atlas and the REST API answer 404. A file put beside the atlas did not get into the image.

All 3,256 tests pass, on pandas 3.1.2 in the working copy and on 2.3.3 in a clean copy of the files as Git
stores them. The population estimates and all files of the atlas come out the same, byte for byte, on both versions. The
first comparison had found two faults, both corrected: a missing name written as "nan", and rounding noise in village
medians that broke ties differently.

## Timings

Measured from 30 December 2026 to 2 January 2027 on a laptop with 16 threads and 16 GB, Windows 11, Python 3.11, data and graph loaded unless said
otherwise. S07 asked for a four-core machine.

| Workload | Target | Measured |
|---|---|---|
| One district, 22 ports, baseline and five rate cases, 20 different districts | 95% under 3 s | 0.02 s; the first after a start 0.6 s |
| 25 sites and 200 customers, 5,000 routes | Progress within 2 s, a sign at each batch, stop at the next batch | 16.5 s in all; progress at once, at most 5 s between signs; stops at once |
| The same study with another time limit | Under 2 s | 0.8 s |
| A new expressway for all 780 districts | Stages shown, under 8 GB of memory | 5.7 s, 0.7 GB |
| A month of 2,000 shipments, 20,000 combinations | 120 s for the solver | 1.7 s, proven best (500 shipments with 10 sites: 1.6 s) |
| Atlas: list of districts usable, 20 openings | 95% within 3 s | 0.19 to 0.34 s |
| Atlas: change of a filter, 20 times | 95% within 0.3 s | 0.17 to 0.27 s |
| Atlas: villages of the largest district (5,716) | none | 2.5 to 5.2 s |
| First warehouse or what-if study after a start of the server | none | 36 s, of which 32 s load the highway network and check it; the next one 0.1 s |
