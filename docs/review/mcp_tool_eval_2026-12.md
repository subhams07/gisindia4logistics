# MCP tool selection and answer sizes (December 2026)

A follow-up to [`mcp_evaluation_2026-12.md`](mcp_evaluation_2026-12.md), on the 23-tool server of 2.4.0. It
asks two questions:

- With 23 tools, several of them close in purpose (four routing tools, three ways to find a place or
  facility), does an assistant pick the right one?
- Do the answers fit in an assistant's context?

The harness is [`scripts/audit/eval_mcp_tools.py`](../../scripts/audit/eval_mcp_tools.py). Its questions are
written the way a user would ask them: one per tool, plus five where the right tool repeats, so a tool
cannot be picked by elimination. Each question lists the tool or tools that answer it and has one
canonical call.

## Method

| Step | Command | What it checks |
|---|---|---|
| Answer sizes | `eval_mcp_tools.py payloads` | Runs every canonical call, then the widest call each schema allows (maximum limits, a Leh–Kanniyakumari route with full geometry, 50 districts compared). Reports bytes and approximate tokens. |
| Selection | `eval_mcp_tools.py prompt` | Writes the server instructions, the tool catalogue and the questions. An assistant in a fresh context, seeing nothing else, gives the first call it would make for each question. |
| Scoring | `eval_mcp_tools.py score answers.json` | Checks each pick against the expected tools, runs the call with the assistant's own arguments, and reports any error and its hint. |
| Shortcut | `eval_mcp_tools.py anthropic --model <id>` | Selection and scoring in one go through the Messages API, with the catalogue passed as tools. Needs `ANTHROPIC_API_KEY`. |

The selection run used two models, a mid-size one and a small one, each in a fresh context, on 28 questions.
The small model was run again after the fixes.

## Results

| Run | Right tool | Calls that ran |
|---|---|---|
| Before, mid-size model | 27/28 | 26/28 |
| Before, small model | 27/28 | 25/28 |
| After, small model | **28/28** | **28/28** |

Neither model confused the overlapping tools:

- the four routing tools: quick coordinate route, route plan, tolls along a route, drive-time matrix;
- search, locate and list;
- the port tools: options, catchment, gravity.

Where the models hesitated, the reason was missing information, not the number of tools.

### What failed before

