# Data Audit Report

Checks: 684 — PASS 670 / WARN 14 / FAIL 0

Stage: full geometry/recomputation

| dataset | check | status | severity | detail |
| --- | --- | --- | --- | --- |
| states_lgd | 36 states/UTs | PASS | FAIL | 36 |
| states_lgd | valid geometries | PASS | FAIL |  |
| states_lgd | no null state names | PASS | FAIL |  |
| states_lgd | official map: Aksai Chin in Ladakh | PASS | FAIL | Ladakh |
| states_lgd | official map: Gilgit in Ladakh | PASS | FAIL | Ladakh |
| states_lgd | official map: Muzaffarabad in Jammu and Kashmir | PASS | FAIL | Jammu and Kashmir |
| states_lgd | official map: Mirpur in Jammu and Kashmir | PASS | FAIL | Jammu and Kashmir |
| states_lgd | official map: Tawang in Arunachal Pradesh | PASS | FAIL | Arunachal Pradesh |
| states_2011 | official map: Aksai Chin in Ladakh | PASS | FAIL | Ladakh |
| states_2011 | official map: Gilgit in Ladakh | PASS | FAIL | Ladakh |
| states_2011 | official map: Muzaffarabad in Jammu and Kashmir | PASS | FAIL | Jammu and Kashmir |
| states_2011 | official map: Mirpur in Jammu and Kashmir | PASS | FAIL | Jammu and Kashmir |
| states_2011 | official map: Tawang in Arunachal Pradesh | PASS | FAIL | Arunachal Pradesh |
| districts_lgd | valid geometries | PASS | FAIL |  |
| districts_lgd | no CR/LF in names | PASS | FAIL |  |
| districts_lgd | per-state counts == verified reference | PASS | FAIL | all 36 match |
| districts_lgd | J&K = 20 coded + Mirpur and Muzaffarabad (null code) | PASS | FAIL | 22 rows, 2 null-coded |
| subdistricts_lgd | >=6,500 features | PASS | FAIL | 6636 |
| subdistricts_lgd | valid geometries | PASS | FAIL |  |
| subdistricts_lgd | no CR/LF in names | PASS | FAIL |  |
| subdistricts_lgd | district codes join to districts layer | PASS | FAIL |  |
| subdistricts_lgd | no within-state duplicate sub_district_code | PASS | FAIL | 0 within-state dup rows |
| subdistricts_lgd | national duplicate sub_district_code limited to documented raw ABDB collisions | PASS | FAIL | codes=['3606', '6148', '6479'] |
| subdistricts_lgd | parquet sub_district_code matches gpkg | PASS | FAIL | gpkg=6636, parquet=6636 |
| districts_lgd | district_code is an official LGD code of the same state | PASS | FAIL | 776 coded |
| districts_lgd | census2011_code matches the LGD directory | PASS | FAIL | [] |
| districts_lgd | LGD district codes unique nationally | PASS | FAIL |  |
| districts_lgd | only Nazul, Shahdara, Mirpur and Muzaffarabad lack an LGD code | PASS | FAIL | ['MIRPUR', 'MUZAFFARABAD', 'NAZUL', 'SHAHDARA'] |
| rail_stations | international stations DSN + DHCA present with blank state | PASS | FAIL | 2 found |
| rail_stations | coords in India bbox (international stations excluded) | PASS | FAIL |  |
| rail_stations | every non-international station has a polygon state | PASS | FAIL | 0 blank |
| rail_stations | no two stations share identical (latitude, longitude) | PASS | FAIL |  |
| rail_stations | unique station codes | PASS | WARN | 0 dup codes |
| station_categories | NSG1 count sane (15-30) | PASS | WARN | 22 |
| station_categories | >=90% codes join to stations | PASS | FAIL | 98.6% |
| station_categories | every NSG1-NSG4 station is in the station register | PASS | FAIL | 0 missing: |
| freight_terminals | 84 GCT rows | PASS | FAIL | 84 |
| freight_terminals | 84/84 geocoded (0 coordinate-pending) | PASS | FAIL | 84 geocoded |
| freight_terminals | geocoded coords in bbox | PASS | FAIL |  |
| freight_terminals | each coordinate lies in its own state | PASS | FAIL |  |
| terminal_register | facilities and dated statements follow the rules of the register | PASS | FAIL |  |
| dfc_network | exists | PASS | FAIL |  |
| dfc_network | valid geometries | PASS | FAIL |  |
| dfc_network | 3 corridors (WDFC, EDFC, Dadri-Khurja link) | PASS | FAIL | 3 |
| dfc_network | parquet row count matches GeoJSON | PASS | FAIL | 3 vs 3 |
| dfc_network | parquet valid geometries | PASS | FAIL |  |
| dfc_stations | exists | PASS | FAIL |  |
| dfc_stations | >= 40 stations | PASS | FAIL | 54 |
| dfc_stations | coordinates or a reason for both being pending | PASS | FAIL | 52 located, 2 pending |
| dfc_stations | each point in its own state and district, near its named place | PASS | FAIL |  |
| hubs | ports.csv: schema | PASS | FAIL |  |
| hubs | ports.csv: hub_code unique, PRT-NNN | PASS | FAIL |  |
| hubs | ports.csv: coord_precision values; pending exactly where coordinates are missing | PASS | FAIL |  |
| hubs | ports.csv: hub_type values | PASS | FAIL |  |
| hubs | ports.csv: >= 12 rows | PASS | FAIL | 22 |
| hubs | ports.csv: coords in bbox + per-row source | PASS | FAIL |  |
| hubs | ports.csv: rows without coordinates are marked coordinate pending | PASS | FAIL | 0 pending |
| hubs | ports.csv: each point in its own state (5 km coastal tolerance) | PASS | FAIL |  |
| hubs | ports.csv: unlocode filled for every port, unique, INXXX | PASS | FAIL | 0 blank |
| hubs | ports.csv: no Wikipedia source_url (official sources only) | PASS | FAIL | 0 Wikipedia URLs |
| hubs | icps.csv: schema | PASS | FAIL |  |
| hubs | icps.csv: hub_code unique, ICP-NNN | PASS | FAIL |  |
| hubs | icps.csv: coord_precision values; pending exactly where coordinates are missing | PASS | FAIL |  |
| hubs | icps.csv: hub_type values | PASS | FAIL |  |
| hubs | icps.csv: >= 15 rows | PASS | FAIL | 19 |
| hubs | icps.csv: coords in bbox + per-row source | PASS | FAIL |  |
| hubs | icps.csv: rows without coordinates are marked coordinate pending | PASS | FAIL | 0 pending |
| hubs | icps.csv: each point in its own state (5 km coastal tolerance) | PASS | FAIL |  |
| hubs | icds.csv: schema | PASS | FAIL |  |
| hubs | icds.csv: hub_code unique, ICD-NNN | PASS | FAIL |  |
| hubs | icds.csv: coord_precision values; pending exactly where coordinates are missing | PASS | FAIL |  |
| hubs | icds.csv: hub_type values | PASS | FAIL |  |
| hubs | icds.csv: >= 30 rows | PASS | FAIL | 44 |
| hubs | icds.csv: coords in bbox + per-row source | PASS | FAIL |  |
| hubs | icds.csv: rows without coordinates are marked coordinate pending | PASS | FAIL | 0 pending |
| hubs | icds.csv: each point in its own state (5 km coastal tolerance) | PASS | FAIL |  |
| hubs | air_cargo.csv: schema | PASS | FAIL |  |
| hubs | air_cargo.csv: hub_code unique, AIR-NNN | PASS | FAIL |  |
| hubs | air_cargo.csv: coord_precision values; pending exactly where coordinates are missing | PASS | FAIL |  |
| hubs | air_cargo.csv: hub_type values | PASS | FAIL |  |
| hubs | air_cargo.csv: >= 15 rows | PASS | FAIL | 25 |
| hubs | air_cargo.csv: coords in bbox + per-row source | PASS | FAIL |  |
| hubs | air_cargo.csv: rows without coordinates are marked coordinate pending | PASS | FAIL | 0 pending |
| hubs | air_cargo.csv: each point in its own state (5 km coastal tolerance) | PASS | FAIL |  |
| hubs | air_cargo.csv: no Wikipedia source_url (official sources only) | PASS | FAIL | 0 Wikipedia URLs |
| hubs | mmlps.csv: schema | PASS | FAIL |  |
| hubs | mmlps.csv: hub_code unique, MMLP-NNN | PASS | FAIL |  |
| hubs | mmlps.csv: coord_precision values; pending exactly where coordinates are missing | PASS | FAIL |  |
| hubs | mmlps.csv: hub_type values | PASS | FAIL |  |
| hubs | mmlps.csv: >= 15 rows | PASS | FAIL | 20 |
| hubs | mmlps.csv: coords in bbox + per-row source | PASS | FAIL |  |
| hubs | mmlps.csv: rows without coordinates are marked coordinate pending | PASS | FAIL | 0 pending |
| hubs | mmlps.csv: each point in its own state (5 km coastal tolerance) | PASS | FAIL |  |
| hubs | inland_waterway_terminals.csv: schema | PASS | FAIL |  |
| hubs | inland_waterway_terminals.csv: hub_code unique, IWT-NNN | PASS | FAIL |  |
| hubs | inland_waterway_terminals.csv: coord_precision values; pending exactly where coordinates are missing | PASS | FAIL |  |
| hubs | inland_waterway_terminals.csv: hub_type values | PASS | FAIL |  |
| hubs | inland_waterway_terminals.csv: >= 30 rows | PASS | FAIL | 40 |
| hubs | inland_waterway_terminals.csv: coords in bbox + per-row source | PASS | FAIL |  |
| hubs | inland_waterway_terminals.csv: rows without coordinates are marked coordinate pending | PASS | FAIL | 0 pending |
| hubs | inland_waterway_terminals.csv: each point in its own state (5 km coastal tolerance) | PASS | FAIL |  |
| hubs | fci_depots.csv: schema | PASS | FAIL |  |
| hubs | fci_depots.csv: hub_code unique, FCI-NNN | PASS | FAIL |  |
| hubs | fci_depots.csv: coord_precision values; pending exactly where coordinates are missing | PASS | FAIL |  |
| hubs | fci_depots.csv: hub_type values | PASS | FAIL |  |
| hubs | fci_depots.csv: >= 40 rows | PASS | FAIL | 77 |
| hubs | fci_depots.csv: coords in bbox + per-row source | PASS | FAIL |  |
| hubs | fci_depots.csv: rows without coordinates are marked coordinate pending | PASS | FAIL | 0 pending |
| hubs | fci_depots.csv: each point in its own state (5 km coastal tolerance) | PASS | FAIL |  |
| hubs | points match the site review or lie within 10 km of the place they name, where that is known | PASS | FAIL |  |
| hubs | every other point has a place of its name to compare it with | WARN | WARN | 29 checked for their state only: Demchok (planned/under development); ICD Kochi (Edappally); Farrakka Terminal; Amravati Terminal; Muktyala Terminal; Paradip Terminal; FCI Depot Bengaluru; FCI Depot Kochi; FCI Depot Itanagar; Vadalapudi; Jaggayyapet; Ramnagar FCI GCT Terminal; Lajkura; Virochan Nagar; Farukh Nagar; Shivpoor; Phulbasiya; Gua; Taloja Panchanand; New Makardhokda; Ghuggus; Moorsa; Dinegaon; Jaipur Keonjhar Road; Ras Babra; Tondiarpet Marshalling Yard; Salaibanwa; Campieganj; Shriraj Nagar |
| hubs | source_url as recorded in hub_source_check.csv | PASS | FAIL |  |
| hubs | every checked row has a document that names the facility | WARN | WARN | 8 rows without one: ICD Ranchi; ICD Bhubaneswar; ICD Siliguri; ICD Rajkot; ICD Thiruvananthapuram; CFS Urse (JNPT hinterland); Zorinpui ICP; Sunauli ICP |
| hubs | no defence, space or nuclear site in any hub file | PASS | FAIL |  |
| industrial_nodes | district and LGD district_code = the polygon containing the point, in its own state | PASS | FAIL |  |
| pm_mitra_parks | district and LGD district_code = the polygon containing the point, in its own state | PASS | FAIL |  |
| cold_chain_storages | district and LGD district_code = the polygon containing the point, in its own state | PASS | FAIL |  |
| enam_mandis | district and LGD district_code = the polygon containing the point, in its own state | PASS | FAIL |  |
| industrial_nodes | exists | PASS | FAIL |  |
| industrial_nodes | >= 20 nodes | PASS | FAIL | 20 |
| industrial_nodes | coords in bbox | PASS | FAIL |  |
| pm_mitra_parks | exists | PASS | FAIL |  |
| pm_mitra_parks | 7 parks | PASS | FAIL | 7 |
| pm_mitra_parks | coords in bbox | PASS | FAIL |  |
| cold_chain_storages | exists | PASS | FAIL |  |
| cold_chain_storages | >= 10 storages | PASS | FAIL | 15 |
| cold_chain_storages | coords in bbox | PASS | FAIL |  |
| enam_mandis | exists | PASS | FAIL |  |
| enam_mandis | >= 15 mandis | PASS | FAIL | 16 |
| enam_mandis | coords in bbox | PASS | FAIL |  |
| industrial_estates | >= 300 named estates | PASS | FAIL | 318 |
| industrial_estates | every name is an estate; no defence, space or nuclear site | PASS | FAIL |  |
| industrial_estates | hub_code unique, EST-NNNN | PASS | FAIL |  |
| industrial_estates | coords in bbox | PASS | FAIL |  |
| industrial_estates | parquet row count matches CSV | PASS | FAIL | 318 vs 318 |
| rail_freight | schema | PASS | FAIL |  |
| rail_freight | >= 50 series | PASS | FAIL | 66 |
| rail_freight | FY23-24 anchor matches Economic Survey Table 1.27A (1,588.06 MT excl. KRCL) | PASS | FAIL | 1588.06 MT |
| rail_freight | FY24-25 anchor matches Economic Survey Table 1.27A (1,614.9 MT excl. KRCL) | PASS | FAIL | 1614.9 MT |
| port_throughput | schema | PASS | FAIL |  |
| port_throughput | >= 60 series | PASS | FAIL | 65 |
| port_throughput | FY23-24 anchor matches IPA (819.23 MT) | PASS | FAIL | 819.23 MT |
| port_throughput | Paradip is #1 major port (>= 140 MT) | PASS | FAIL | 145.38 MT |
| freight | parts add up to national rows (<1%) | PASS | FAIL |  |
| road_indicators | schema | PASS | FAIL |  |
| road_indicators | >= 10 series | PASS | FAIL | 11 |
| census | 640 districts | PASS | FAIL | 640 |
| census | population total exact | PASS | FAIL | 1,210,854,977 |
| census | district keys join to 2011 boundaries | PASS | WARN | 14 unmatched, e.g. [('andaman and nicobar islands', 'north and middle andaman'), ('bihar', 'kaimur (bhabua)'), ('chhattisgarh', 'janjgir - champa'), ('jammu and kashmir', 'leh(ladakh)'), ('madhya pradesh', 'khandwa (east nimar)')] |
| population_estimates | 780 current districts | PASS | FAIL | 780 |
| population_estimates | total equals the Census | PASS | FAIL | 1,210,854,977 |
| population_estimates | every state's districts add up to its Census total | PASS | FAIL | 34 states and groups compared |
| population_estimates | census2011 districts carry a figure of the Census | PASS | FAIL | 408 districts |
| population_estimates | valid allocation methods | PASS | FAIL | {'census2011': 408, 'subdistrict_census': 205, 'village_census': 153, 'land_share': 14} |
| population_estimates | residents of villages are in the district of their village (up to 2% of a state on borders) | PASS | FAIL | Arunachal Pradesh 0.00%, Assam 0.13%, Himachal Pradesh 0.00%, Jammu and Kashmir 0.26%, Ladakh 0.00%, Manipur 1.19%, Meghalaya 0.01%, Mizoram 0.03%, Nagaland 0.00% |
| population_estimates | only Nazul, Mirpur and Muzaffarabad have no counted residents | PASS | FAIL | [('Delhi', 'NAZUL'), ('Jammu and Kashmir', 'MIRPUR'), ('Jammu and Kashmir', 'MUZAFFARABAD')] |
| population_projections | 36 states/UTs | PASS | FAIL | 36 |
| population_projections | district 2026 projection conserves MoHFW state total | PASS | FAIL | 1,423,436,000 vs 1,423,436,000 |
| census_subdistricts | subdistricts == 5988 | PASS | FAIL |  |
| census_subdistricts | composite key unique | PASS | FAIL |  |
| census_subdistricts | population == 1,210,854,977 | PASS | FAIL |  |
| census_subdistricts | male + female == population | PASS | FAIL |  |
| census_subdistricts | rural + urban == population | PASS | FAIL |  |
| census_subdistricts | 640/640 districts match district table | PASS | FAIL |  |
| census_subdistricts | no null states or districts | PASS | FAIL |  |
| census_subdistricts | non-subdistrict (99999) flag consistent | PASS | FAIL |  |
| census_subdistricts | literates + illiterates == population | PASS | FAIL |  |
| census_subdistricts | workers + non_workers == population | PASS | FAIL |  |
| census_subdistricts | main + marginal == total_workers | PASS | FAIL |  |
| census_subdistricts | worker categories == total_workers | PASS | FAIL |  |
| census_subdistricts | zero-padded composite keys (2/3/5 digits) | PASS | FAIL |  |
| lgd_subdistricts | schema | PASS | FAIL | ['state_code', 'state', 'district_code', 'district', 'sub_district_code', 'sub_district_name', 'census2011_code'] |
| lgd_subdistricts | >= 6,500 sub-districts across 36 states | PASS | FAIL | 7112 rows, 36 states |
| lgd_subdistricts | sub_district_code non-null and unique | PASS | FAIL |  |
| lgd_subdistricts | census2011_code values are 5-digit zero-padded strings | PASS | FAIL | 5568 populated |
| lgd_subdistricts | census2011_code joins to Census 2011 sub-district PCA (>= 99%) | PASS | FAIL | 5567/5568 (99.98%) |
| geoparquet | NH parquet row count matches GeoJSON | PASS | FAIL | 203961 vs 203961 |
| geoparquet | NH parquet valid geometries | PASS | FAIL |  |
| geoparquet | districts parquet has 780 rows | PASS | FAIL | 780 |
| geoparquet | districts parquet valid geometries | PASS | FAIL |  |
| geoparquet | subdistricts parquet >= 6,500 features | PASS | FAIL | 6636 |
| catalog | parses | PASS | FAIL |  |
| catalog | all committed paths exist | PASS | FAIL |  |
| baseline | counts match baseline | PASS | FAIL | 107 series stable |
| nh_network | valid geometries | PASS | FAIL |  |
| nh_network | NH numbers clean | PASS | FAIL | 0 odd values |
| nh_network | gap-fill links come with the reviewed long-detour list | PASS | FAIL | nh_long_detours.csv |
| nh_network | gap-fill links: NH from own ref, main road class, OSM way id | PASS | FAIL | 62579 links; 0 odd nh, 0 odd class, 0 bad osm_id |
| nh_network | 500-800 distinct routes | PASS | WARN | 641 |
| pune_sample | exists | PASS | FAIL |  |
| toll_plazas | exists | PASS | FAIL |  |
| toll_plazas | schema | PASS | FAIL |  |
| toll_plazas | >= 1,500 rows | PASS | FAIL | 1585 |
| toll_plazas | toll_id unique, TPL-NNNN | PASS | FAIL |  |
| toll_plazas | osm_node_id unique and positive | PASS | FAIL |  |
| toll_plazas | source_url = https://www.openstreetmap.org/(node\|way)/<osm_node_id> | PASS | FAIL |  |
| toll_plazas | coords in India bbox | PASS | FAIL |  |
| stage4 | manifest matches the outputs, inputs and code | PASS | FAIL |  |
| matrix | ports.csv and the gravity model list the same commercial ports | PASS | FAIL |  |
| matrix | ports.csv and the gravity model list the same major ports | PASS | FAIL |  |
| summary | expected columns | PASS | FAIL |  |
| matrix | expected columns | PASS | FAIL |  |
| freight | expected columns | PASS | FAIL |  |
| hinterland | expected columns | PASS | FAIL |  |
| summary | same districts and codes as the district layer, in order | PASS | FAIL | 780 rows |
| summary | population from the estimates file | PASS | FAIL | 780 rows |
| summary | island flag | PASS | FAIL | 780 rows |
| matrix | same districts and codes as the district layer, in order | PASS | FAIL | 780 rows |
| freight | same districts and codes as the district layer, in order | PASS | FAIL | 780 rows |
| freight | population from the estimates file | PASS | FAIL | 780 rows |
| freight | island flag | PASS | FAIL | 780 rows |
| hinterland | same districts and codes as the district layer, in order | PASS | FAIL | 780 rows |
| hinterland | population from the estimates file | PASS | FAIL | 780 rows |
| hinterland | island flag | PASS | FAIL | 780 rows |
| summary | Parquet equals CSV | PASS | FAIL | 780 rows |
| summary | plausible route to the nearest rail_station | PASS | FAIL | 780 rows |
| summary | plausible route to the nearest freight_terminal | PASS | FAIL | 780 rows |
| summary | plausible route to the nearest port | PASS | FAIL | 780 rows |
| summary | plausible route to the nearest icd | PASS | FAIL | 780 rows |
| summary | plausible route to the nearest mmlp | PASS | FAIL | 780 rows |
| summary | plausible route to the nearest air_cargo | PASS | FAIL | 780 rows |
| summary | plausible route to the nearest icp | PASS | FAIL | 780 rows |
| summary | plausible route to the nearest toll_plaza | PASS | FAIL | 780 rows |
| summary | plausible route to the nearest expressway | PASS | FAIL | 780 rows |
| matrix | plausible route to deendayal_(kandla) | PASS | FAIL | 780 rows |
| matrix | plausible route to mumbai | PASS | FAIL | 780 rows |
| matrix | plausible route to jawaharlal_nehru_(jnpt/navi_mumbai) | PASS | FAIL | 780 rows |
| matrix | plausible route to mormugao | PASS | FAIL | 780 rows |
| matrix | plausible route to new_mangalore | PASS | FAIL | 780 rows |
| matrix | plausible route to cochin | PASS | FAIL | 780 rows |
| matrix | plausible route to v.o._chidambaranar_(tuticorin) | PASS | FAIL | 780 rows |
| matrix | plausible route to chennai | PASS | FAIL | 780 rows |
| matrix | plausible route to kamarajar_(ennore) | PASS | FAIL | 780 rows |
| matrix | plausible route to visakhapatnam | PASS | FAIL | 780 rows |
| matrix | plausible route to paradip | PASS | FAIL | 780 rows |
| matrix | plausible route to kolkata_(syama_prasad_mookerjee)_incl._haldia_dock_complex | PASS | FAIL | 780 rows |
| matrix | plausible route to mundra | PASS | FAIL | 780 rows |
| matrix | plausible route to pipavav | PASS | FAIL | 780 rows |
| matrix | plausible route to hazira | PASS | FAIL | 780 rows |
| matrix | plausible route to dahej | PASS | FAIL | 780 rows |
| matrix | plausible route to dhamra | PASS | FAIL | 780 rows |
| matrix | plausible route to gangavaram | PASS | FAIL | 780 rows |
| matrix | plausible route to krishnapatnam | PASS | FAIL | 780 rows |
| matrix | plausible route to karaikal | PASS | FAIL | 780 rows |
| matrix | plausible route to vizhinjam_international_seaport | PASS | FAIL | 780 rows |
| matrix | plausible route to kattupalli | PASS | FAIL | 780 rows |
| matrix | no mainland port route from an island | PASS | FAIL | 780 rows |
| summary | minutes to the highway follow from the distance | PASS | FAIL | 780 rows |
| summary | nearest rail_station is in its source file, at the stated straight-line distance | PASS | FAIL | 780 rows |
| summary | nearest freight_terminal is in its source file, at the stated straight-line distance | PASS | FAIL | 780 rows |
| summary | nearest port is in its source file, at the stated straight-line distance | PASS | FAIL | 780 rows |
| summary | nearest icd is in its source file, at the stated straight-line distance | PASS | FAIL | 780 rows |
| summary | nearest mmlp is in its source file, at the stated straight-line distance | PASS | FAIL | 780 rows |
| summary | nearest air_cargo is in its source file, at the stated straight-line distance | PASS | FAIL | 780 rows |
| summary | nearest icp is in its source file, at the stated straight-line distance | PASS | FAIL | 780 rows |
| summary | nearest toll_plaza is in its source file, at the stated straight-line distance | PASS | FAIL | 780 rows |
| summary | no major port is faster than the nearest port | PASS | FAIL | 780 rows |
| summary | a nearest major port repeats the matrix values | PASS | FAIL | 780 rows |
| freight | costs recomputed from the summary | PASS | FAIL | 780 rows |
| hinterland | gravity shares recomputed from the matrix | PASS | FAIL | 780 rows |
| isochrones_major_port | every source hub and threshold, in order | PASS | FAIL | 88 of 88 |
| isochrones_major_port | known status; a valid polygon exactly when the status is ok | PASS | FAIL | 88 rows |
| isochrones_major_port | snap distance, feeder time and node counts agree with the status | PASS | FAIL | 88 rows |
| isochrones_major_port | a longer drive reaches more nodes and contains the shorter catchment | PASS | FAIL | 88 rows |
| isochrones_major_port | no catchment stops at the edge of a separate network piece | PASS | WARN |  |
| isochrones_mmlp | every source hub and threshold, in order | PASS | FAIL | 60 of 60 |
| isochrones_mmlp | known status; a valid polygon exactly when the status is ok | PASS | FAIL | 60 rows |
| isochrones_mmlp | snap distance, feeder time and node counts agree with the status | PASS | FAIL | 60 rows |
| isochrones_mmlp | a longer drive reaches more nodes and contains the shorter catchment | PASS | FAIL | 60 rows |
| isochrones_mmlp | no catchment stops at the edge of a separate network piece | PASS | WARN |  |
| graph | the manifest describes the graph built from the source | PASS | FAIL | 561223 nodes, 1588088 edges |
| summary | sampled districts recomputed on the graph (24) | PASS | FAIL | 24 rows |
| matrix | sampled districts recomputed on the graph (24) | PASS | FAIL | 24 rows |
| isochrones_major_port | road snaps recomputed on the graph | PASS | FAIL | 22 rows |
| isochrones_major_port | catchments recomputed on the graph | PASS | FAIL | 88 rows |
| isochrones_major_port | catchments hold the nodes reached and stay on land (not using the producer's hull) | PASS | FAIL | 88 rows |
| isochrones_mmlp | road snaps recomputed on the graph | PASS | FAIL | 20 rows |
| isochrones_mmlp | catchments recomputed on the graph | PASS | FAIL | 60 rows |
| isochrones_mmlp | catchments hold the nodes reached and stay on land (not using the producer's hull) | PASS | FAIL | 60 rows |
| route_detours | every reviewed detour has a reason | PASS | FAIL |  |
| route_detours | long detours (road > 3x straight, > 100 km longer) are all reviewed | PASS | FAIL | 29 flagged; unreviewed: |
| route_detours | reviewed list has no resolved entries | PASS | WARN | 0 no longer flagged |
| villages | village files for all 36 states/UTs | PASS | FAIL | missing=[] extra=[] |
| villages | NWDP village population sums == Census 2011 state totals (±0.05%) | PASS | FAIL | 8 states (J&K incl. Ladakh) |
| villages | andaman_and_nicobar_islands: full schema | PASS | FAIL |  |
| villages | andaman_and_nicobar_islands: village names present | PASS | WARN | 0 blank in SoI source |
| villages | andaman_and_nicobar_islands: geometries valid+non-empty | PASS | FAIL |  |
| villages | andaman_and_nicobar_islands: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | andaman_and_nicobar_islands: state column == 'Andaman and Nicobar Islands' on every row | PASS | FAIL | values ["'Andaman and Nicobar Islands'"] |
| villages | andaman_and_nicobar_islands: code columns are text | PASS | FAIL |  |
| villages | andaman_and_nicobar_islands: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | andaman_and_nicobar_islands: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | andaman_and_nicobar_islands: count vs census-2011 soft ref | PASS | WARN | 582 vs 550 (x1.06) |
| villages | andaman_and_nicobar_islands: districts covered == districts layer | PASS | WARN | 3/3 |
| villages | andhra_pradesh: full schema | PASS | FAIL |  |
| villages | andhra_pradesh: village names present | WARN | WARN | 15 blank in SoI source |
| villages | andhra_pradesh: geometries valid+non-empty | PASS | FAIL |  |
| villages | andhra_pradesh: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | andhra_pradesh: state column == 'Andhra Pradesh' on every row | PASS | FAIL | values ["'Andhra Pradesh'"] |
| villages | andhra_pradesh: code columns are text | PASS | FAIL |  |
| villages | andhra_pradesh: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | andhra_pradesh: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | andhra_pradesh: districts covered == districts layer | PASS | WARN | 26/26 |
| villages | arunachal_pradesh: full schema | PASS | FAIL |  |
| villages | arunachal_pradesh: village names present | PASS | WARN | 0 blank in SoI source |
| villages | arunachal_pradesh: geometries valid+non-empty | PASS | FAIL |  |
| villages | arunachal_pradesh: file names its source | PASS | FAIL | Village boundaries: Survey of India, via the National Water Data Portal (National Water Informatics Centre, Ministry of Jal Shakti), Government of India |
| villages | arunachal_pradesh: state column == 'Arunachal Pradesh' on every row | PASS | FAIL | values ["'Arunachal Pradesh'"] |
| villages | arunachal_pradesh: code columns are text | PASS | FAIL |  |
| villages | arunachal_pradesh: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | arunachal_pradesh: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | arunachal_pradesh: districts covered == districts layer | PASS | WARN | 27/27 |
| villages | assam: full schema | PASS | FAIL |  |
| villages | assam: village names present | PASS | WARN | 0 blank in SoI source |
| villages | assam: geometries valid+non-empty | PASS | FAIL |  |
| villages | assam: file names its source | PASS | FAIL | Village boundaries: Survey of India, via the National Water Data Portal (National Water Informatics Centre, Ministry of Jal Shakti), Government of India |
| villages | assam: state column == 'Assam' on every row | PASS | FAIL | values ["'Assam'"] |
| villages | assam: code columns are text | PASS | FAIL |  |
| villages | assam: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | assam: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | assam: districts covered == districts layer | PASS | WARN | 35/35 |
| villages | bihar: full schema | PASS | FAIL |  |
| villages | bihar: village names present | PASS | WARN | 0 blank in SoI source |
| villages | bihar: geometries valid+non-empty | PASS | FAIL |  |
| villages | bihar: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | bihar: state column == 'Bihar' on every row | PASS | FAIL | values ["'Bihar'"] |
| villages | bihar: code columns are text | PASS | FAIL |  |
| villages | bihar: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | bihar: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | bihar: count vs census-2011 soft ref | PASS | WARN | 44082 vs 45103 (x0.98) |
| villages | bihar: districts covered == districts layer | PASS | WARN | 38/38 |
| villages | chandigarh: full schema | PASS | FAIL |  |
| villages | chandigarh: village names present | PASS | WARN | 0 blank in SoI source |
| villages | chandigarh: geometries valid+non-empty | PASS | FAIL |  |
| villages | chandigarh: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | chandigarh: state column == 'Chandigarh' on every row | PASS | FAIL | values ["'Chandigarh'"] |
| villages | chandigarh: code columns are text | PASS | FAIL |  |
| villages | chandigarh: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | chandigarh: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | chandigarh: count vs census-2011 soft ref | WARN | WARN | 35 vs 24 (x1.46) |
| villages | chandigarh: districts covered == districts layer | PASS | WARN | 1/1 |
| villages | chhattisgarh: full schema | PASS | FAIL |  |
| villages | chhattisgarh: village names present | WARN | WARN | 25 blank in SoI source |
| villages | chhattisgarh: geometries valid+non-empty | PASS | FAIL |  |
| villages | chhattisgarh: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | chhattisgarh: state column == 'Chhattisgarh' on every row | PASS | FAIL | values ["'Chhattisgarh'"] |
| villages | chhattisgarh: code columns are text | PASS | FAIL |  |
| villages | chhattisgarh: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | chhattisgarh: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | chhattisgarh: count vs census-2011 soft ref | PASS | WARN | 22013 vs 20126 (x1.09) |
| villages | chhattisgarh: districts covered == districts layer | PASS | WARN | 33/33 |
| villages | dadra_and_nagar_haveli_and_daman_and_diu: full schema | PASS | FAIL |  |
| villages | dadra_and_nagar_haveli_and_daman_and_diu: village names present | PASS | WARN | 0 blank in SoI source |
| villages | dadra_and_nagar_haveli_and_daman_and_diu: geometries valid+non-empty | PASS | FAIL |  |
| villages | dadra_and_nagar_haveli_and_daman_and_diu: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | dadra_and_nagar_haveli_and_daman_and_diu: state column == 'Dadra and Nagar Haveli and Daman and Diu' on every row | PASS | FAIL | values ["'Dadra and Nagar Haveli and Daman and Diu'"] |
| villages | dadra_and_nagar_haveli_and_daman_and_diu: code columns are text | PASS | FAIL |  |
| villages | dadra_and_nagar_haveli_and_daman_and_diu: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | dadra_and_nagar_haveli_and_daman_and_diu: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | dadra_and_nagar_haveli_and_daman_and_diu: count vs census-2011 soft ref | PASS | WARN | 91 vs 106 (x0.86) |
| villages | dadra_and_nagar_haveli_and_daman_and_diu: districts covered == districts layer | PASS | WARN | 3/3 |
| villages | delhi: full schema | PASS | FAIL |  |
| villages | delhi: village names present | WARN | WARN | 315 blank in SoI source |
| villages | delhi: geometries valid+non-empty | PASS | FAIL |  |
| villages | delhi: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | delhi: state column == 'Delhi' on every row | PASS | FAIL | values ["'Delhi'"] |
| villages | delhi: code columns are text | PASS | FAIL |  |
| villages | delhi: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | delhi: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | delhi: count vs census-2011 soft ref | WARN | WARN | 369 vs 112 (x3.29) |
| villages | delhi: districts covered == districts layer | PASS | WARN | 12/12 |
| villages | goa: full schema | PASS | FAIL |  |
| villages | goa: village names present | WARN | WARN | 18 blank in SoI source |
| villages | goa: geometries valid+non-empty | PASS | FAIL |  |
| villages | goa: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | goa: state column == 'Goa' on every row | PASS | FAIL | values ["'Goa'"] |
| villages | goa: code columns are text | PASS | FAIL |  |
| villages | goa: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | goa: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | goa: count vs census-2011 soft ref | PASS | WARN | 433 vs 384 (x1.13) |
| villages | goa: districts covered == districts layer | PASS | WARN | 3/3 |
| villages | gujarat: full schema | PASS | FAIL |  |
| villages | gujarat: village names present | WARN | WARN | 34 blank in SoI source |
| villages | gujarat: geometries valid+non-empty | PASS | FAIL |  |
| villages | gujarat: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | gujarat: state column == 'Gujarat' on every row | PASS | FAIL | values ["'Gujarat'"] |
| villages | gujarat: code columns are text | PASS | FAIL |  |
| villages | gujarat: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | gujarat: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | gujarat: count vs census-2011 soft ref | PASS | WARN | 19824 vs 18283 (x1.08) |
| villages | gujarat: districts covered == districts layer | PASS | WARN | 33/33 |
| villages | haryana: full schema | PASS | FAIL |  |
| villages | haryana: village names present | PASS | WARN | 0 blank in SoI source |
| villages | haryana: geometries valid+non-empty | PASS | FAIL |  |
| villages | haryana: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | haryana: state column == 'Haryana' on every row | PASS | FAIL | values ["'Haryana'"] |
| villages | haryana: code columns are text | PASS | FAIL |  |
| villages | haryana: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | haryana: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | haryana: count vs census-2011 soft ref | PASS | WARN | 7004 vs 7356 (x0.95) |
| villages | haryana: districts covered == districts layer | PASS | WARN | 22/22 |
| villages | himachal_pradesh: full schema | PASS | FAIL |  |
| villages | himachal_pradesh: village names present | PASS | WARN | 0 blank in SoI source |
| villages | himachal_pradesh: geometries valid+non-empty | PASS | FAIL |  |
| villages | himachal_pradesh: file names its source | PASS | FAIL | Village boundaries: Survey of India, via the National Water Data Portal (National Water Informatics Centre, Ministry of Jal Shakti), Government of India |
| villages | himachal_pradesh: state column == 'Himachal Pradesh' on every row | PASS | FAIL | values ["'Himachal Pradesh'"] |
| villages | himachal_pradesh: code columns are text | PASS | FAIL |  |
| villages | himachal_pradesh: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | himachal_pradesh: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | himachal_pradesh: districts covered == districts layer | PASS | WARN | 12/12 |
| villages | jammu_and_kashmir: full schema | PASS | FAIL |  |
| villages | jammu_and_kashmir: village names present | WARN | WARN | 13 blank in SoI source |
| villages | jammu_and_kashmir: geometries valid+non-empty | PASS | FAIL |  |
| villages | jammu_and_kashmir: file names its source | PASS | FAIL | Village boundaries: Survey of India, via the National Water Data Portal (National Water Informatics Centre, Ministry of Jal Shakti), Government of India |
| villages | jammu_and_kashmir: state column == 'Jammu and Kashmir' on every row | PASS | FAIL | values ["'Jammu and Kashmir'"] |
| villages | jammu_and_kashmir: code columns are text | PASS | FAIL |  |
| villages | jammu_and_kashmir: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | jammu_and_kashmir: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | jammu_and_kashmir: districts covered == districts layer | PASS | WARN | 22/22 |
| villages | jharkhand: full schema | PASS | FAIL |  |
| villages | jharkhand: village names present | WARN | WARN | 4 blank in SoI source |
| villages | jharkhand: geometries valid+non-empty | PASS | FAIL |  |
| villages | jharkhand: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | jharkhand: state column == 'Jharkhand' on every row | PASS | FAIL | values ["'Jharkhand'"] |
| villages | jharkhand: code columns are text | PASS | FAIL |  |
| villages | jharkhand: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | jharkhand: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | jharkhand: count vs census-2011 soft ref | PASS | WARN | 32565 vs 32616 (x1.00) |
| villages | jharkhand: districts covered == districts layer | PASS | WARN | 24/24 |
| villages | karnataka: full schema | PASS | FAIL |  |
| villages | karnataka: village names present | WARN | WARN | 3 blank in SoI source |
| villages | karnataka: geometries valid+non-empty | PASS | FAIL |  |
| villages | karnataka: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | karnataka: state column == 'Karnataka' on every row | PASS | FAIL | values ["'Karnataka'"] |
| villages | karnataka: code columns are text | PASS | FAIL |  |
| villages | karnataka: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | karnataka: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | karnataka: count vs census-2011 soft ref | PASS | WARN | 31024 vs 30383 (x1.02) |
| villages | karnataka: districts covered == districts layer | PASS | WARN | 31/31 |
| villages | kerala: full schema | PASS | FAIL |  |
| villages | kerala: village names present | PASS | WARN | 0 blank in SoI source |
| villages | kerala: geometries valid+non-empty | PASS | FAIL |  |
| villages | kerala: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | kerala: state column == 'Kerala' on every row | PASS | FAIL | values ["'Kerala'"] |
| villages | kerala: code columns are text | PASS | FAIL |  |
| villages | kerala: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | kerala: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | kerala: districts covered == districts layer | PASS | WARN | 14/14 |
| villages | ladakh: full schema | PASS | FAIL |  |
| villages | ladakh: village names present | PASS | WARN | 0 blank in SoI source |
| villages | ladakh: geometries valid+non-empty | PASS | FAIL |  |
| villages | ladakh: file names its source | PASS | FAIL | Village boundaries: Survey of India, via the National Water Data Portal (National Water Informatics Centre, Ministry of Jal Shakti), Government of India |
| villages | ladakh: state column == 'Ladakh' on every row | PASS | FAIL | values ["'Ladakh'"] |
| villages | ladakh: code columns are text | PASS | FAIL |  |
| villages | ladakh: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | ladakh: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | ladakh: districts covered == districts layer | PASS | WARN | 2/2 |
| villages | lakshadweep: full schema | PASS | FAIL |  |
| villages | lakshadweep: village names present | PASS | WARN | 0 blank in SoI source |
| villages | lakshadweep: geometries valid+non-empty | PASS | FAIL |  |
| villages | lakshadweep: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | lakshadweep: state column == 'Lakshadweep' on every row | PASS | FAIL | values ["'Lakshadweep'"] |
| villages | lakshadweep: code columns are text | PASS | FAIL |  |
| villages | lakshadweep: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | lakshadweep: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | lakshadweep: count vs census-2011 soft ref | PASS | WARN | 30 vs 26 (x1.15) |
| villages | lakshadweep: districts covered == districts layer | PASS | WARN | 1/1 |
| villages | madhya_pradesh: full schema | PASS | FAIL |  |
| villages | madhya_pradesh: village names present | PASS | WARN | 0 blank in SoI source |
| villages | madhya_pradesh: geometries valid+non-empty | PASS | FAIL |  |
| villages | madhya_pradesh: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | madhya_pradesh: state column == 'Madhya Pradesh' on every row | PASS | FAIL | values ["'Madhya Pradesh'"] |
| villages | madhya_pradesh: code columns are text | PASS | FAIL |  |
| villages | madhya_pradesh: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | madhya_pradesh: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | madhya_pradesh: count vs census-2011 soft ref | PASS | WARN | 58686 vs 55266 (x1.06) |
| villages | madhya_pradesh: districts covered == districts layer | PASS | WARN | 55/55 |
| villages | maharashtra: full schema | PASS | FAIL |  |
| villages | maharashtra: village names present | PASS | WARN | 0 blank in SoI source |
| villages | maharashtra: geometries valid+non-empty | PASS | FAIL |  |
| villages | maharashtra: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | maharashtra: state column == 'Maharashtra' on every row | PASS | FAIL | values ["'Maharashtra'"] |
| villages | maharashtra: code columns are text | PASS | FAIL |  |
| villages | maharashtra: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | maharashtra: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | maharashtra: count vs census-2011 soft ref | PASS | WARN | 44659 vs 43664 (x1.02) |
| villages | maharashtra: districts covered == districts layer | PASS | WARN | 36/36 |
| villages | manipur: full schema | PASS | FAIL |  |
| villages | manipur: village names present | PASS | WARN | 0 blank in SoI source |
| villages | manipur: geometries valid+non-empty | PASS | FAIL |  |
| villages | manipur: file names its source | PASS | FAIL | Village boundaries: Survey of India, via the National Water Data Portal (National Water Informatics Centre, Ministry of Jal Shakti), Government of India |
| villages | manipur: state column == 'Manipur' on every row | PASS | FAIL | values ["'Manipur'"] |
| villages | manipur: code columns are text | PASS | FAIL |  |
| villages | manipur: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | manipur: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | manipur: districts covered == districts layer | PASS | WARN | 16/16 |
| villages | meghalaya: full schema | PASS | FAIL |  |
| villages | meghalaya: village names present | PASS | WARN | 0 blank in SoI source |
| villages | meghalaya: geometries valid+non-empty | PASS | FAIL |  |
| villages | meghalaya: file names its source | PASS | FAIL | Village boundaries: Survey of India, via the National Water Data Portal (National Water Informatics Centre, Ministry of Jal Shakti), Government of India |
| villages | meghalaya: state column == 'Meghalaya' on every row | PASS | FAIL | values ["'Meghalaya'"] |
| villages | meghalaya: code columns are text | PASS | FAIL |  |
| villages | meghalaya: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | meghalaya: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | meghalaya: districts covered == districts layer | PASS | WARN | 12/12 |
| villages | mizoram: full schema | PASS | FAIL |  |
| villages | mizoram: village names present | PASS | WARN | 0 blank in SoI source |
| villages | mizoram: geometries valid+non-empty | PASS | FAIL |  |
| villages | mizoram: file names its source | PASS | FAIL | Village boundaries: Survey of India, via the National Water Data Portal (National Water Informatics Centre, Ministry of Jal Shakti), Government of India |
| villages | mizoram: state column == 'Mizoram' on every row | PASS | FAIL | values ["'Mizoram'"] |
| villages | mizoram: code columns are text | PASS | FAIL |  |
| villages | mizoram: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | mizoram: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | mizoram: districts covered == districts layer | PASS | WARN | 11/11 |
| villages | nagaland: full schema | PASS | FAIL |  |
| villages | nagaland: village names present | PASS | WARN | 0 blank in SoI source |
| villages | nagaland: geometries valid+non-empty | PASS | FAIL |  |
| villages | nagaland: file names its source | PASS | FAIL | Village boundaries: Survey of India, via the National Water Data Portal (National Water Informatics Centre, Ministry of Jal Shakti), Government of India |
| villages | nagaland: state column == 'Nagaland' on every row | PASS | FAIL | values ["'Nagaland'"] |
| villages | nagaland: code columns are text | PASS | FAIL |  |
| villages | nagaland: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | nagaland: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | nagaland: districts covered == districts layer | PASS | WARN | 16/16 |
| villages | odisha: full schema | PASS | FAIL |  |
| villages | odisha: village names present | PASS | WARN | 0 blank in SoI source |
| villages | odisha: geometries valid+non-empty | PASS | FAIL |  |
| villages | odisha: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | odisha: state column == 'Odisha' on every row | PASS | FAIL | values ["'Odisha'"] |
| villages | odisha: code columns are text | PASS | FAIL |  |
| villages | odisha: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | odisha: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | odisha: count vs census-2011 soft ref | PASS | WARN | 53025 vs 51749 (x1.02) |
| villages | odisha: districts covered == districts layer | PASS | WARN | 30/30 |
| villages | puducherry: full schema | PASS | FAIL |  |
| villages | puducherry: village names present | PASS | WARN | 0 blank in SoI source |
| villages | puducherry: geometries valid+non-empty | PASS | FAIL |  |
| villages | puducherry: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | puducherry: state column == 'Puducherry' on every row | PASS | FAIL | values ["'Puducherry'"] |
| villages | puducherry: code columns are text | PASS | FAIL |  |
| villages | puducherry: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | puducherry: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | puducherry: count vs census-2011 soft ref | PASS | WARN | 129 vs 140 (x0.92) |
| villages | puducherry: districts covered == districts layer | PASS | WARN | 2/2 |
| villages | punjab: full schema | PASS | FAIL |  |
| villages | punjab: village names present | WARN | WARN | 7 blank in SoI source |
| villages | punjab: geometries valid+non-empty | PASS | FAIL |  |
| villages | punjab: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | punjab: state column == 'Punjab' on every row | PASS | FAIL | values ["'Punjab'"] |
| villages | punjab: code columns are text | PASS | FAIL |  |
| villages | punjab: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | punjab: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | punjab: count vs census-2011 soft ref | PASS | WARN | 12830 vs 12618 (x1.02) |
| villages | punjab: districts covered == districts layer | PASS | WARN | 23/23 |
| villages | rajasthan: full schema | PASS | FAIL |  |
| villages | rajasthan: village names present | PASS | WARN | 0 blank in SoI source |
| villages | rajasthan: geometries valid+non-empty | PASS | FAIL |  |
| villages | rajasthan: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | rajasthan: state column == 'Rajasthan' on every row | PASS | FAIL | values ["'Rajasthan'"] |
| villages | rajasthan: code columns are text | PASS | FAIL |  |
| villages | rajasthan: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | rajasthan: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | rajasthan: count vs census-2011 soft ref | PASS | WARN | 46814 vs 44673 (x1.05) |
| villages | rajasthan: districts covered == districts layer | PASS | WARN | 41/41 |
| villages | sikkim: full schema | PASS | FAIL |  |
| villages | sikkim: village names present | PASS | WARN | 0 blank in SoI source |
| villages | sikkim: geometries valid+non-empty | PASS | FAIL |  |
| villages | sikkim: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | sikkim: state column == 'Sikkim' on every row | PASS | FAIL | values ["'Sikkim'"] |
| villages | sikkim: code columns are text | PASS | FAIL |  |
| villages | sikkim: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | sikkim: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | sikkim: count vs census-2011 soft ref | PASS | WARN | 447 vs 452 (x0.99) |
| villages | sikkim: districts covered == districts layer | PASS | WARN | 6/6 |
| villages | tamil_nadu: full schema | PASS | FAIL |  |
| villages | tamil_nadu: village names present | PASS | WARN | 0 blank in SoI source |
| villages | tamil_nadu: geometries valid+non-empty | PASS | FAIL |  |
| villages | tamil_nadu: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | tamil_nadu: state column == 'Tamil Nadu' on every row | PASS | FAIL | values ["'Tamil Nadu'"] |
| villages | tamil_nadu: code columns are text | PASS | FAIL |  |
| villages | tamil_nadu: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | tamil_nadu: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | tamil_nadu: count vs census-2011 soft ref | PASS | WARN | 17377 vs 16317 (x1.06) |
| villages | tamil_nadu: districts covered == districts layer | PASS | WARN | 38/38 |
| villages | telangana: full schema | PASS | FAIL |  |
| villages | telangana: village names present | PASS | WARN | 0 blank in SoI source |
| villages | telangana: geometries valid+non-empty | PASS | FAIL |  |
| villages | telangana: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | telangana: state column == 'Telangana' on every row | PASS | FAIL | values ["'Telangana'"] |
| villages | telangana: code columns are text | PASS | FAIL |  |
| villages | telangana: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | telangana: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | telangana: districts covered == districts layer | PASS | WARN | 33/33 |
| villages | tripura: full schema | PASS | FAIL |  |
| villages | tripura: village names present | PASS | WARN | 0 blank in SoI source |
| villages | tripura: geometries valid+non-empty | PASS | FAIL |  |
| villages | tripura: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | tripura: state column == 'Tripura' on every row | PASS | FAIL | values ["'Tripura'"] |
| villages | tripura: code columns are text | PASS | FAIL |  |
| villages | tripura: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | tripura: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | tripura: count vs census-2011 soft ref | PASS | WARN | 899 vs 870 (x1.03) |
| villages | tripura: districts covered == districts layer | PASS | WARN | 8/8 |
| villages | uttar_pradesh: full schema | PASS | FAIL |  |
| villages | uttar_pradesh: village names present | PASS | WARN | 0 blank in SoI source |
| villages | uttar_pradesh: geometries valid+non-empty | PASS | FAIL |  |
| villages | uttar_pradesh: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | uttar_pradesh: state column == 'Uttar Pradesh' on every row | PASS | FAIL | values ["'Uttar Pradesh'"] |
| villages | uttar_pradesh: code columns are text | PASS | FAIL |  |
| villages | uttar_pradesh: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | uttar_pradesh: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | uttar_pradesh: count vs census-2011 soft ref | PASS | WARN | 104963 vs 107276 (x0.98) |
| villages | uttar_pradesh: districts covered == districts layer | PASS | WARN | 75/75 |
| villages | uttarakhand: full schema | PASS | FAIL |  |
| villages | uttarakhand: village names present | WARN | WARN | 579 blank in SoI source |
| villages | uttarakhand: geometries valid+non-empty | PASS | FAIL |  |
| villages | uttarakhand: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | uttarakhand: state column == 'Uttarakhand' on every row | PASS | FAIL | values ["'Uttarakhand'"] |
| villages | uttarakhand: code columns are text | PASS | FAIL |  |
| villages | uttarakhand: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | uttarakhand: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | uttarakhand: count vs census-2011 soft ref | PASS | WARN | 16779 vs 16793 (x1.00) |
| villages | uttarakhand: districts covered == districts layer | PASS | WARN | 13/13 |
| villages | west_bengal: full schema | PASS | FAIL |  |
| villages | west_bengal: village names present | PASS | WARN | 0 blank in SoI source |
| villages | west_bengal: geometries valid+non-empty | PASS | FAIL |  |
| villages | west_bengal: file names its source | PASS | FAIL | Village boundaries: Survey of India, Government of India |
| villages | west_bengal: state column == 'West Bengal' on every row | PASS | FAIL | values ["'West Bengal'"] |
| villages | west_bengal: code columns are text | PASS | FAIL |  |
| villages | west_bengal: no line breaks or repeated spaces in text | PASS | FAIL | {} |
| villages | west_bengal: no 'not available' markers stored as text (NA, Null, <Null>) | PASS | FAIL | {} |
| villages | west_bengal: count vs census-2011 soft ref | PASS | WARN | 41322 vs 40852 (x1.01) |
| villages | west_bengal: districts covered == districts layer | PASS | WARN | 23/23 |
| analysis | 36 state summaries | PASS | FAIL | 36 |
| analysis | rollup has 36 states + 36 __STATE__ rows | PASS | FAIL | 36 states, 36 state rows |
| analysis | andaman_and_nicobar_islands: row count matches source | PASS | FAIL | 582 vs 582 |
| analysis | andhra_pradesh: row count matches source | PASS | FAIL | 18050 vs 18050 |
| analysis | arunachal_pradesh: row count matches source | PASS | FAIL | 5803 vs 5803 |
| analysis | assam: row count matches source | PASS | FAIL | 26662 vs 26662 |
| analysis | bihar: row count matches source | PASS | FAIL | 44082 vs 44082 |
| analysis | chandigarh: row count matches source | PASS | FAIL | 35 vs 35 |
| analysis | chhattisgarh: row count matches source | PASS | FAIL | 22013 vs 22013 |
| analysis | dadra_and_nagar_haveli_and_daman_and_diu: row count matches source | PASS | FAIL | 91 vs 91 |
| analysis | delhi: row count matches source | PASS | FAIL | 369 vs 369 |
| analysis | goa: row count matches source | PASS | FAIL | 433 vs 433 |
| analysis | gujarat: row count matches source | PASS | FAIL | 19824 vs 19824 |
| analysis | haryana: row count matches source | PASS | FAIL | 7004 vs 7004 |
| analysis | himachal_pradesh: row count matches source | PASS | FAIL | 20773 vs 20773 |
| analysis | jammu_and_kashmir: row count matches source | PASS | FAIL | 6593 vs 6593 |
| analysis | jharkhand: row count matches source | PASS | FAIL | 32565 vs 32565 |
| analysis | karnataka: row count matches source | PASS | FAIL | 31024 vs 31024 |
| analysis | kerala: row count matches source | PASS | FAIL | 1664 vs 1664 |
| analysis | ladakh: row count matches source | PASS | FAIL | 250 vs 250 |
| analysis | lakshadweep: row count matches source | PASS | FAIL | 30 vs 30 |
| analysis | madhya_pradesh: row count matches source | PASS | FAIL | 58686 vs 58686 |
| analysis | maharashtra: row count matches source | PASS | FAIL | 44659 vs 44659 |
| analysis | manipur: row count matches source | PASS | FAIL | 2674 vs 2674 |
| analysis | meghalaya: row count matches source | PASS | FAIL | 6897 vs 6897 |
| analysis | mizoram: row count matches source | PASS | FAIL | 881 vs 881 |
| analysis | nagaland: row count matches source | PASS | FAIL | 1564 vs 1564 |
| analysis | odisha: row count matches source | PASS | FAIL | 53025 vs 53025 |
| analysis | puducherry: row count matches source | PASS | FAIL | 129 vs 129 |
| analysis | punjab: row count matches source | PASS | FAIL | 12830 vs 12830 |
| analysis | rajasthan: row count matches source | PASS | FAIL | 46814 vs 46814 |
| analysis | sikkim: row count matches source | PASS | FAIL | 447 vs 447 |
| analysis | tamil_nadu: row count matches source | PASS | FAIL | 17377 vs 17377 |
| analysis | telangana: row count matches source | PASS | FAIL | 10455 vs 10455 |
| analysis | tripura: row count matches source | PASS | FAIL | 899 vs 899 |
| analysis | uttar_pradesh: row count matches source | PASS | FAIL | 104963 vs 104963 |
| analysis | uttarakhand: row count matches source | PASS | FAIL | 16779 vs 16779 |
| analysis | west_bengal: row count matches source | PASS | FAIL | 41322 vs 41322 |
| analysis | geodesic distances match stored (haryana rail_station sample) | PASS | FAIL | max delta 0.0049 km |
| analysis | geodesic distances match stored (haryana port sample) | PASS | FAIL | max delta 0.0047 km |
| analysis | geodesic distances match stored (kerala rail_station sample) | PASS | FAIL | max delta 0.0050 km |
| analysis | geodesic distances match stored (kerala port sample) | PASS | FAIL | max delta 0.0049 km |
| analysis | geodesic distances match stored (andaman_and_nicobar_islands rail_station sample) | PASS | FAIL | max delta 0.0049 km |
| analysis | geodesic distances match stored (andaman_and_nicobar_islands port sample) | PASS | FAIL | max delta 0.0049 km |
| analysis | geodesic distances match stored (sikkim rail_station sample) | PASS | FAIL | max delta 0.0050 km |
| analysis | geodesic distances match stored (sikkim port sample) | PASS | FAIL | max delta 0.0039 km |
| analysis | village names and codes carry no line breaks or repeated spaces | PASS | FAIL |  |
| analysis | village district_code == containing current-district polygon | PASS | FAIL | 658248 rows checked, 142 nearest-polygon fallbacks; bad: [] |
| analysis | district summaries: one row per current LGD district | PASS | FAIL |  |
| analysis | national summary parquet == csv | PASS | FAIL |  |
| analysis | subdistrict access: districts are current LGD (state, code, name) | PASS | FAIL | 0 of 6636 rows |
| analysis | state rows == sum of district rows | PASS | FAIL | [] |
