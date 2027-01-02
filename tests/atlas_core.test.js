// The calculations of the atlas (docs/explorer/core.js). tests/test_explorer.py runs this file and hands over what the services say about the
// same questions (ATLAS_EXPECTED). By hand: node --test tests/atlas_core.test.js
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const folder = path.join(__dirname, "..", "docs", "explorer");
const C = require(path.join(folder, "core.js"));
const read = name => JSON.parse(fs.readFileSync(path.join(folder, "data", name), "utf8"));
const expected = process.env.ATLAS_EXPECTED ? JSON.parse(fs.readFileSync(process.env.ATLAS_EXPECTED, "utf8")) : null;

const figures = read("metrics.json"), meta = read("meta.json"), ports = read("port_matrix_compact.json"), parks = read("mmlp_matrix_compact.json");
const metric = Object.fromEntries(figures.metrics.map(m => [m.key, m])), row = (state, name) => figures.districts.findIndex(d => d[0] === state && d[1].toLowerCase() === name.toLowerCase());

// ---- estates ----

test("a limit is strict before rounding, and a missing distance is unknown", () => {
  const count = (values, how) => values.reduce((n, v) => ({ ...n, [v]: (n[v] || 0) + 1 }), {});
  assert.deepEqual(count(C.screen([24.9, 25.0, 25.1, null], "more", 25)), { match: 1, other: 2, unknown: 1 });
  assert.deepEqual(count(C.screen([24.9, 25.0, 25.1, null], "most", 25)), { match: 2, other: 1, unknown: 1 });
  assert.deepEqual(C.screen([25.0000001, 0, undefined, NaN], "more", 25), ["match", "other", "unknown", "unknown"]);
});

// ---- comparison ----

test("a missing figure is left out and the other weights grow; equal scores keep their order", () => {
  const metrics = [{ key: "a", label: "A", v: [1, 2, null], pct: [80, 40, null] }, { key: "b", label: "B", v: [5, 5, 5], pct: [20, 60, 90] }];
  const { items, share } = C.compare(metrics, [0, 1, 2], { a: 3, b: 1 });
  assert.deepEqual(share, { a: 0.75, b: 0.25 });
  assert.deepEqual(items.map(i => [i.row, i.overall, i.rank, i.left_out]), [[2, 90, 1, ["A"]], [0, 65, 2, []], [1, 45, 3, []]]);
  assert.equal(C.compare(metrics, [0], { a: 0, b: 0 }), null);
  assert.deepEqual(C.compare(metrics, [2, 0], { a: 1, b: 0 }).items.map(i => [i.row, i.overall, i.rank]), [[0, 80, 1], [2, null, null]]);
});

test("the comparison says the same as the service", { skip: !expected }, () => {
  for (const { districts, weights, items } of expected.comparisons) {
    const rows = districts.map(([state, name]) => row(state, name)), mine = C.compare(Object.keys(weights).map(k => metric[k]), rows, weights);
    assert.ok(rows.every(r => r >= 0));
    assert.deepEqual(mine.items.map(i => [figures.districts[i.row][1], i.overall]), items.map(i => [i.district, i.score]));
    mine.items.forEach((item, n) => item.cells.forEach((c, k) => {
      const [key, value, score] = items[n].metrics[k];
      assert.deepEqual([c.key, c.score, c.value === null], [key, score, value === null]);
      assert.ok(value === null || Math.abs(c.value - value) <= 0.006, `${key}: ${c.value} against ${value}`);        // the service rounds to two decimals
    }));
  }
});

test("one decimal is rounded as in Python", () => {
  assert.deepEqual([0.25, 0.75, 2.25, 73.45, 56.15, 43.1].map(C.round1), [0.2, 0.8, 2.2, 73.5, 56.1, 43.1]);
});

// ---- search ----

const people = Object.fromEntries(figures.districts.map((d, i) => [i, d[4]]));
const districts = figures.districts.map(([state, name, code], i) => ({ type: "district", name, state, code, people: people[i], aliases: [...meta.aliases.filter(a => a.s === state && a.d === name).map(a => a.a), ...meta.former_names.filter(([n]) => n === i).map(([, former]) => former)] }));
const stations = read("places.json").stations.map(([name, code, former]) => ({ type: "station", name, code, alt: former }));
const index = C.searchIndex([...districts, ...stations]), found = text => C.search(index, text), first = text => found(text)[0].entry;

