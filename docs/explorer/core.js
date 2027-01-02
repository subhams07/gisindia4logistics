/* What the atlas calculates, without a page: search, comparison, estate screening, port choice, site search, links, CSV.
 * tests/atlas_core.test.js runs it in Node. Comparison and search follow server/services/logistics_insights.py. */
(function (root, make) {
  if (typeof module === "object" && module.exports) module.exports = make();
  else root.AtlasCore = make();
})(typeof self === "undefined" ? this : self, function () {
  "use strict";

  const missing = v => v === null || v === undefined || (typeof v === "number" && !Number.isFinite(v));

  // ---- text and numbers ----

  const escape = text => String(text ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  /** Names as the API compares them: lower case, letters and digits, single spaces. */
  const norm = text => String(text ?? "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
  const codeKey = text => { const key = String(text ?? "").toLowerCase().replace(/[^a-z0-9]/g, ""); return /^\d+$/.test(key) ? key.replace(/^0+(?=\d)/, "") : key; };

  const formats = {};                                        // making a format takes far longer than using it
  function number(value, digits = 1) {
    if (missing(value)) return "—";
    const most = Math.abs(value) >= 1000 ? 0 : digits, least = Number.isInteger(value) ? 0 : most;
    return (formats[least + "-" + most] ||= new Intl.NumberFormat("en-IN", { maximumFractionDigits: most, minimumFractionDigits: least })).format(value);
  }

  /** One decimal as Python rounds it: exact ties go to the even digit. Only x.25 is such a tie that rounds down. */
  const round1 = x => Number((x % 1 === 0.25 ? x - 0.05 : x).toFixed(1));

  // ---- search ----

  const TYPE_ORDER = { district: 0, subdistrict: 2 };       // points off, as in the API; every facility loses 1

  /** ``entries``: {type, name, state, code, alt, aliases, people, …}. The names are prepared once. */
  const searchIndex = entries => entries.map(e => ({
    ...e, _name: norm(e.name), _codes: [e.code, e.alt].filter(Boolean).map(codeKey), _aliases: (e.aliases || []).map(a => [norm(a), a]),
    _off: TYPE_ORDER[e.type] ?? 1,
  }));

  function nameScore(query, name) {
    if (name === query) return 100;
    if (name.startsWith(query)) return 90;
    if ((" " + name).includes(" " + query)) return 80;
    return name.includes(query) ? 70 : 0;
  }

  /** Whether two words differ by at most ``most`` typing slips (a letter wrong, missing, added or swapped). */
  function near(a, b, most) {
    if (Math.abs(a.length - b.length) > most) return false;
    let before = [], last = Array.from({ length: b.length + 1 }, (_, i) => i);
    for (let i = 1; i <= a.length; i++) {
      const row = [i];
      for (let j = 1; j <= b.length; j++) {
        row[j] = Math.min(last[j] + 1, row[j - 1] + 1, last[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
        if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) row[j] = Math.min(row[j], before[j - 2] + 1);
      }
      if (Math.min(...row) > most) return false;
      [before, last] = [last, row];
    }
    return last[b.length] <= most;
  }

  /** The best matches: {entry, exact, why}. ``exact`` means the name, an alias, a former name or a code is what was typed. */
  function search(index, text, limit = 12) {
    const query = norm(text), key = /\d/.test(query) || query.length >= 2 ? codeKey(text) : "";
    if (!query) return [];
    const words = query.split(" ").filter(w => w.length >= 2), found = [];
    for (const entry of index) {
      let score = nameScore(query, entry._name), why = "";
      if (score < 85 && words.length > 1 && words.every(w => (" " + entry._name + " ").includes(" " + w + " "))) score = 85;
      for (const [plain, alias] of entry._aliases) {
        const s = nameScore(query, plain) - 5;
        if (s > score && s > 0) { score = s; why = alias; }
      }
      if (key && score < 100 && entry._codes.includes(key)) { score = 100; why = codeKey(entry.code) === key ? "code " + entry.code : "former or other code " + entry.alt; }
      if (score > 0) found.push({ entry, score: score - entry._off, why, exact: score >= 94 });
    }
    if (!found.length && query.length >= 4) {
      const most = query.length >= 8 ? 2 : 1;
      for (const entry of index) if (near(query, entry._name, most)) found.push({ entry, score: 50 - entry._off, why: "similar spelling", exact: false });
    }
    found.sort((a, b) => b.score - a.score || (b.entry.people || 0) - (a.entry.people || 0) || (a.entry.name < b.entry.name ? -1 : 1));
    return found.slice(0, limit);
  }

  // ---- comparison ----

  /** Districts side by side with the rules of POST /insights/districts/compare: a missing value is left out and the other weights grow.
   *  ``metrics``: [{key, label, unit, direction, v, pct}], ``rows``: district numbers, ``weights``: {key: number}. */
  function compare(metrics, rows, weights) {
    const total = metrics.reduce((sum, m) => sum + Math.max(0, weights[m.key] || 0), 0);
    if (!(total > 0)) return null;
    const share = Object.fromEntries(metrics.map(m => [m.key, Math.max(0, weights[m.key] || 0) / total]));
    const items = rows.map(row => {
      const cells = metrics.map(m => ({ key: m.key, label: m.label, unit: m.unit, value: missing(m.v[row]) ? null : m.v[row], score: missing(m.pct[row]) ? null : m.pct[row] }));
      const used = cells.filter(c => c.score !== null && share[c.key] > 0);
      const weight = used.reduce((sum, c) => sum + share[c.key], 0);
      const scored = cells.filter(c => c.score !== null);
      return {
        row, cells, overall: used.length ? round1(used.reduce((sum, c) => sum + c.score * share[c.key], 0) / weight) : null,
        left_out: cells.filter(c => c.score === null && share[c.key] > 0).map(c => c.label),
        strengths: [...scored].sort((a, b) => b.score - a.score).filter(c => c.score >= 70).slice(0, 3),
        gaps: [...scored].sort((a, b) => a.score - b.score).filter(c => c.score <= 30).slice(0, 3),
      };
    });
    items.sort((a, b) => (a.overall === null) - (b.overall === null) || (b.overall || 0) - (a.overall || 0));
    items.forEach((item, i) => { item.rank = item.overall === null ? null : i + 1; });
    return { items, share };
  }

  // ---- estates ----

  /** "match", "other" or "unknown" for each value. "more" is strictly more than the limit, before any rounding. */
  const screen = (values, how, limit) => values.map(v => missing(v) ? "unknown" : (how === "more" ? v > limit : v <= limit) ? "match" : "other");

  // ---- map classes ----

  /** Limits between up to ``count`` classes with about as many districts each, at round numbers. A lowest or highest value that
   *  very many districts share, such as 0 or 100 %, is a class of its own. The whole country sets the limits, so a filter does not move them. */
  function classLimits(values, count = 5) {
    const known = values.filter(v => !missing(v)).sort((a, b) => a - b), low = known[0], high = known[known.length - 1];
    if (!known.length || low === high) return [];
    const neat = v => { if (v === 0) return 0; const step = 10 ** (Math.floor(Math.log10(Math.abs(v))) - 1); return Number((Math.round(v / step) * step).toPrecision(2)); };
    const [first, last] = [low, high].map(end => known.filter(v => v === end).length >= known.length / count);
    const rest = known.filter(v => !(first && v === low) && !(last && v === high)), parts = count - first - last;
    const limits = Array.from({ length: parts - 1 }, (_, i) => neat(rest[Math.floor((i + 1) * rest.length / parts)])).filter(v => v > (first ? rest[0] : low) && v < high);
    return [...new Set([...(first && rest.length ? [rest[0]] : []), ...limits, ...(last ? [high] : [])])];
  }

  /** Class of a value: 0 is below the first limit. A value on a limit belongs to the class above it. */
  const classOf = (value, limits) => missing(value) ? -1 : limits.reduce((n, limit) => n + (value >= limit), 0);

  /** Class of a distance: 0 is up to the first limit. A value on a limit belongs to the class below it, as in "within 10 km". */
  const bandOf = (value, limits) => missing(value) ? -1 : limits.filter(limit => value > limit).length;
  const bandNames = (limits, unit) => ["up to " + limits[0], ...limits.slice(1).map((limit, n) => limits[n] + " to " + limit), "over " + limits[limits.length - 1]].map(text => text + " " + unit);

  /** What each class covers, in words. */
  function classNames(values, limits, show) {
    const only = Array.from({ length: limits.length + 1 }, (_, c) => { const mine = new Set(values.filter(v => classOf(v, limits) === c)); return mine.size === 1 ? [...mine][0] : null; });
    return only.map((single, c) => {
      if (single !== null) return show(single);
      if (c === 0) return "under " + show(limits[0]);
      const from = c === 1 && only[0] !== null ? "over " + show(only[0]) : show(limits[c - 1]);
      return c === limits.length ? from + " and more" : from + " to " + show(limits[c]);
    });
  }

  /** True for a road over three times the straight line and over 100 km longer: real terrain, or a road the network lacks. */
  const longDetour = (road, straight, rule) => !missing(road) && !missing(straight) && straight > 0 && road > rule.ratio * straight && road - straight > rule.extra_km;

  // ---- ports: a gravity model, as in scripts/analyze/port_hinterland_model.py ----

  /** For each row of hours: {best, second, share, share2, hours, open, shares} with ports by number and shares in %, or null. */
  function portChoice(hours, ports, { alpha, beta, cargo, majorOnly = false }) {
    const pull = ports.map((p, j) => majorOnly && !p.major ? 0 : Math.pow(cargo[j], alpha));
    return hours.map(row => {
      const use = row.map((h, j) => pull[j] > 0 && !missing(h) && h > 0 ? pull[j] / Math.pow(h / 5, beta) : 0);
      const total = use.reduce((a, b) => a + b, 0);
      if (!(total > 0) || !Number.isFinite(total)) return null;
      let best = -1, second = -1;
      use.forEach((u, j) => { if (u > 0 && (best < 0 || u > use[best])) { second = best; best = j; } else if (u > 0 && (second < 0 || u > use[second])) second = j; });
      const shares = use.map(u => 100 * u / total), share2 = second < 0 ? 0 : shares[second];
      return { best, second, share: shares[best], share2, hours: row[best], open: Math.max(0, Math.min(1, 1 - (shares[best] - share2) / 100)), shares };
    });
  }

  // ---- hub sites, as in server/services/hub_optimizer.py: add the best site one by one, then make the best swap while one helps ----

  /** ``hours[row][site]``; ``rows`` and ``weights`` belong together. Goal "time": the least weight without a road, then the shortest mean time.
   *  Goal "cover": the most weight within ``limit`` hours, then the same two, so that sets which reach as much are told apart. */
  function findSites(hours, rows, weights, count, goal, limit) {
    const sites = hours[0].map((_, s) => s), total = weights.reduce((a, b) => a + b, 0);
    const look = set => {
      let near = 0, lost = 0, sum = 0;
      rows.forEach((r, i) => {
        let best = Infinity;
        for (const s of set) if (hours[r][s] !== null && hours[r][s] < best) best = hours[r][s];
        if (best === Infinity) { lost += weights[i]; return; }
        sum += weights[i] * best;
        if (best <= limit) near += weights[i];
      });
      const mean = lost < total ? sum / (total - lost) : Infinity;
      return { set, mean, within: 100 * near / total, lost, score: goal === "time" ? [lost, mean] : [-near, lost, mean] };
    };
    const better = (a, b) => { const k = a.score.findIndex((v, n) => Math.abs(v - b.score[n]) > 1e-9); return k >= 0 && a.score[k] < b.score[k]; };
    const best = tries => tries.reduce((a, b) => better(b, a) ? b : a);
    const free = set => sites.filter(s => !set.includes(s));
    let now = look([]);
    while (now.set.length < Math.min(count, sites.length)) now = best(free(now.set).map(s => look([...now.set, s])));
    for (let round = 0; round < 25 && free(now.set).length; round++) {
      const next = best([now, ...now.set.flatMap((_, slot) => free(now.set).map(s => look(now.set.map((c, i) => i === slot ? s : c))))]);
      if (next === now) break;
      now = next;
    }
    return { sites: now.set, mean: now.mean, within: now.within };
  }

  // ---- points that would cover each other ----

  /** Points in squares of ``size``: [{x, y, items}]. A point with nothing beside it stays where it is. */
  function cluster(points, size) {
    const cells = new Map();
    for (const p of points) {
      const key = Math.floor(p.x / size) + "," + Math.floor(p.y / size);
      if (cells.has(key)) cells.get(key).push(p); else cells.set(key, [p]);
    }
    return [...cells.values()].map(items => ({ x: items.reduce((s, p) => s + p.x, 0) / items.length, y: items.reduce((s, p) => s + p.y, 0) / items.length, items }));
  }

  // ---- links ----

  /** The part of an address after #: only the listed keys, only where they differ from the start. Nothing else can get into a link. */
  function writeLink(state, start, keys) {
    const parts = new URLSearchParams();
    for (const [name, key] of Object.entries(keys)) {
      const value = key.write ? key.write(state[name]) : state[name];
      const usual = key.write ? key.write(start[name]) : start[name];
      if (value !== undefined && value !== null && String(value) !== String(usual ?? "")) parts.set(key.as, value);
    }
    return parts.toString();
  }

  /** {values, refused}: what a link sets, and the parts that this data does not have. */
  function readLink(text, keys) {
    const parts = new URLSearchParams(String(text || "").replace(/^#/, "")), values = {}, refused = [];
    for (const [name, key] of Object.entries(keys)) {
      if (!parts.has(key.as)) continue;
      const value = key.read(parts.get(key.as));
      if (value === undefined) refused.push(key.says || name); else values[name] = value;
    }
    return { values, refused };
  }

  // ---- files ----

  /** What the server notes on a route, in plain words. A note it does not know is shown as it is. */
  function plainNote(text) {
    const km = v => number(Number(v), 1) + " km", said = [
      [/^Route traverses (\d+) synthetic topological junction bridge\(s\) \(([\d.]+)\s*km total\)$/, m => `At ${m[1] === "1" ? "one place" : m[1] + " places"} the map does not join roads that meet. The route crosses there all the same, ${number(Number(m[2]), 2)} km in all.`],
      [/^Zero movement/, () => "Both ends are the same place."],
      [/^Distinct endpoints selected the same snap node/, () => "Both ends reach the highway at the same point, so this is the way to it and not a highway route."],
      [/^Feeder sum exceeds 3x/, () => "The way to and from the highway is over three times the direct distance, so this estimate says little."],
      [/^(Origin|Destination) is ([\d.]+)\s*km feeder distance/, m => `The ${m[1] === "Origin" ? "start" : "end"} is ${km(m[2])} from the highway in a straight line. Expect a longer way.`],
      [/^Selected snap node is isolated/, () => "The nearest piece of highway is not joined to the network."],
    ].map(([form, words]) => [String(text).match(form), words]).find(([m]) => m);
    return said ? said[1](said[0]) : String(text);
  }

  /** CSV text that opens in a spreadsheet: full precision, blanks for missing values, and no cell that would run as a formula. */
  function csv(columns, rows) {
    const cell = v => {
      if (missing(v)) return "";
      let text = String(v);
      if (typeof v !== "number" && /^[=+\-@\t\r\n＝＋－＠]/.test(text)) text = "'" + text;
      return /[",\r\n]/.test(text) ? '"' + text.replace(/"/g, '""') + '"' : text;
    };
    return "\ufeff" + [columns, ...rows].map(row => row.map(cell).join(",")).join("\r\n") + "\r\n";
  }

  return { missing, escape, norm, codeKey, number, round1, searchIndex, search, compare, screen, classLimits, classOf, classNames, bandOf, bandNames, longDetour, plainNote, portChoice, findSites, cluster, writeLink, readLink, csv };
});
