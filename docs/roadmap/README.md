# Planning requirements: what is built and what is open

**Revised 2 January 2027, after pull request #52 · data 2026.12 · Stage 4 run 30**

The first useful decision is which two freight quotes to request. The longer-term one is where to put facilities
and how to serve customers when a route fails. A planner should be able to explain a choice, test what would
reverse it, and hand a colleague enough to reproduce the result.

The first version of these requirements planned five releases, 3.2 to 4.0, on top of 3.1.0. Then pull request #52
delivered part of the first two in another form. This revision keeps the requirements, changes what #52 changed, and
records what was built afterwards. **All five parts are in 3.2.0.** Their numbers remain as names only. The
[manual](../USER_MANUAL.md#46-planning-studies) says how to use them.

| Part | Decision | State |
|---|---|---|
| [3.2 · Freight comparison](3.2-freight.md) | Which ports and modes should quote? | Built. No rail service is documented well enough yet to drop its "verify service" label |
| [3.3 · Atlas](3.3-atlas.md) | Which districts or estates belong on a shortlist? | Built |
| [3.4 · Warehouse locations](3.4-warehouses.md) | Which one to three sites reach the most demand in time? | Built |
| [3.5 · Resilience](3.5-resilience.md) | What happens if a port or road closes, or a terminal or expressway opens? | Built |
| [4.0 · Supply-chain planning](4.0-network.md) | Should this month's network change? | Built. Tried only on made-up shipments |

The [state of all 46 requirements](status.md) names the test behind each one. The [shared requirements](shared.md) hold
for all parts. The [pilot](pilot.md) has ten reference cases and the field work that nobody has done yet.

## What pull request #52 changed

| #52 brought | Effect on the requirements |
|---|---|
| Gravity model for all 22 commercial ports | F02 stands: a hinterland share is not a price, so a freight study never uses it. The atlas shows it on a page of its own |
| CO2 per tonne in the freight model | Every option of a freight study shows it. It does not enter the ranking |
| Hub optimizer: good sites among hundreds of hubs, weighted by residents | It answers another question than W01–W07, which take the planner's own customers and compare every set. Both stay. Only the warehouse study may claim the best set |
| Explorer in the browser | Covered part of A01 and A06, but had no table, keyboard use, comparison, estate screening, sharing or recovery from errors. The atlas took its place, in the same folder |
| PNG maps | Reused for the maps of a study. They now carry a date, and a map of most of India shows all of it (S05) |
| Nothing on terminal evidence, closures or shipments | F04, R01–R07 and N01–N09 were open in full |

The review of #52 also showed two things that the requirements had taken for granted. The residents of new districts,
which weight sites and catchments, were partly wrong by a factor of two or more; they are now counted from 2011
sub-districts and villages. And the port volumes of the gravity model were not checked: eleven of the twelve major ports
differed from the official table and are corrected. The operator's [2024–25 report](../sources.md) confirms the figure for Dahej.

## What is left

None of it can be done by writing more code.

| In order | What | Who or what it needs |
|---|---|---|
| 1 | Merge and release | The maintainer |
| 2 | Check the [ten pilot cases](pilot.md) with shippers and planners | Freight quotes, terminal access and feedback from two planners |
| 3 | Find documents on cargo, access and destinations of terminals, first around Bhopal | Railway or operator documents. Each statement is one row in `data/rail/terminal_evidence.csv` |
| 4 | Rebuild one real month of shipments | A company that agrees, with anonymous data, on its own computer |
| 5 | Decide whether the published freight model should charge the whole truck leg to the rail terminal | The results of 2 and 3. It would change 82 districts |

Until 2 to 4 are done, use the studies to screen options. Field validation is still open.

## From an operator's question to a test

| Question | What it needs | What the user takes away | Checked by |
|---|---|---|---|
| Which two quotes should I obtain for 500 tonnes a month from Indore? | Comparable modes, permitted ports, cargo limits, dated rates | Shortlist, exclusions, price parts and the assumption that changes the order | F01–F08, P01–P10 |
| Which industrial estates have poor rail or highway access? | Estates, facilities, a measure and a limit | A filtered list with the basis of each distance, unknowns and dates | A04–A06 |
| Where should three warehouses open? | Candidate sites, weighted demand, open sites, a time limit | Sites, what each adds, customers outside, next-best set | W01–W07 |
| What access would a new freight terminal give? | Its place, handling, comparable demand and truck legs | Change in access, and in cost where the onward service is known | R05, R07 |
| How exposed is the network to one port? | Today's allocation and the permitted alternatives | Tonnes affected, diverted and unserved, and the cost | R02–R03, N06 |
| Which districts gain from an expressway? | Alignment, interchanges, speed, a common destination | Time changes, districts affected and missing routes, on a map | R06–R07 |
| Should we change the supply network? | Real flows, limits, comparable prices, fixed costs | A baseline that adds up, an alternative, exceptions and a brief | N01–N09 |

## Why freight came first

Of the 776 districts with a road to a port, 363 have a second port within 5% of the lowest modelled cost, and in 48
the cheapest port is not the fastest. With the port held fixed, the truck leg to the rail terminal alone decides the
mode in 82 districts, 24 of them in Madhya Pradesh. Run 30 gives the same numbers as run 22, on which the
[pilot](pilot.md) was worked out.

## Decisions to take with evidence

- **Truck leg to the terminal.** The published default stays. A change needs better terminal evidence, matched examples
  and a reviewed Stage 4 comparison. A reversal in a sensitivity test does not show which distance is right.
- **AI assistants.** Planning studies are not MCP tools: they hold private rates and shipments. Offer them there only
  if a use without private data shows up, and after a selection test.
- **Size.** The limits hold with much room to spare ([timings](status.md#timings)). Raise them when someone needs it.
- **Investment claims.** Report changes of access and scenario cost. A return on investment needs demand, capital cost,
  financing and operating assumptions with their own sources.
- **Outside this work:** a hosted service with accounts, vehicle tracking, booking, a rail timetable, and tariffs.