test("both Bilaspurs are offered, and neither is taken for the only one", () => {
  const both = found("bilaspur").filter(f => f.exact && f.entry.type === "district");
  assert.deepEqual(both.map(f => f.entry.state).sort(), ["Chhattisgarh", "Himachal Pradesh"]);
});

test("a station is found by its current code, its former code and its name", () => {
  const old = found("AWB")[0];
  assert.equal(old.entry.code, "CPSN");
  assert.match(old.why, /former or other code AWB/);
  assert.equal(first("cpsn").code, "CPSN");
});

test("districts are found by other names, former names and code, also without an LGD code", () => {
  assert.equal(first("Bangalore").name.toLowerCase().replace(/ .*/, ""), "bengaluru");
  assert.equal(first("Kutch").name.toLowerCase(), "kachchh");
  const [state, name, code] = figures.districts.find(d => d[2]);
  assert.ok(found(String(code)).some(f => f.exact && f.entry.state === state && f.entry.name === name));
  const without = figures.districts.filter(d => d[2] === null);
  assert.equal(without.length, 4);
  for (const [s, n] of without) assert.ok(found(n).some(f => f.exact && f.entry.state === s && f.entry.name === n), n);
});

test("a slip of the pen is a suggestion, never an exact match", () => {
  const slip = found("Jabalpr");
  assert.equal(slip[0].entry.name.toLowerCase(), "jabalpur");
  assert.ok(slip.every(f => !f.exact));
  assert.deepEqual(found("   "), []);
  assert.deepEqual(found("zzqxw"), []);
});

// ---- classes of the map ----

test("classes come from the whole country, and a value on a limit belongs to the class above", () => {
  const values = Array.from({ length: 100 }, (_, i) => i + 1), limits = C.classLimits(values, 5);
  assert.deepEqual(limits, [21, 41, 61, 81]);
  assert.deepEqual([20.9, 21, 81, null].map(v => C.classOf(v, limits)), [0, 1, 4, -1]);
  assert.deepEqual(C.classNames(values, limits, String), ["under 21", "21 to 41", "41 to 61", "61 to 81", "81 and more"]);
  const shares = [...Array(40).fill(0), ...values];
  assert.deepEqual(C.classNames(shares, C.classLimits(shares, 5), String), ["0", "over 0 to 26", "26 to 51", "51 to 76", "76 and more"]);     // many share the 0, so it is a class of its own
  assert.deepEqual(C.classLimits([3, 3, 3]), []);
  for (const m of figures.metrics) {
    const own = C.classLimits(m.v), counts = own.concat(0).map((_, c) => m.v.filter(v => C.classOf(v, own) === c).length);
    assert.ok(own.length >= 1 && counts.every(Boolean), `${m.key}: ${counts}`);
    assert.equal(counts.reduce((a, b) => a + b, 0) + m.v.filter(C.missing).length, 780);
  }
});

// ---- ports ----

test("a village at exactly 10 km is within 10 km", () => {
  const limits = [5, 10, 25, 50];
  assert.deepEqual([0, 5, 5.01, 10, 10.01, 25, 50, 50.01, null].map(v => C.bandOf(v, limits)), [0, 0, 1, 1, 2, 2, 3, 4, -1]);
  assert.deepEqual(C.bandNames(limits, "km"), ["up to 5 km", "5 to 10 km", "10 to 25 km", "25 to 50 km", "over 50 km"]);
});

test("the port model with its usual settings gives the published result", () => {
  const usual = C.portChoice(ports.t, ports.ports, { alpha: ports.alpha, beta: ports.beta, cargo: ports.ports.map(p => p.cap_mt) });
  read("districts.geojson").features.forEach(({ properties: p }, i) => {
    const mine = usual[i];
    if (!mine) { assert.ok(C.missing(p.prim_prob), p.district); return; }
    assert.equal(ports.ports[mine.best].name, p.prim_port, p.district);
    assert.ok(Math.abs(mine.share - p.prim_prob) < 0.1, `${p.district}: ${mine.share} against ${p.prim_prob}`);
  });
});

