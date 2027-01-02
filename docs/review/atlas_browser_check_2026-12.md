# The atlas in a real browser (December 2026)

`node scripts/audit/atlas_browser_check.mjs http://127.0.0.1:8000`, run on 2 January 2027 against version 3.2.0, data 2026.12
and Stage 4 run 30. Edge 159 without a window, Windows 11, a laptop with 16 threads and 16 GB.

**All 20 checks passed, twice in a row, in about three minutes each.** Every page also had to stay free of script errors, and none asked another computer for
anything.

| Check | What it does | Result |
|---|---|---|
| speed | Opens the atlas 20 times with an empty cache, and changes the state or the figure 20 times | The list of 780 districts is there after 0.20 to 0.24 s (median) and 0.30 to 0.34 s (95% of the openings) in three runs; the limit is 3 s. A change is drawn after 0.06 to 0.07 s (median) and 0.23 to 0.26 s (95% of the changes); the limit is 0.3 s, and going back to all districts comes closest to it. The largest district, with 5,716 villages, takes 4.0 to 5.2 s. An earlier run had medians of 0.16 and 0.04 s and 2.5 s for the largest district |
| explore | Shows each of the 50 figures; filters one state; looks for "Bilaspur" and for the former station code AWB | List, map and legend agree on 780 districts for every figure, and on 55 for Madhya Pradesh. Both Bilaspurs are offered and none is chosen. AWB opens CPSN. Searching asks the server nothing |
| keys | Finds a district, compares two, inspects a port and saves two files with the keyboard alone | Each stop on the way shows that it has the focus |
| estates | Estates farther than 25 km from a cargo terminal on the list | 244 of 318, the same in list, legend and words. The file holds all 318, with sources and limits |
| lists | Sorts lists, narrows them by a word, saves them, and asks for a district without figures | The word counts for list, map, legend and file alike: 26 estates with "MIDC". The file says which settings it belongs to. A district without figures is not called average. A saving that depends on an unconfirmed freight corridor station says so in the list, the map, the comparison and both files |
| links | Copies a link, opens it in another browser, goes back and forward, opens links with another run and with unknown parts | Settings return. Nothing typed is in the link. Another run and unknown parts are named, and the rest opens |
| edges | What went wrong once: the skip link, one step back after another state, a station or port picked on a page that does not list it, links with words such as "constructor", a port that does not exist, weights of 0, 0.33 and 150 | The focus and the filters stay. Map and list go back together. Every page shows the details. What cannot be used is named, and so is the range of a weight |
| failures | A file that is missing, one that is cut off, one that is slow | The page says what is missing, the list works without the map, and "Try again" repairs it |
| narrow | Every page at 360 pixels | Nothing beyond the edge, no control under 24 pixels, map and list each have a view |
| contrast | Every page, light and dark, with everything unfolded | No text under the contrast that WCAG AA asks for; the legend is never covered |
| print | Eight pages as PDF | Map, method, limits, sources, run and the note on boundaries are on the page; buttons are not |
| villages | The villages of Bhopal with each of 12 kinds of facility and road, a limit in kilometres, one village, the largest district, Leh, a slow and a failing server, and a name that is typed while a file is still loading | List, map, legend and file agree on 527 villages; 143 are within 10 km of a station, as published. Areas without village data are named for what they are. The places found for a half-typed name stay on the screen |
| route | A route, one from an island, one to a cargo terminal, one to a terminal without a known point, a second question while the first is still open, a study that starts at an estate | Distance, time and limits. The island gets the nearest ports in a straight line. A terminal without a point is refused with the reason. A late answer does not replace a newer one |
| freight | A freight study, a refused amount, and what happens if the port closes | Nothing entered is in the address or in the storage of the browser |
| carry | The estates of Goa become possible sites, the 14 districts of Kerala the demand; then the same with the cargo terminals and districts of Assam | Each place is taken once. Terminals without a point are left out, with their number. The study counts the 33,406,061 residents of the Census. A list that is too long has no button |
| sites | Warehouse sites with customers from a CSV file, saved, opened again, and shared | A wrong amount is named by row. The map has every customer once. The summary to share holds no data to open again |
| network | The worked example with a closed lane, also in the dark and at 360 pixels; a file with prices in dollars, and one with "false" in quotation marks | Both files are refused with the reason. Baseline and case with their cost. The map shows three lanes, two after the closure, and the customer 40 t short |
| rows | Adds and removes rows and cases, mixes files and lists, changes what a value belongs to | New rows get names that are free. Nothing typed or loaded is lost or overwritten, and the focus stays on the page |
| tabs | Goes to another study, types a place, or opens a file while a study is calculated | The result, or the reason why there is none, appears on the page of its own study. What is being typed stays |
| stop | Closes a port that has another name by then; stops a study of all 780 districts, then runs it to the end | The old name is named. The study stops, and the form keeps its entries. The map shows all of India, with the counts of the table |

The first runs found real faults, which were corrected: a page printed before its map had loaded, a legend that lay over the
west coast, a pressed button that could not be read under the mouse, and a map of all districts without the top of Ladakh.
The last round found one more, which showed in one run of five: a file that arrived while somebody typed a place took away the
list of places under the field until the next letter. The end of a study did the same. Both are corrected, and the check now
makes the file arrive at that moment.

The warnings about unconfirmed freight corridor stations came after these runs. All 20 checks passed again with them, later on
2 January 2027, in one run.

**Not covered:** Firefox and Safari, a screen reader, a phone in the hand, and people. The [pilot](../roadmap/pilot.md) has two
planners use it without help.

What the page calculates is checked elsewhere: `tests/atlas_core.test.js` compares it with the services, and
`tests/test_explorer.py` compares its files with the data.