| Question | Failure | Fix |
|---|---|---|
| Nearest railway station and cargo terminal to a point | No tool covered it. `gis_find_nearest_facilities` had no station or cargo-terminal group. The mid-size model fell back to `gis_locate_point`. | Added the `rail_stations` and `freight_terminals` groups (REST `/hubs/nearest` as well). The two Bangladesh Maitree stations are left out. |
| Villages of "Kutch" on a map | The district is `KACHCHH` in the LGD layer. The call failed with "An internal routing error occurred" and no hint. | Added `data/aliases/district_aliases.csv`: 50 common and former names (Kutch, Baroda, Trivandrum, Calicut, Vizag, Bombay, ...), each checked against the LGD layer. Census 2011 names (Gurgaon, Allahabad) were already known to search; now every tool that takes a district name accepts both through `logistics_insights.canonical_district`. An unknown district is now `location_not_found` with a hint. |
| Scorecard for "Gurgaon" | Not found, although `gis_search_places` knows the name. | Same alias step. |
| Freight cost to "Mundra" | `location_not_found` with the hint "use gis_search_places", which cannot help: the tool models only the 12 major ports. | The description now says so. Aliases and UN/LOCODEs are accepted ("Kandla", "INIXY"). Any other port gets a hint that lists the 12. |
| "If Paradip's capacity doubled" | The tool takes absolute capacities and never showed the baseline. Keys had to be exact labels ("Paradip Port"). | The description lists the 12 baseline capacities (a test keeps them equal to the model's table). Keys take names, aliases and UN/LOCODEs. The answer itself is unchanged, so MCP and REST still return the same rows. |
| Paradip throughput in 2023-24 | `entity_code` needed the UN/LOCODE `INPRT`. The small model searched for it first. | `entity_code` also takes a major port's name or alias. |

## Answer sizes

Some clients cap a tool result. Claude Code, for example, warns at about 25,000 tokens.

| Call | Before | After |
|---|---|---|
| Route plan, Leh → Kanniyakumari, full geometry | **377 KB (~117,000 tokens)** | 17 KB (~5,200) |
| Compare 50 districts | 101 KB (~31,000) | 67 KB (~20,900) |
| Sub-district Census, 100 rows | 91 KB (~28,000) | 67 KB (~20,700) |
| Sub-district profile, 100 rows | 65 KB (~20,000) | 51 KB (~15,700) |
| Dataset info, 50 entries | 44 KB (~13,800) | 40 KB (~12,400) |
| The 19 canonical calls that ran in both runs | ~19,600 tokens in all, median ~660 | ~14,600 tokens in all, median ~490 |

Token figures are estimates at 3.3 bytes per token. The two changes behind the table:

- **Compact JSON.** Tool answers are no longer indented, which makes them about 40% smaller in bytes across
  all calls. Resources stay indented.
- **Route geometry cap.** Over MCP, a route line is simplified to at most 1,000 points, with a
  `route_geometry_note` saying so. The REST endpoint `POST /api/v1/route/highway/plan` still returns the
  full line.

Every widest call now stays under about 21,000 tokens.

## Re-run for 3.0.0 (2026-12-24, 22 tools)

3.0.0 merged `gis_highway_route_and_tolls` into `gis_plan_highway_route`, which now returns the toll estimate too.
Same 28 questions, a mid-size and a small model, each in a fresh context that was told to read only the question sheet:

| Run | Right tool | Calls that ran |
|---|---|---|
| 3.0.0, mid-size model | **28/28** | **28/28** |
| 3.0.0, small model | **28/28** | **28/28** |

- The questions that used to fit the removed tool (rough distance and toll count, drive time between two cities) went to
  `gis_plan_highway_route` in both runs. The scoring also accepts `gis_route_toll_plazas` for them, and
  `gis_distance_matrix` for the drive time.
- Answer sizes: every canonical call runs; the widest call is still the 50-district comparison (67 KB, about 20,900 tokens).
- Only the tuning questions were used, not the held-out split. The tool descriptions were improved with these same
  questions in 2.5.0, so a perfect score shows that the merge confused neither model, not how unseen questions would do.

## Platform upgrades (2026-12-29)

The 22-tool catalogue now covers `place` locations, industrial estates and the choice of 22 commercial ports.
It also explains DFC eligibility, break-even distance and how freight calls choose a port when the caller omits it.
For each split a fresh Codex assistant saw only the harness prompt, with no answers or repository context.
The scorer ran the assistant's own arguments against the data.

| Split | Right tool | Calls that ran |
|---|---|---|
| Tuning | 28/28 | 28/28 |
| Held out (seed `202612`) | 23/23 | 23/23 |

Both splits scored the same before and after clarifying the default port in the freight description.
These scores measure first-call selection and execution. They do not grade the final answer to the user.
All 51 canonical calls and 14 wide calls also ran. The largest response was the 50-district comparison
(67.6 KiB, about 20,989 tokens).

## The 25 tools of 3.2.0 (2026-12-31)

3.2.0 adds three tools beside older ones of similar purpose: `gis_optimize_hub_locations`, `gis_plot_route_map` and
`gis_plot_catchment_map`. Their questions in the first two splits nearly repeat the names of the tools. So there is a
third split, `neighbours`: 14 questions in the words of a user, where the new tools compete with those closest to them.

A mid-size and a small model (Sonnet 5.6, Haiku 5.5) answered in fresh sessions. Each session had one question sheet and
nothing else: no project rules in its context, and its record shows that it opened only the sheet.

| Split | Right tool before (mid-size, small) | Calls that ran | Right tool after | Calls that ran |
|---|---|---|---|---|
| Tuning, 31 questions | 30, 31 | 31, 31 | 30, 31 | 31, 31 |
| Held out, 26 | 26, 26 | 26, 26 | 26, 26 | 26, 26 |
| Neighbours, 14 | 14, 13 | 12, 11 | **14, 14** | **14, 13** |

"After" is a new run with new sessions, on the corrected tools. Two misses remain, both harmless. For the villages of
"Kutch" the mid-size model looks the name up first, as the server's instructions advise. And the small model asks for the
district "Kanpur", which stands for two; the answer now names both.

| What was asked | What went wrong | Fix |
|---|---|---|
| Two more depots beside the one at "Dadri ICD" | Both models failed: the name in the data is "ICD Dadri", and the error gave no reason | Names match by whole words in any order (`scripts/clean/name_words.py`), and the tool says why it refuses |
| Which of my three sites is best? | The call ran, but logistics parks and depots took part unasked, and the answer was a depot that nobody had named | Own sites alone are now the only candidates |
| A map of the ports' areas if "Visakhapatnam" grew | Both models failed: the gravity tool knew the short name over MCP; the map, REST and the SDK did not | One function in the service for all of them |
| Draw the way and mark the toll booths | The small model took the list of plazas | The description says which tool draws |
| The port of "Kanpur" | The hint did not say what to choose from | It names the districts with that word |

**The score does not show everything.** The second fault passed as "right tool, call ran"; it was seen only by reading the
answers. And the two models were scored at the same time, which made two programs draw the same map at once: one read the
other's half-written file. Map files are now put in place in one step, and a what-if map has a name of its own instead of
replacing the map it is compared with.

The answers to the 14 new questions have at most 13 KB of text (about 4,000 tokens) and 180 KB of picture.

**Once more on 2 January 2027**, in fresh sessions, after the description of the freight tool had changed (the CO₂ factor of the
corridor is an assumption of this project) and on the data of Stage 4 run 30. Every answer was read against its question:

| Split | Model | Right tool | Calls that ran |
|---|---|---|---|
| Tuning, 31 questions | small | 31 | 31 |
| Held out, 26 | small | 26 | 26 |
| Neighbours, 14 | mid-size, small | 14, 14 | 14, 13 |

The one refusal is again the district "Kanpur"; the answer names both. Asked how far a truck gets "within a day", both
models drew the map, whose widest area for a logistics park is 12 hours; the answer lists the hours it shows.

## Not changed in 2.5.0

- **Tool count.** 23 tools did not cause selection errors. Merging overlapping tools (for example, the quick
  coordinate route into the route plan) would remove names that existing prompts use, for no measured
  gain. (3.0.0 did merge that pair, to have one route operation in every interface.)
- **Metric choice.** For "worst rail access", both models hesitated between the 10 km share, the 25 km share
  and the median distance, and both chose the 10 km share. Either answer is defensible, so the metric
  descriptions were left as they are.

## Re-running

The results above depend on the model. Re-run the eval after any change to a tool description or schema:

```bash
python scripts/audit/eval_mcp_tools.py payloads
python scripts/audit/eval_mcp_tools.py prompt > prompt.md    # give it to an assistant in a fresh context
python scripts/audit/eval_mcp_tools.py score answers.json
python scripts/audit/eval_mcp_tools.py prompt --split heldout > heldout.md      # and --split neighbours
python scripts/audit/eval_mcp_tools.py score heldout-answers.json --split heldout
```

Read the answers too: a call can run and still answer another question.