test("only major ports, and a port without cargo", () => {
  const two = [{ major: true }, { major: false }], usual = { alpha: 1, beta: 1 };
  const [both] = C.portChoice([[10, 5]], two, { ...usual, cargo: [100, 100] }), [major] = C.portChoice([[10, 5]], two, { ...usual, cargo: [100, 100], majorOnly: true });
  assert.deepEqual([both.best, both.second, Math.round(both.share)], [1, 0, 67]);
  assert.deepEqual([major.best, major.second, major.share], [0, -1, 100]);
  assert.deepEqual(C.portChoice([[null, null], [10, 5]], two, { ...usual, cargo: [0, 0] }), [null, null]);
});

test("a detour is long only when both rules hold", () => {
  const rule = { ratio: 3, extra_km: 100 };
  assert.deepEqual([[301, 100], [300, 100], [140, 45], [null, 10], [10, 0]].map(([road, straight]) => C.longDetour(road, straight, rule)), [true, false, false, false, false]);
});

test("the notes of the server on a route are put in plain words", () => {
  const notes = {
    "Route traverses 3 synthetic topological junction bridge(s) (0.14km total)": "At 3 places the map does not join roads that meet. The route crosses there all the same, 0.14 km in all.",
    "Zero movement: geometry is null; snap distances describe network proximity, not travel.": "Both ends are the same place.",
    "Distinct endpoints selected the same snap node: no network traversal; feeder-only via snap node, not an established highway route.": "Both ends reach the highway at the same point, so this is the way to it and not a highway route.",
    "Feeder sum exceeds 3x direct geodesic endpoint distance; straight-line feeders may dominate this estimate.": "The way to and from the highway is over three times the direct distance, so this estimate says little.",
    "Origin is 31.4km feeder distance from the selected compatible National Highway node": "The start is 31.4 km from the highway in a straight line. Expect a longer way.",
    "Selected snap node is isolated; no physical network connectivity is established.": "The nearest piece of highway is not joined to the network.",
    "Something new": "Something new",
  };
  for (const [said, plain] of Object.entries(notes)) assert.equal(C.plainNote(said), plain);
  // If the server words a note differently, its translation has to follow.
  const service = fs.readFileSync(path.join(__dirname, "..", "server", "services", "routing_service.py"), "utf8");
  for (const part of ["Route traverses {bridge_count} synthetic topological junction bridge(s) ({bridge_km:.2f}km total)", "Zero movement", "Distinct endpoints selected the same snap node", "Feeder sum exceeds 3x",
    "is {km:.1f}km feeder distance", "Selected snap node is isolated"]) assert.ok(service.includes(part), part);
});

// ---- hub sites ----

/** Every choice of ``count`` from ``n`` things. */
function* choices(n, count, from = 0) {
  if (!count) { yield []; return; }
  for (let i = from; i <= n - count; i++) for (const rest of choices(n, count - 1, i + 1)) yield [i, ...rest];
}

test("for the logistics parks no other set is better than the one that is shown", () => {
  const served = parks.t.map((r, i) => i).filter(i => parks.t[i].some(h => h !== null)), weights = served.map(i => parks.pop26[i]), total = weights.reduce((a, b) => a + b, 0);
  for (const [goal, limit] of [["time", 8], ["cover", 8]]) for (const count of [1, 2, 3, 4]) {
    let low = Infinity;
    for (const set of choices(20, count)) {
      let sum = 0;
      for (let k = 0; k < served.length; k++) {
        let best = Infinity;
        for (const s of set) { const h = parks.t[served[k]][s]; if (h !== null && h < best) best = h; }
        sum += goal === "time" ? weights[k] * Math.min(best, 999) : best <= limit ? -weights[k] : 0;
      }
      if (sum < low) low = sum;
    }
    const found = C.findSites(parks.t, served, weights, count, goal, limit), mine = goal === "time" ? found.mean * total : -found.within / 100 * total;
    assert.ok(mine <= low + 1e-6 * Math.abs(low), `${goal} ${count}: ${mine / low - 1}`);
  }
});

test("in other cases the search finds a good set, and nearly always the best", () => {
  let seed = 7;
  const random = () => (seed = seed * 48271 % 2147483647) / 2147483647;
  let best = 0;
  for (let k = 0; k < 40; k++) {
    const hours = Array.from({ length: 12 }, () => Array.from({ length: 6 }, () => random() < 0.1 ? null : random() * 20)), weights = hours.map(() => 1 + random() * 9), rows = hours.map((_, i) => i);
    const cost = set => rows.reduce((sum, r) => sum + weights[r] * Math.min(999, ...set.map(s => hours[r][s] ?? 999)), 0), pairs = [...choices(6, 2)].map(cost);
    const mine = C.findSites(hours, rows, weights, 2, "time", 8);
    if (cost(mine.sites) <= Math.min(...pairs) + 1e-6) best++;
  }
  assert.ok(best >= 36, `${best} of 40`);
});

test("of two sets that reach as many residents the nearer one is taken, and a district without a road counts before time", () => {
  assert.deepEqual(C.findSites([[31.5, 10]], [0], [1], 1, "cover", 8).sites, [1]);         // Ladakh: no park within 8 hours, and once the farthest was shown
  assert.deepEqual(C.findSites([[9, 7, 2]], [0], [1], 1, "cover", 8).sites, [2]);
  assert.deepEqual(C.findSites([[1, 30], [null, 30]], [0, 1], [5, 1], 1, "time", 8), { sites: [1], mean: 30, within: 0 });
  assert.deepEqual(C.findSites([[null, 4], [4, null], [2, 9]], [0, 1, 2], [1, 1, 2], 2, "time", 8), { sites: [0, 1], mean: 3, within: 100 });
});

test("the site search gives the same sites as the service", { skip: !expected }, () => {
  for (const { count, goal, limit, state, parks: named } of expected.sites) {
    const served = parks.t.map((r, i) => i).filter(i => (!state || figures.districts[i][0] === state) && parks.t[i].some(h => h !== null) && parks.pop26[i] > 0), weights = served.map(i => parks.pop26[i]);
    const mine = C.findSites(parks.t, served, weights, count, goal, limit);
    assert.deepEqual(mine.sites.map(s => `${parks.mmlps[s].state}: ${parks.mmlps[s].name}`).sort(), named, `${state || "India"} ${count} ${goal}`);
  }
});

// ---- links and files ----

test("a link holds only the listed keys, and only what differs from the start", () => {
  const keys = { state: { as: "state", read: t => t === "Goa" ? t : undefined, says: "the state" }, pins: { as: "compare", read: t => t.split("|"), write: v => v.join("|") } };
  const start = { state: "", pins: [], typed: "" };
  assert.equal(C.writeLink({ state: "Goa", pins: ["d:Goa~NORTH GOA"], typed: "a private name", rate: 4.2 }, start, keys), "state=Goa&compare=d%3AGoa%7ENORTH+GOA");
  assert.equal(C.writeLink(start, start, keys), "");
  assert.deepEqual(C.readLink("#state=Goa&compare=x|y&rate=9", keys), { values: { state: "Goa", pins: ["x", "y"] }, refused: [] });
  assert.deepEqual(C.readLink("#state=Atlantis", keys), { values: {}, refused: ["the state"] });
});

test("a CSV file keeps gaps empty and cannot run as a formula", () => {
  const text = C.csv(["name", "km"], [["=HYPERLINK(1)", 1.23456789], ['say "hi", you', null], ["-5", -5], ["Śrīnagar", 0]]);
  assert.equal(text, "\ufeffname,km\r\n'=HYPERLINK(1),1.23456789\r\n\"say \"\"hi\"\", you\",\r\n'-5,-5\r\nŚrīnagar,0\r\n");
});

test("text from the data cannot become part of the page", () => {
  assert.equal(C.escape(`<img src=x onerror="a('b')">&`), "&lt;img src=x onerror=&quot;a(&#39;b&#39;)&quot;&gt;&amp;");
  assert.equal(C.escape(null), "");
});

test("points in one square are drawn as one, and a single point stays where it is", () => {
  const groups = C.cluster([{ x: 1, y: 1 }, { x: 3, y: 3 }, { x: 50, y: 50 }], 10);
  assert.deepEqual(groups.map(g => [g.x, g.y, g.items.length]), [[2, 2, 2], [50, 50, 1]]);
});
