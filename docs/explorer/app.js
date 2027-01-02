/* The atlas page: what is chosen, the list, the map and the details. core.js calculates, map.js draws, plan.js runs studies.
 * Every file under data/ loads on its own, so a file that fails leaves the rest usable. */
(function () {
  "use strict";

  const { missing, escape: esc, norm, number, searchIndex, search, compare, screen, classLimits, classOf, classNames, bandOf, bandNames, longDetour, plainNote, portChoice, findSites, writeLink, readLink, csv } = window.AtlasCore;
  const { project, pathOf } = window.AtlasMap;
  const $ = id => document.getElementById(id);
  const API = document.querySelector('meta[name="gis4l-api"]')?.content || "";       // set by the local server, absent on a plain file server
  const NARROW = window.matchMedia("(max-width: 859px)");
  const SHOWN = 500;                                                                  // rows of a long list on screen; the CSV has them all

  // ---- words ----

  const MODES = { districts: "Districts", compare: "Compare", estates: "Industrial estates", villages: "Villages", reach: "Reach and routes", ports: "Port choice", sites: "Hub sites", plan: "Plan a study", sources: "Sources" };

  const KINDS = {
    ports: { label: "Ports", one: "Port", letter: "P", api: "port" },
    mmlps: { label: "Multimodal logistics parks", one: "Multimodal logistics park", letter: "M", api: "mmlp" },
    freight_terminals: { label: "Gati Shakti cargo terminals", one: "Gati Shakti cargo terminal", letter: "T", api: "freight_terminal" },
    icds: { label: "Inland container depots", one: "Inland container depot", letter: "D", api: "icd" },
    air_cargo: { label: "Air cargo airports", one: "Air cargo airport", letter: "A", api: "air_cargo" },
    icps: { label: "Land border posts", one: "Land border post", letter: "B", api: "icp" },
    iw_terminals: { label: "Inland waterway terminals", one: "Inland waterway terminal", letter: "W", api: "iw_terminal" },
    fci_depots: { label: "Food Corporation depots", one: "Food Corporation depot", letter: "F", api: "fci_depot" },
    industrial_nodes: { label: "Industrial corridor nodes", one: "Industrial corridor node", letter: "N" },
    pm_mitra_parks: { label: "PM MITRA textile parks", one: "PM MITRA textile park", letter: "X" },
    cold_chain: { label: "Cold stores (a sample)", one: "Cold store", letter: "C" },
    enam_mandis: { label: "Wholesale markets (a sample)", one: "Wholesale market", letter: "K" },
    industrial_estates: { label: "Industrial estates", one: "Industrial estate", letter: "E" },
    stations: { label: "Railway stations", one: "Railway station", letter: "", api: "rail_station" },
  };
  const NEAREST = { port: "Port", freight_terminal: "Gati Shakti cargo terminal", rail_station: "Railway station", icd: "Inland container depot", mmlp: "Multimodal logistics park", air_cargo: "Air cargo airport", icp: "Land border post", expressway: "Expressway", toll_plaza: "Toll plaza" };
  const PRECISION = {
    site: "The point lies on the site.", station: "The point is that of the railway station it is named after.", city: "The point is that of the city, not of the site.",
    town: "The point is that of the town, not of the site.", village: "The point is that of the village, not of the site.",
    unverified: "Nobody has checked this point against a source.", pending: "No point is known yet, so it is only in the list.",
  };
  const SURE = new Set(["site", "station"]);
  const FAMILIES = [["drive", "By road"], ["village", "Villages near a facility"], ["cost", "Freight cost and CO₂ (model)"], ["gravity", "Port choice (model)"], ["population", "Residents"]];
  const METHOD = { census2011: "Census 2011", village_census: "Census 2011, added up from the villages", subdistrict_census: "Census 2011, added up from the sub-districts", land_share: "partly an estimate: town and village residents shared out by land" };
  const WHY_DISTRICT = "A figure of a district is measured from one representative point, or is a share of its villages. A site in the district can be much nearer to a highway or a port, or much farther away. Check a site with its own coordinates before a decision.";
  const MEASURES = {
    rail_station: { label: "Nearest railway station", unit: "km", warn: "A station nearby does not show that it handles freight." },
    freight_terminal: { label: "Nearest cargo terminal on the list", unit: "km" },
    open_terminal: { label: "Nearest cargo terminal documented as open", unit: "km" },
    highway: { label: "Nearest National Highway", unit: "km", warn: "Real National Highways only. Roads added to the network for routing do not count." },
  };
  /** What the distance of a village is known for: the facilities to draw, and the limits of the classes in km. These are the same in every
   *  district, so that two maps can be compared. */
  const TO = Object.fromEntries([
    ["rail_station", "stations", [5, 10, 25, 50], MEASURES.rail_station.warn], ["nh", "National Highway", [5, 10, 25, 50], MEASURES.highway.warn],
    ["freight_terminal", "freight_terminals", [25, 50, 100, 200], "Most terminals on the list are only proposed."], ["port", "ports", [50, 100, 250, 500]],
    ["icd", "icds", [25, 50, 100, 200]], ["mmlp", "mmlps", [25, 50, 100, 200]], ["air_cargo", "air_cargo", [25, 50, 100, 200]], ["icp", "icps", [50, 100, 250, 500]],
    ["iw_terminal", "iw_terminals", [50, 100, 250, 500]], ["fci_depot", "fci_depots", [25, 50, 100, 200]], ["expressway", "Expressway", [50, 100, 250, 500]], ["toll_plaza", "Toll plaza", [10, 25, 50, 100]],
  ].map(([key, kind, bands, warn]) => [key, { kind: KINDS[kind] && kind, label: KINDS[kind]?.one || kind, bands, warn }]));
  /** What the rows of a list can become in a warehouse study, and how many it takes. */
  const TAKE = { sites: { text: "possible sites", most: 20 }, demand: { text: "places of demand", most: 200 } };
  const BASIS_ESTATE = {
    title: "Distance of an industrial estate", method: "Straight line on the ground from the estate's own point to the nearest facility. The point stands for the estate; it is not the truck gate or a free plot.",
    denominator: "318 named industrial estates.", missing: "An estate without a measurement is counted as unknown.",
  };

  // ---- files ----

  const FILES = {
    meta: ["meta.json", "dates and sources"], metrics: ["metrics.json", "figures of the districts"], states: ["states.geojson", "outlines of the states"],
    districts: ["districts.geojson", "outlines of the districts"], hubs: ["hubs.json", "ports, parks and other facilities"], places: ["places.json", "railway stations and sub-districts"],
    estates: ["estate_access.json", "distances of the industrial estates"], port_hours: ["port_matrix_compact.json", "drive times to the ports"],
    park_hours: ["mmlp_matrix_compact.json", "drive times to the logistics parks"], port_areas: ["isochrones_ports.geojson", "reach of the ports"],
    park_areas: ["isochrones_mmlps.geojson", "reach of the logistics parks"], dfc: ["dfc.geojson", "freight corridors"],
  };
  const D = {}, loading = {}, failed = {};

  function need(...names) {
    for (const name of names) {
      if (D[name] || loading[name] || failed[name]) continue;
      const stop = new AbortController(), late = setTimeout(() => stop.abort(), 60000);
      loading[name] = fetch("data/" + FILES[name][0], { signal: stop.signal })
        .then(r => { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
        .then(data => { D[name] = data; READY[name]?.(data); })
        .catch(error => { delete D[name]; failed[name] = error.name === "AbortError" ? "no answer within a minute" : error.message; })
        .finally(() => { clearTimeout(late); delete loading[name]; render(); for (const again of searches) again(); });
    }
  }

  // ---- prepared data ----

  let dist = [], states = [], limitsOf = {};
  const metric = {}, numberOf = new Map(), hubs = new Map(), stations = new Map(), entries = {};

  const nice = name => name !== name.toUpperCase() ? name
    : name.split(/([ \-(]+)/).map(w => /^(NTR|SAS|Y\.S\.R\.)$/.test(w) ? w : w === "AND" ? "and" : w.charAt(0) + w.slice(1).toLowerCase()).join("");
  /** A label inside a sentence: a small first letter, but names such as Gati Shakti or MMLP stay as they are. */
  const inline = label => /^\S+ [A-Z]|^[A-Z]{2}/.test(label) ? label : label.charAt(0).toLowerCase() + label.slice(1);
  const whereOf = i => i === undefined ? "" : dist[i].name + ", " + dist[i].state;

  const READY = {
    metrics(data) {
      dist = data.districts.map(([state, raw, code, island, pop11, pop26, villages, area, lon, lat], i) =>
        ({ i, id: `d:${state}~${raw}`, type: "district", state, raw, name: nice(raw), code, island: !!island, pop11, pop26, villages, area, lon, lat, x: project(lon, lat)[0], y: project(lon, lat)[1] }));
      dist.forEach(d => numberOf.set(d.state + "~" + d.raw, d.i));
      states = [...new Set(dist.map(d => d.state))].sort();
      for (const m of [...data.metrics, ...data.more]) metric[m.key] = m;
      START.weights = Object.fromEntries(data.standard.map(key => [key, metric[key].default_weight]));
      state.weights = { ...START.weights };
      districtEntries();
      if (D.meta) follow(location.hash);
    },
    meta(data) { if (D.metrics) { districtEntries(); follow(location.hash); } $("data-note").textContent = `Data ${data.data_version}, highways of ${data.roads_date}, model run ${data.stage4_run_id}.`; },
    states() { outlines(); },
    districts() { outlines(); },
    hubs(data) {
      const also = {};
      for (const { a, n } of D.meta?.facility_aliases || []) (also[n] ||= []).push(a);
      entries.hubs = [];
      for (const [kind, list] of Object.entries(data)) for (const h of list) {
        const key = h.code || `${kind}:${h.name}`, [x, y] = h.lon === undefined ? [] : project(h.lon, h.lat);
        const hub = { ...h, id: "h:" + key, type: "hub", kind, x, y, i: h.dist };
        hubs.set(key, hub);
        entries.hubs.push({ id: hub.id, type: "hub", name: h.name, code: h.code, alt: h.unlocode, aliases: also[h.name], kind: KINDS[kind].one, where: h.dist === undefined ? h.state : whereOf(h.dist), rough: !SURE.has(h.precision), nowhere: x === undefined, state: h.state });
      }
    },
    places(data) {
      entries.places = data.stations.map(([name, code, former, i, lon, lat, old]) => {
        const [x, y] = project(lon, lat), s = { id: "s:" + code, type: "station", kind: "stations", name, code, former, i, lon, lat, x, y, old: !!old, state: dist[i].state, precision: old ? "unverified" : "station" };
        stations.set(code, s);
        return { id: s.id, type: "station", name, code, alt: former, kind: KINDS.stations.one, where: whereOf(i), state: s.state };
      }).concat(data.subdistricts.map(([name, code, i, lon, lat]) => ({ id: dist[i].id, type: "subdistrict", name: nice(name), code, kind: "Sub-district", where: whereOf(i), state: dist[i].state, at: [lon, lat] })));
    },
  };

  function districtEntries() {
    const also = dist.map(() => []);
    for (const { a, s, d } of D.meta?.aliases || []) also[numberOf.get(s + "~" + d)]?.push(a);
    for (const [i, name] of D.meta?.former_names || []) also[i]?.push(name);
    entries.districts = dist.map(d => ({ id: d.id, type: "district", name: d.name, code: d.code, aliases: also[d.i], kind: "District", where: d.state, state: d.state, people: d.pop11 }))
      .concat(states.map(s => ({ id: "state:" + s, type: "state", name: s, kind: "State or union territory", where: "" })));
    dist.forEach(d => { d.also = also[d.i]; });
    indexes = {};                                            // the other names may have come later than the districts
  }

  function outlines() { if (D.states && D.districts) { map.outlines(D.states, D.districts); lookAt(); } }
  const lookAt = () => { const d = state.mode === "villages" && resolve(state.of); if (d) map.at([d.i], 0.005); else if (state.state) map.at(inState().map(d => d.i)); else map.home(); };

  function resolve(id) {
    const key = String(id || "").slice(2);
    if (id?.startsWith("d:")) return numberOf.has(key) ? dist[numberOf.get(key)] : null;
    if (id?.startsWith("h:")) return hubs.get(key) || null;
    if (id?.startsWith("v:")) return villages?.list?.[key] || null;
    return id?.startsWith("s:") ? stations.get(key) || null : null;
  }
  /** The place, if its point is known. That of 43 cargo terminals is not. */
  const spot = id => { const p = resolve(id); return p && p.x !== undefined ? p : null; };

  // ---- what is chosen ----

  /** The file that the details of a place need. Not every page needs it, but every page can show the details. */
  const fileOf = id => id.startsWith("h:") ? ["hubs"] : id.startsWith("s:") ? ["places"] : id.startsWith("d:") ? ["port_hours"] : [];

  const START = {
    mode: "districts", view: "both", state: "", metric: "port_drive_time_hours", table: "districts", layers: [], strict: false, pick: "", pins: [], weights: null,
    measure: "rail_station", vehicle: "LMV", how: "more", limit: 25, show: "match", of: "", near: "rail_station", beyond: 0, hub: "", reach: 12, from: "", to: "",
    alpha: 0.85, beta: 1.65, major: false, paint: "port", count: 5, goal: "time", hours: 8, people: "pop26",
  };
  const state = structuredClone(START);
  let cargo = {}, within = "", sorts = {}, route = null, asking = null, notes = [], model = null, shown = [], lost = [], placed = "";
  let villages = null;                                       // {id, list, error}: the villages of one district, asked from the server

  const one = list => text => list.includes(text) ? text : undefined;
  const oneOf = table => text => Object.hasOwn(table, text) ? text : undefined;                       // "constructor" is in every object, but not its own
  const known = (items, good, what) => { const kept = items.filter(good); if (kept.length < items.length) lost.push(what); return kept; };
  const between = (low, high) => text => { const v = Number(text); return text.trim() !== "" && v >= low && v <= high ? v : undefined; };
  const place = text => /^[dhs]:.{1,120}$/.test(text) && (!text.startsWith("d:") || resolve(text)) ? text : undefined;
  const KEYS = {      // the only things a link can hold: no text that was typed, no coordinates, no rates, no shipments
    mode: { as: "show", read: oneOf(MODES), says: "the page" },
    view: { as: "view", read: one(["map", "both", "list"]), says: "the view" },
    state: { as: "state", read: t => states.includes(t) ? t : undefined, says: "the state" },
    metric: { as: "figure", read: oneOf(metric), says: "the figure" },
    table: { as: "table", read: one(["districts", "facilities"]), says: "the list" },
    layers: { as: "layers", read: t => known(t.split(","), (k, n, all) => Object.hasOwn(KINDS, k) && all.indexOf(k) === n, "a kind of facility"), write: v => v.join(","), says: "the facilities" },
    strict: { as: "strict", read: t => t === "1", write: v => v ? "1" : "", says: "the filter for weak evidence" },
    pick: { as: "place", read: place, write: v => v.startsWith("v:") ? "" : v, says: "the chosen place" },        // villages have no number that stays the same
    pins: { as: "compare", read: t => known(t.split("|"), (id, n, all) => id.startsWith("d:") && resolve(id) && all.indexOf(id) === n && n < 5, "a district to compare"), write: v => v.join("|"), says: "the districts to compare" },
    weights: { as: "weights", read: readWeights, write: w => Object.entries(w || {}).map(([k, v]) => k + "~" + v).join(","), says: "the weights" },
    measure: { as: "to", read: t => Object.hasOwn(MEASURES, t) || /^[A-Z]{2,4}-\d{1,5}$/.test(t) ? t : undefined, says: "the facility for the estates" },
    vehicle: { as: "vehicle", read: t => D.meta.vehicles.some(v => v.id === t) ? t : undefined, says: "the vehicle" },
    how: { as: "how", read: one(["more", "most"]), says: "the comparison" },
    limit: { as: "limit", read: between(0, 3000), says: "the limit" },
    show: { as: "result", read: one(["match", "other", "unknown", "all"]), says: "the result" },
    of: { as: "villages", read: t => t.startsWith("d:") ? place(t) : undefined, says: "the district of the villages" },
    near: { as: "nearest", read: oneOf(TO), says: "the facility for the villages" },
    beyond: { as: "beyond", read: between(0, 3000), says: "the distance of the villages" },
    hub: { as: "hub", read: t => /^(PRT|MMLP)-\d{3}$/.test(t) ? t : undefined, says: "the port or park" },
    reach: { as: "within", read: t => one([4, 8, 12, 24])(Number(t)), says: "the hours" },
    from: { as: "from", read: place, says: "the start of the route" },
    to: { as: "goal", read: place, says: "the end of the route" },
    alpha: { as: "alpha", read: between(0, 2), says: "α" }, beta: { as: "beta", read: between(0.5, 4), says: "β" },
    major: { as: "major", read: t => t === "1", write: v => v ? "1" : "", says: "the ports" },
    paint: { as: "map", read: one(["port", "share", "open"]), says: "the map" },
    count: { as: "sites", read: between(1, 10), says: "the number of sites" },
    goal: { as: "aim", read: one(["time", "cover"]), says: "the aim" },
    hours: { as: "hours", read: between(1, 48), says: "the hours" },
    people: { as: "people", read: one(["pop26", "pop11", "equal"]), says: "the weight" },
  };

  function readWeights(text) {
    const pairs = known(text.split(",").map(p => p.split("~")), ([k, v]) => D.metrics.metrics.some(m => m.key === k) && Number(v) >= 0 && Number(v) <= 100 && v !== "", "a weight");
    return pairs.length ? Object.fromEntries(pairs.map(([k, v]) => [k, Number(v)])) : undefined;
  }

  function address() {
    const text = writeLink(state, START, KEYS);
    return text ? text + "&run=" + encodeURIComponent(D.meta.stage4_run_id) : "";
  }

  /** Takes over what an address holds. What this data does not have is named and left out. */
  function follow(hash) {
    lost = [];
    const { values, refused } = readLink(hash, KEYS), run = new URLSearchParams(hash.replace(/^#/, "")).get("run");
    Object.assign(state, structuredClone(START), values);
    lost.push(...refused);
    notes = [];
    if (lost.length) notes.push(`This link has parts that this data does not know, so they were left out: ${[...new Set(lost)].join(", ")}.`);
    if (run && run !== D.meta.stage4_run_id) notes.push(`This link was made with model run ${run.slice(0, 40)}. This page has run ${D.meta.stage4_run_id}, so figures can differ.`);
  }

  /** Changes what is chosen. ``quiet`` changes replace the last step of the browser history instead of adding one. */
  function go(changes, { quiet = false, keep = false, list = true } = {}) {
    Object.assign(state, changes);
    const now = "#" + address();
    if (now !== (location.hash || "#")) history[quiet ? "replaceState" : "pushState"](null, "", now === "#" ? location.pathname + location.search : now);
    render({ keep, list });
  }

  function reset() {
    noRoute(); cargo = {}; within = ""; $("within").value = ""; notes = []; sorts = {}; folds.clear();
    go({ ...structuredClone(START), mode: state.mode, view: state.view });
    map.home();
  }

  // ---- pieces of HTML ----

  const option = (value, label, now, off) => `<option value="${esc(value)}"${String(value) === String(now) ? " selected" : ""}${off ? " disabled" : ""}>${esc(label)}</option>`;
  const field = (id, label, inner, help = "") => `<div class="field"><label for="${id}">${esc(label)}</label>${inner}${help && `<p class="help">${help}</p>`}</div>`;
  const choice = (id, label, key, options, help) => field(id, label, `<select id="${id}" data-set="${key}">${options}</select>`, help);
  const amount = (id, label, key, low, high, step, help) => field(id, label, `<input id="${id}" type="number" data-set="${key}" value="${esc(state[key])}" min="${low}" max="${high}" step="${step}">`, help);
  const tick = (id, label, on, attributes) => `<label class="tick" for="${id}"><input id="${id}" type="checkbox"${on ? " checked" : ""} ${attributes}> ${esc(label)}</label>`;
  const button = (text, act, arg, more = "") => `<button type="button" data-do="${act}"${arg === undefined ? "" : ` data-arg="${esc(arg)}"`} ${more}>${esc(text)}</button>`;
  const away = (url, text) => /^https?:\/\//.test(url || "") ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(text)}</a>` : esc(text);
  const facts = pairs => `<dl>${pairs.filter(Boolean).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("")}</dl>`;
  const bar = (percent, look = "") => `<span class="bar" aria-hidden="true"><span class="${look}" style="width:${Math.max(0, Math.min(100, percent)).toFixed(1)}%"></span></span>`;
  const table = (heads, rows) => `<table><thead><tr>${heads.map(h => `<th scope="col">${esc(h)}</th>`).join("")}</tr></thead><tbody>${rows.map(r => `<tr>${r.map((c, k) => k ? `<td>${c}</td>` : `<th scope="row">${c}</th>`).join("")}</tr>`).join("")}</tbody></table>`;
  /** For a part that folds: as the person left it, or else open if something in it is chosen. */
  const folds = new Map(), unfolded = (key, used) => ` data-fold="${key}"${folds.get(key) ?? used ? " open" : ""}`;
  const stateChoice = () => choice("c-state", "State", "state", option("", "All India", state.state) + states.map(s => option(s, s, state.state)).join(""));
  const basisText = b => b ? `<p>${esc(b.method)}</p><p><b>As of:</b> ${esc(b.date || "")}</p><p><b>Covers:</b> ${esc(b.denominator || "")} ${esc(b.missing || "")}</p>${b.link ? `<p>${away(b.link, "Method and assumptions")}</p>` : ""}` : "";

  const hasState = () => !["compare", "reach", "villages"].includes(state.mode);       // these pages have no filter for a state
  const inState = () => state.state ? dist.filter(d => d.state === state.state) : dist;
  const hoursText = h => missing(h) ? "—" : number(h, h < 10 ? 2 : 1) + " h";
  function show(m, v) {
    if (missing(v)) return "no value";
    if (m.categories) return v;
    const digits = m.unit === "hours" ? 2 : m.unit === "index 0-1" ? 2 : 1;
    return number(v, digits) + (m.unit === "hours" ? " h" : m.unit === "%" ? " %" : m.unit === "km" ? " km" : "");
  }
  const titled = m => m.label + (m.unit ? ", " + m.unit : "");
  const facilityOf = m => Object.keys(NEAREST).find(f => m.key.startsWith(f + "_drive_time") || m.key.startsWith(f + "_road_distance"));
  const dfcWarning = (m, i) => m.basis === "cost" ? D.metrics.dfc_warnings?.[i] || "" : "";
  const dfcNote = count => count ? `⚠ In ${count} ${count === 1 ? "district" : "districts"}, the lowest price depends on an unconfirmed DFC station.` : "";
  const metricTip = (m, i) => [show(m, m.v[i]), doubtful(m, i) ? "(long detour)" : "", dfcWarning(m, i)].filter(Boolean).join(" ");
  const doubtful = (m, i) => { const f = facilityOf(m); return !!f && D.metrics.nearest[f].detour.includes(i); };
  const ramp = (n, classes) => "c" + (classes <= 1 ? 2 : Math.round(n * 4 / (classes - 1)));       // the darkest class is always the highest

  // ---- the lists and maps, one for each page ----

  /** Classes of a figure over the whole country, so that a filter does not move them. */
  function classesOf(m) {
    return limitsOf[m.key] ||= m.categories ? { names: m.categories, of: v => m.categories.indexOf(v), look: n => "k" + n }
      : (() => { const limits = classLimits(m.v, 5), names = classNames(m.v, limits, v => v.toLocaleString("en-IN", { maximumFractionDigits: 2 })); return { names, of: v => classOf(v, limits), look: n => ramp(n, names.length) }; })();
  }

  /** The colours of a map, and a legend that counts the districts on it. ``rows``: [{i, value}]. */
  function shade(rows, classes, title, note) {
    const at = new Map(rows.map(r => [r.i, classes.of(r.value)])), counts = classes.names.map(() => 0);
    let none = 0;
    for (const c of at.values()) if (c < 0) none++; else counts[c]++;
    return {
      colour: i => !at.has(i) ? "off" : at.get(i) < 0 ? "none" : classes.look(at.get(i)),
      legend: { title, note, items: classes.names.map((text, n) => ({ look: classes.look(n), text, count: counts[n] })).concat(none ? [{ look: "none", text: "no value", count: none }] : []) },
    };
  }

  const facilitiesShown = () => state.layers.flatMap(kind => kind === "stations" ? [...stations.values()] : [...hubs.values()].filter(h => h.kind === kind))
    .filter(h => (!state.state || h.state === state.state) && (!state.strict || SURE.has(h.precision)));

  const dot = h => ({ id: h.id, x: h.x, y: h.y, look: "k-" + h.kind + (SURE.has(h.precision) ? "" : " rough"), shape: h.kind === "stations" ? "dot" : "round", letter: KINDS[h.kind].letter, tip: `<b>${esc(h.name)}</b><br>${esc(KINDS[h.kind].one)}` });

  const PAGES = {
    districts: {
      needs: () => ["states", "districts", "hubs", "places"],
      controls() {
        const known = [...D.metrics.metrics, ...D.metrics.more], m = metric[state.metric], b = D.metrics.basis[m.basis];
        const groups = FAMILIES.map(([key, label]) => `<optgroup label="${esc(label)}">${known.filter(x => (x.basis === "straight" ? "drive" : x.basis) === key).map(x => option(x.key, x.label, state.metric)).join("")}</optgroup>`).join("");
        const way = { lower_is_better: "Lower is better.", higher_is_better: "Higher is better.", none: "" }[m.direction];
        return stateChoice() + choice("c-metric", "Figure", "metric", groups)
          + `<details class="about"${unfolded("figure")}><summary>${esc([m.unit && "In " + m.unit + ".", way].filter(Boolean).join(" ") || "About this figure")} How it is measured</summary>${m.description ? `<p>${esc(m.description)}</p>` : ""}${basisText(b)}</details>`
          + `<details class="about"${unfolded("layers", state.layers.length)}><summary>Facilities on the map${state.layers.length ? `: ${state.layers.length}` : ""}</summary><div class="ticks">${Object.entries(KINDS).map(([k, v]) => tick("l-" + k, v.label, state.layers.includes(k), `data-layer="${k}"`)).join("")}</div></details>`
          + tick("c-strict", "Leave out weak evidence", state.strict, 'data-set="strict"')
          + `<p class="help">Hides figures with a long detour or an unconfirmed DFC station and facilities whose point is unchecked or only that of a city.</p>`;
      },
      show() { return ofFacilities() ? facilityList() : districtList(); },
    },

    compare: {
      needs: () => ["states", "districts"],
      controls() {
        const unused = D.metrics.metrics.filter(m => !(m.key in state.weights));
        return `<p class="lead">Compare two to five districts. Their order is that of the weighted score.</p>`
          + field("c-add", "Add a district", `<input id="c-add" type="text" placeholder="Name or LGD code" autocomplete="off" spellcheck="false"${state.pins.length >= 5 ? " disabled" : ""}>`, state.pins.length >= 5 ? "Five is the most. Remove one to add another." : "")
          + field("c-more", "Add a figure", `<select id="c-more" data-act="add-metric"><option value="">Choose…</option>${unused.map(m => option(m.key, m.label)).join("")}</select>`)
          + (writeLink({ w: state.weights }, { w: START.weights }, { w: { as: "w", write: KEYS.weights.write } }) ? button("Standard figures and weights", "weights") : "");
      },
      show() {
        const list = Object.keys(state.weights).map(k => metric[k]), rows = state.pins.map(id => resolve(id).i), first = metric[Object.keys(state.weights)[0]] || metric[START.metric];
        const result = rows.length ? compare(list, rows, state.weights) : null;
        const mapNote = dfcNote(dist.filter(d => dfcWarning(first, d.i)).length);
        const seen = shade(dist.map(d => ({ i: d.i, value: first.v[d.i] })), classesOf(first), titled(first), ["The map shows the first figure of the list.", mapNote].filter(Boolean).join(" "));
        const cost = list.find(m => m.basis === "cost");
        return {
          title: rows.length ? `Comparison of ${rows.length} district${rows.length > 1 ? "s" : ""}` : "No district chosen yet", basis: null, rows: [], html: comparison(result, list),
          file: result && { name: "comparison", columns: ["state", "district", "lgd_code", "rank", "score", ...list.flatMap(m => [m.key, m.key + "_percentile"]), ...(cost ? ["dfc_warning"] : [])],
            rows: result.items.map(it => [dist[it.row].state, dist[it.row].raw, dist[it.row].code, it.rank, it.overall, ...it.cells.flatMap(c => [c.value, c.score]), ...(cost ? [dfcWarning(cost, it.row)] : [])]) },
          tip: i => metricTip(first, i),
          map: { ...seen, chosen: rows, names: rows.map(i => ({ x: dist[i].x, y: dist[i].y, text: dist[i].name })) },
          method: ["Every figure is placed among all districts of India: 100 is the best district, 0 the worst. The score is the weighted mean of these places. A missing figure is left out and the other weights grow in proportion.", "The weights are yours; they are no official standard."],
        };
      },
    },

    estates: {
      needs: () => ["states", "districts", "hubs", "estates"],
      controls() {
        if (!D.estates) return "";
        const groups = { port: "Drive time to a port", mmlp: "Drive time to a logistics park", icd: "Drive time to an inland container depot", freight_terminal: "Drive time to a cargo terminal" }, drive = !MEASURES[state.measure];
        return stateChoice()
          + choice("c-measure", "Measure", "measure", `<optgroup label="Straight line">${Object.entries(MEASURES).map(([k, v]) => option(k, v.label, state.measure)).join("")}</optgroup>`
            + Object.entries(groups).map(([kind, label]) => `<optgroup label="${esc(label)}">${D.estates.facilities.filter(f => f[0] === kind).map(f => option(f[1], `${f[2]}, ${f[3]}`, state.measure)).join("")}</optgroup>`).join(""))
          + (drive ? choice("c-vehicle", "Vehicle", "vehicle", D.meta.vehicles.map(v => option(v.id, v.label, state.vehicle)).join("")) : "")
          + `<div class="row">${choice("c-how", "Show estates", "how", option("more", "farther than", state.how) + option("most", "at most", state.how))}${amount("c-limit", drive ? "Hours" : "Kilometres", "limit", 0, 3000, "any")}</div>`
          + choice("c-show", "In the list", "show", option("match", "Estates that match", state.show) + option("other", "Estates that do not", state.show) + option("unknown", "Estates without a measurement", state.show) + option("all", "All estates", state.show));
      },
      show: estateList,
    },

    villages: {
      needs() { askVillages(); return ["states", "districts", "hubs", "places"]; },
      controls: () => !API ? "" : field("c-of", "District", '<input id="c-of" type="text" placeholder="Name or LGD code" autocomplete="off" spellcheck="false">')
        + choice("c-near", "Distance to the nearest", "near", Object.entries(TO).map(([key, to]) => option(key, to.label, state.near)).join(""))
        + amount("c-beyond", "Only villages farther than (km)", "beyond", 0, 3000, "any"),
      show: villageList,
    },

    reach: {
      needs: () => ["states", "districts", "hubs", "places", "port_hours", "park_hours", "port_areas", "park_areas", "dfc"],
      controls() {
        if (!D.port_hours || !D.park_hours || !D.hubs) return "";
        const list = kind => [...hubs.values()].filter(h => h.kind === kind).map(h => option(h.code, h.name, state.hub)).join(""), park = state.hub.startsWith("MMLP");
        const nowhere = [state.from, state.to].filter(id => resolve(id) && !spot(id)).map(id => `<p class="help">The point of ${esc(resolve(id).name)} is not known, so no route can be calculated.</p>`).join("");
        const route = API ? `<div class="row">${field("c-from", "From", '<input id="c-from" type="text" autocomplete="off" spellcheck="false" placeholder="District, station, port…">')}${field("c-to", "To", '<input id="c-to" type="text" autocomplete="off" spellcheck="false" placeholder="District, station, port…">')}</div>`
          + choice("c-vehicle", "Vehicle", "vehicle", D.meta.vehicles.map(v => option(v.id, v.label, state.vehicle)).join("")) + `<p>${button("Calculate the route", "route", undefined, spot(state.from) && spot(state.to) ? 'class="main"' : 'class="main" disabled')}</p>${nowhere}<div id="route">${routeText()}</div>`
          : `<p class="help">Routes are calculated by the local server, not on this page. Start it with <code>gisindia4logistics serve --port 8000</code> and open <code>/atlas</code> there.</p>`;
        return choice("c-hub", "Reach of", "hub", option("", "Choose a port or a logistics park", state.hub) + `<optgroup label="Ports">${list("ports")}</optgroup><optgroup label="Logistics parks">${list("mmlps")}</optgroup>`)
          + choice("c-reach", "Within", "reach", [4, 8, 12, 24].map(h => option(h, h + " hours", park ? Math.min(state.reach, 12) : state.reach, park && h === 24)).join(""), park ? "The areas of the logistics parks end at 12 hours. The list has the drive time of every district." : "")
          + `<h3>One route on the highways</h3>${route}`;
      },
      show: reachList,
    },

    ports: {
      needs: () => ["states", "districts", "hubs", "port_hours"],
      controls() {
        if (!D.port_hours) return "";
        const list = D.port_hours.ports, slider = (id, label, key, low, high, help) => `<div class="field"><label for="${id}">${label}: <output id="${id}-now">${number(state[key], 2)}</output></label><input id="${id}" type="range" data-slide="${key}" min="${low}" max="${high}" step="0.05" value="${state[key]}"><p class="help">${help}</p></div>`;
        return stateChoice() + choice("c-paint", "On the map", "paint", option("port", "The most likely port", state.paint) + option("share", "Its share of the cargo", state.paint) + option("open", "How open the choice is", state.paint))
          + tick("c-major", "Only the 12 major ports", state.major, 'data-set="major"')
          + slider("c-alpha", "Pull of a large port (α)", "alpha", 0, 2, "0 means that size does not count.") + slider("c-beta", "Weight of distance (β)", "beta", 0.5, 4, "Higher means that each port serves a smaller area.")
          + `<details class="about"${unfolded("cargo", Object.keys(cargo).length)}><summary>Cargo of each port${Object.keys(cargo).length ? ` (${Object.keys(cargo).length} changed)` : ""}</summary><p class="help">Million tonnes a year. Change a value to try an expansion. These changes stay on this page and are not part of a link.</p>
             <div class="cargo">${list.map((p, j) => `<label for="g-${j}">${esc(p.short)}</label><input id="g-${j}" type="number" min="0" max="2000" step="any" value="${cargo[j] ?? p.cap_mt}" data-cargo="${j}">`).join("")}</div></details>`
          + `<p>${button("Standard settings", "gravity")}</p>`;
      },
      show: portList,
    },

    sites: {
      needs: () => ["states", "districts", "hubs", "park_hours"],
      controls: () => !D.park_hours ? "" : `<p class="lead">Which of the 20 logistics parks, open or planned, would serve the residents best if only some of them were open?</p>` + stateChoice()
        + `<div class="row">${amount("c-count", "Sites to open", "count", 1, 10, 1)}${choice("c-goal", "Aim", "goal", option("time", "Shortest average drive time", state.goal) + option("cover", "Most residents within reach", state.goal))}</div>`
        + (state.goal === "cover" ? amount("c-hours", "Within hours", "hours", 1, 48, "any") : "")
        + choice("c-people", "Count each district by", "people", option("pop26", "residents, projected for 2026", state.people) + option("pop11", "residents of 2011", state.people) + option("equal", "one, whatever its size", state.people)),
      show: siteList,
    },

    sources: { needs: () => [], controls: () => "", show: () => ({ title: "Sources and limits", page: sourcesPage() }) },
    plan: { needs: () => API ? ["states", "districts", "hubs", "places"] : [], controls: () => "", show: () => ({ title: "Plan a study", page: null }) },
  };

  function districtList() {
    const m = metric[state.metric], known = inState(), rows = known.filter(d => !(state.strict && (missing(m.v[d.i]) || doubtful(m, d.i) || dfcWarning(m, d.i))))
      .map(d => ({ id: d.id, i: d.i, name: d.name, under: d.state, find: d.name + " " + d.state + " " + d.also.join(" "), value: m.v[d.i], place: m.pct?.[d.i] ?? null, warn: doubtful(m, d.i), station: dfcWarning(m, d.i) }));
    const left = known.length - rows.length, b = D.metrics.basis[m.basis], long = rows.filter(r => r.warn).length;
    const stationNote = items => dfcNote(items.filter(r => r.station).length);
    return {
      title: count => `${count} district${count === 1 ? "" : "s"}${state.state ? " of " + state.state : ""}: ${m.label}`, basis: b, rows,
      note: [left ? `${left} left out because the figure is missing or doubtful.` : "", long ? `⚠ marks ${long} with a long detour: the road is over three times the straight line. The highway network may lack a nearer road.` : "", stationNote(rows), tabs()].filter(Boolean),
      columns: [
        { label: "District", of: r => r.name, main: true },
        { label: m.categories ? "Mode" : m.unit === "persons" ? "Residents" : m.unit[0].toUpperCase() + m.unit.slice(1), of: r => r.value, show: r => esc(show(m, r.value)) + (r.station ? `<small>⚠ ${esc(r.station)}</small>` : "") + (r.warn ? ' <span title="Long detour">⚠</span>' : ""), num: !m.categories, up: m.direction === "lower_is_better" },
        ...(m.pct && !m.categories ? [{ label: "Percentile", of: r => r.place, show: r => missing(r.place) ? "—" : number(r.place, 0), num: true }] : []),
      ],
      sort: { column: m.categories ? 0 : 1, up: m.categories || m.direction === "lower_is_better" }, take: ["sites", "demand"],
      file: { name: "districts_" + m.key, columns: ["state", "district", "lgd_code", m.key, "unit", "percentile_100_is_best", "long_detour", "date", "run", ...(m.basis === "cost" ? ["dfc_warning"] : [])],
        row: r => [dist[r.i].state, dist[r.i].raw, dist[r.i].code, r.value, m.unit, r.place, r.warn ? "yes" : "", b.date, D.meta.stage4_run_id, ...(m.basis === "cost" ? [r.station] : [])] },
      map: rows => ({ ...shade(rows, classesOf(m), titled(m), stationNote(rows)), points: facilitiesShown().filter(h => h.x !== undefined).map(dot), layers: state.layers }),
      tip: i => metricTip(m, i),
    };
  }

  const ofFacilities = () => state.table === "facilities" && !!state.layers.length;
  const tabs = () => !state.layers.length ? "" : { html: `<div class="tabs" role="group" aria-label="What the list shows">${button("Districts", "table", "districts", `aria-pressed="${state.table === "districts"}"`)}${button(`Facilities (${facilitiesShown().length})`, "table", "facilities", `aria-pressed="${state.table === "facilities"}"`)}</div>` };

  function facilityList() {
    const base = districtList(), rows = facilitiesShown().map(h => ({ id: h.id, h, name: h.name, under: h.i === undefined ? h.state : whereOf(h.i), find: `${h.name} ${h.code || ""} ${h.state} ${whereOf(h.i)}`, kind: KINDS[h.kind].one, precision: h.precision }));
    const blank = rows.filter(r => r.h.x === undefined).length;
    return {
      ...base, rows, title: count => `${count} facilit${count === 1 ? "y" : "ies"}${state.state ? " in " + state.state : ""}`, sort: { column: 0, up: true }, take: ["sites"],
      note: [blank ? `${blank} have no known point and are only in this list.` : "", "The operating status is not recorded, except for cargo terminals and some parks.", tabs()].filter(Boolean),
      columns: [{ label: "Facility", of: r => r.name, main: true }, { label: "Kind", of: r => r.kind }, { label: "Point", of: r => r.precision }, { label: "Status", of: r => r.h.status || "not recorded" }],
      file: { name: "facilities", columns: ["kind", "code", "name", "state", "district", "latitude", "longitude", "point_precision", "status", "status_note", "source"],
        row: ({ h }) => [KINDS[h.kind].one, h.code, h.name, h.state, h.i === undefined ? null : dist[h.i].raw, h.lat, h.lon, h.precision, h.status, h.status_note, h.source] },
      map: rows => ({ ...base.map(base.rows), points: rows.filter(r => r.h.x !== undefined).map(r => dot(r.h)), layers: state.layers }),
    };
  }

  // ---- comparison ----

  function comparison(result, list) {
    const weight = m => `<label class="weight" for="w-${m.key}">Weight <input id="w-${m.key}" type="number" min="0" max="100" step="0.05" value="${state.weights[m.key]}" data-weight="${m.key}"></label>${result ? `<small>${number(100 * result.share[m.key], 0)} % of the score</small>` : ""}`;
    if (!state.pins.length) return `<p class="empty">Add districts with the field above, or with “Compare” in the details of a district.</p>`;
    if (!result) return `<p class="empty">Every weight is 0, so there is no score. Give at least one figure a weight above 0.</p>${table(["Figure", "Weight"], list.map(m => [esc(m.label), weight(m)]))}`;
    const head = result.items.map(it => `<th scope="col"><button type="button" class="name" data-do="pick" data-arg="${esc(dist[it.row].id)}">${esc(dist[it.row].name)}</button><small>${esc(dist[it.row].state)}</small>${button("Remove", "unpin", dist[it.row].id, `class="plain" aria-label="Remove ${esc(dist[it.row].name)}"`)}</th>`).join("");
    const score = `<tr class="total"><th scope="row">Score<small>0 to 100, weighted</small></th>${result.items.map(it => `<td><b>${it.overall === null ? "—" : number(it.overall, 1)}</b>${it.rank ? `<small>place ${it.rank}</small>` : ""}${it.left_out.length ? `<small>without ${esc(it.left_out.join(", "))}</small>` : ""}</td>`).join("")}</tr>`;
    const body = list.map((m, k) => `<tr><th scope="row">${esc(m.label)}<small>${m.direction === "lower_is_better" ? "lower is better" : "higher is better"}</small>${weight(m)}${list.length > 1 ? button("Remove", "drop-metric", m.key, `class="plain" aria-label="Remove ${esc(m.label)}"`) : ""}</th>${result.items.map(it => { const c = it.cells[k], warning = dfcWarning(m, it.row); return `<td>${c.value === null ? "not available" : esc(show(m, c.value))}${warning ? `<small>⚠ ${esc(warning)}</small>` : ""}${c.score === null ? "" : bar(c.score) + `<small>percentile ${number(c.score, 0)}</small>`}</td>`; }).join("")}</tr>`).join("");
    const some = (start, cells) => cells.length ? [start + cells.map(c => `${esc(inline(c.label))} (${esc(show(metric[c.key], c.value))})`).join(" and for ")] : [];
    const words = result.items.map(it => `<li><b>${esc(dist[it.row].name)}</b>: ${[...some("among the best 30 % for ", it.strengths), ...some("among the last 30 % for ", it.gaps)].join("; ") || (it.overall === null ? "no figure is available" : `close to the middle in every figure${it.left_out.length ? " that is available" : ""}`)}.</li>`).join("");
    return `<div class="wide"><table class="compare"><thead><tr><td></td>${head}</tr></thead><tbody>${score}${body}</tbody></table></div><h3>In words</h3><ul>${words}</ul><p class="help">Percentile 80 means better than about 80 % of the districts of India; 100 is the best. A missing figure is left out, and the other weights grow in proportion.</p>`;
  }

  // ---- estates ----

  function estateList() {
    if (!D.estates || !D.hubs) return waitFor("estates", "hubs");
    const fixed = MEASURES[state.measure], j = fixed ? -1 : D.estates.facilities.findIndex(f => f[1] === state.measure);
    if (!fixed && j < 0) return { title: "This facility is not in the data", rows: [], columns: [], note: ["Choose another facility."], map: () => blank() };
    const cover = D.estates.terminals, vehicle = D.meta.vehicles.find(v => v.id === state.vehicle), near = fixed && D.estates.nearest[state.measure], target = fixed ? null : D.estates.facilities[j];
    const list = [...hubs.values()].filter(h => h.kind === "industrial_estates"), unit = fixed ? "km" : "h";
    const values = list.map((_, n) => fixed ? near.km[n] : missing(D.estates.hours[n][j]) ? null : D.estates.hours[n][j] / vehicle.speed), result = screen(values, state.how, Number(state.limit));
    const all = list.map((h, n) => ({ id: h.id, h, n, name: h.name, under: whereOf(h.i), find: `${h.name} ${h.code} ${whereOf(h.i)}`, value: values[n], result: result[n], nearest: fixed ? near.name[n] : target[2], code: fixed ? near.code?.[n] : target[1], warn: !fixed && D.estates.detours.some(([e, f]) => e === n && f === j) }))
      .filter(r => !state.state || r.h.state === state.state);
    const count = key => all.filter(r => r.result === key).length, label = fixed ? fixed.label : `Drive time to ${target[2]}`, question = `${state.how === "more" ? "farther than" : "at most"} ${number(Number(state.limit), 2)} ${unit}`;
    const warn = state.measure === "freight_terminal" ? `The list has ${cover.listed} cargo terminals, most of them only proposed. ${cover.with_point} have a known point; the others cannot be measured.`
      : state.measure === "open_terminal" ? `Only ${cover.open_with_point} of the ${cover.open} terminals documented as open have a known point. A long distance here does not show that no terminal is near.`
        : fixed ? fixed.warn : `Along National Highways from the estate's own point, for: ${inline(vehicle.label)}. The way inside the city and the gate are not known.`;
    const words = { match: "matches", other: "does not match", unknown: "unknown" };
    return {
      title: count_ => `${count("match")} of ${all.length} estates match: ${question}`, rows: state.show === "all" ? all : all.filter(r => r.result === state.show),
      basis: { ...BASIS_ESTATE, title: label, date: fixed && state.measure === "highway" ? "Highways of " + D.meta.roads_date + "." : "Data " + D.meta.data_version + ".", ...(fixed ? {} : { method: "Fastest way along National Highways from the estate's own point to the chosen facility, with the same network as a single route." }), link: D.meta.links.standards },
      note: [`${label}, ${question}: ${count("match")} match, ${count("other")} do not, ${count("unknown")} unknown.`, warn].filter(Boolean),
      columns: [{ label: "Estate", of: r => r.name, main: true }, { label: unit === "km" ? "Kilometres" : "Hours", of: r => r.value, show: r => missing(r.value) ? "unknown" : (unit === "h" ? hoursText(r.value) : number(r.value, 1) + " km") + (r.warn ? ' <span title="Long detour">⚠</span>' : ""), num: true }, { label: fixed ? "Nearest" : "Result", of: r => fixed ? r.nearest : words[r.result] }],
      sort: { column: 1, up: state.how === "most" }, take: ["sites"],
      file: { name: "industrial_estates", everything: all, columns: ["code", "name", "state", "district", "latitude", "longitude", "question", "result", unit === "km" ? "distance_km" : "drive_time_hours", "target", "target_code", "target_kind", "method", "vehicle", "long_detour", "limits_of_the_data", "source", "run"],
        row: r => [r.h.code, r.h.name, r.h.state, dist[r.h.i]?.raw, r.h.lat, r.h.lon, `${label}: ${question}`, r.result, r.value, r.nearest, r.code, fixed ? label : KINDS[{ port: "ports", mmlp: "mmlps", icd: "icds", freight_terminal: "freight_terminals" }[target[0]]].one, fixed ? "straight line" : "highway network", fixed ? "" : vehicle.id, r.warn ? "yes" : "", warn, r.h.source, D.meta.stage4_run_id] },
      map: () => ({
        ...blank(state.state),
        points: withText(all).map(r => ({ id: r.id, x: r.h.x, y: r.h.y, look: "e-" + r.result, shape: r.result === "unknown" ? "cross" : "dot", tip: `<b>${esc(r.name)}</b><br>${missing(r.value) ? "unknown" : unit === "h" ? hoursText(r.value) : number(r.value, 1) + " km"}${r.nearest ? " to " + esc(r.nearest) : ""}` }))
          .concat(target ? [{ id: "h:" + target[1], ...at(target[4], target[5]), look: "target", letter: "", shape: "square", tip: `<b>${esc(target[2])}</b>` }] : []),
        names: target ? [{ ...at(target[4], target[5]), text: target[2] }] : [], single: true,
        legend: { title: label, note: "", items: [["match", question], ["other", "not"], ["unknown", "unknown"]].map(([key, text]) => ({ look: "e-" + key, mark: true, text, count: withText(all).filter(r => r.result === key).length })) },
      }),
    };
  }

  const at = (lon, lat) => { const [x, y] = project(lon, lat); return { x, y }; };
  const blank = only => ({ colour: i => only && dist[i].state !== only ? "off" : "plain", legend: null });
  const waitFor = (...names) => ({ title: "Loading…", rows: [], columns: [], note: names.some(n => failed[n]) ? ["This page needs a file that could not be loaded. See the message above."] : [], map: () => blank() });

  // ---- villages ----

  const NO_VILLAGES = /^data (partially|not) available$/i;   // the Survey of India writes this in place of a name where it has no villages

  /** Asks for the outlines and distances of the villages of the chosen district, unless they are there. */
  async function askVillages() {
    const d = resolve(state.of);
    if (!API || !d || villages?.id === d.id) return;
    const mine = villages = { id: d.id };
    if (state.pick.startsWith("v:")) state.pick = "";
    try {
      const { features } = await call("villages", "/admin/villages/geojson?" + new URLSearchParams({ state: d.state, district: d.raw }));
      mine.list = features.map(({ geometry, properties: v }, n) => ({ id: "v:" + n, type: "village", i: d.i, name: NO_VILLAGES.test(v.village) ? "Area without village data" : v.village ? nice(v.village) : "no name", raw: v.village, sub: v.sub_district ? nice(v.sub_district) : "", code: v.village_code,
        lat: v.latitude, lon: v.longitude, ...at(v.longitude, v.latitude), d: pathOf(geometry, 3), outside: v.district_assignment === "nearest", v }));
    } catch (error) {
      if (error.name === "AbortError") return;               // another district was chosen in the meantime
      mine.error = error.message;
    }
    if (villages === mine && state.mode === "villages") render({ keep: true });
  }

  const nearName = (key, { v }) => { const name = v["nearest_" + key]; return ["nh", "expressway"].includes(key) && /^\d/.test(name) ? "NH " + name.replace(/;/g, ", ") : name || "no name"; };        // highways are named by number

  function villageList() {
    const d = resolve(state.of), to = TO[state.near], what = inline(to.label), only = (title, ...note) => ({ title, rows: [], columns: [], note, map: () => ({ ...blank(), chosen: d ? [d.i] : [] }) });
    if (!API) return only("Villages of a district", "The outlines of the villages come from the local server, not from this page.", { html: "<p>Start it with <code>gisindia4logistics serve --port 8000</code> and open <code>/atlas</code> there.</p>" });
    if (!d) return only("Choose a district", "The map then shows its villages, coloured by their distance from a station, a highway or another facility, and the list has them all.");
    if (villages?.id !== d.id || !(villages.list || villages.error)) return only(`Loading the villages of ${d.name}…`);
    if (villages.error) return only("The villages could not be loaded", { html: `<p class="trouble" role="alert">${esc(villages.error)} ${button("Try again", "villages-again")}</p>` });
    const all = villages.list, beyond = Number(state.beyond) || 0, names = bandNames(to.bands, "km"), band = r => bandOf(r.value, to.bands);
    const rows = all.map(r => ({ id: r.id, r, name: r.name, under: [r.sub, r.code && "code " + r.code].filter(Boolean).join(", "), find: `${r.name} ${r.sub} ${r.code || ""} ${nearName(state.near, r)}`, value: r.v[`dist_${state.near}_km`], nearest: nearName(state.near, r) })).filter(r => !beyond || r.value > beyond);
    const bare = all.filter(r => NO_VILLAGES.test(r.raw)).length;
    const points = (to.kind === "stations" ? [...stations.values()] : [...hubs.values()].filter(h => h.kind === to.kind)).filter(h => h.x !== undefined).map(dot);
    return {
      title: beyond ? `${number(rows.length, 0)} of ${number(all.length, 0)} villages of ${d.name} are more than ${number(beyond, 2)} km from the nearest ${what}` : `${number(all.length, 0)} village${all.length === 1 ? "" : "s"} of ${d.name}, ${d.state}`, rows,
      basis: D.metrics.basis.village, note: [`Straight line from a point inside each village to the nearest ${what}. The road is longer.`, to.warn, bare ? `${bare} of the ${number(all.length, 0)} ${bare === 1 ? "is an area" : "are areas"} for which the Survey of India gives no villages.` : ""].filter(Boolean),
      columns: [{ label: "Village", of: r => r.name, main: true }, { label: "Kilometres", of: r => r.value, show: r => number(r.value, 1), num: true }, { label: "Nearest", of: r => r.nearest }], sort: { column: 1, up: false },
      file: { name: `villages_${norm(d.name).replace(/ /g, "_")}_${state.near}`, columns: ["state", "district", "lgd_code", "sub_district", "village", "village_code", "latitude", "longitude", "facility", "nearest", "distance_km", "method", "data"],
        row: ({ r, value, nearest }) => [d.state, d.raw, d.code, r.v.sub_district, r.raw, r.code, r.lat, r.lon, to.label, nearest, value, "straight line", D.meta.data_version] },
      map(rows) {
        const listed = new Map(rows.map(r => [r.id, band(r)]));
        return {
          ...blank(), points,
          areas: all.map(r => ({ id: r.id, d: r.d, look: "village " + (listed.has(r.id) ? "c" + listed.get(r.id) : "off"), tip: () => [`<b>${esc(r.name)}</b>`, esc(r.sub), `${number(r.v[`dist_${state.near}_km`], 1)} km to ${esc(nearName(state.near, r))}`].filter(Boolean).join("<br>") })),
          legend: { title: `Straight line to the nearest ${what}`, note: "", items: [...names.map((text, n) => ({ look: "c" + n, text, count: rows.filter(r => listed.get(r.id) === n).length })), ...(rows.length < all.length ? [{ look: "off", text: "not in the list", count: all.length - rows.length }] : []),
            ...(to.kind ? [{ look: "letter", letter: KINDS[to.kind].letter || "•", text: KINDS[to.kind].label }] : [])] },
        };
      },
    };
  }

  // ---- reach ----

  function reachList() {
    if (!D.port_hours || !D.park_hours || !D.hubs) return waitFor("port_hours", "park_hours", "hubs");
    const line = route?.lines || [], ends = route ? [route.from, route.to].map(p => ({ id: p.id, x: p.x, y: p.y, look: "target", shape: "square", letter: "", tip: `<b>${esc(p.name)}</b>` })) : [], endNames = route ? [route.from, route.to].map(p => ({ x: p.x, y: p.y, text: p.name })) : [];
    const h = hubs.get(state.hub);
    if (!h) return { title: route ? "A route" : "Choose a port or a logistics park", rows: [], columns: [], note: state.hub ? [`${state.hub} is not in this data. Choose another port or park.`] : route ? [] : ["The list then shows every district within reach, and the map the area."], map: () => ({ ...blank(), lines: line, points: ends, names: endNames }) };
    const park = h.kind === "mmlps", source = park ? D.park_hours : D.port_hours, j = (park ? source.mmlps : source.ports).findIndex(p => p.name === h.name), most = park ? Math.min(12, state.reach) : state.reach;
    const bands = [4, 8, 12, 24].filter(b => b <= most), band = v => bands.findIndex(b => v <= b);
    const rows = dist.filter(d => !missing(source.t[d.i][j]) && source.t[d.i][j] <= most).map(d => ({ id: d.id, i: d.i, name: d.name, under: d.state, find: d.name + " " + d.state, value: source.t[d.i][j] }));
    const areas = (park ? D.park_areas : D.port_areas)?.features.filter(f => f.properties.code === h.code && f.properties.h <= most).sort((a, b) => b.properties.h - a.properties.h) || [];
    return {
      title: `${rows.length} district${rows.length === 1 ? "" : "s"} within ${most} h of ${h.short || h.name}`, rows,
      basis: { ...D.metrics.basis.drive, title: "Reach on National Highways" },
      note: ["Drive time of a car or van. A two-axle truck needs about 1.2 times, a multi-axle truck 1.25 times as long.", "The list counts a district by its representative point. The area on the map is drawn around the roads within reach, so the two can differ at the edge."],
      columns: [{ label: "District", of: r => r.name, main: true }, { label: "Drive time", of: r => r.value, show: r => hoursText(r.value), num: true }], sort: { column: 1, up: true },
      file: { name: "reach_" + h.code, columns: ["state", "district", "lgd_code", "hub", "hub_code", "drive_time_hours", "vehicle", "run"], row: r => [dist[r.i].state, dist[r.i].raw, dist[r.i].code, h.name, h.code, r.value, "LMV", D.meta.stage4_run_id] },
      map: rows => ({
        ...blank(), areas: areas.map(f => ({ geometry: f.geometry, look: "band b" + bands.indexOf(f.properties.h) })), lines: line,
        points: [{ ...dot(h), letter: KINDS[h.kind].letter }, ...ends], names: [{ x: h.x, y: h.y, text: h.short || h.name }, ...endNames], single: true,
        legend: { title: `Drive time from ${h.short || h.name}`, note: areas.length ? "Districts by their representative point." : "The area could not be drawn.", items: bands.map((b, n) => ({ look: "b" + n, text: n ? `${bands[n - 1]} to ${b} h` : `up to ${b} h`, count: rows.filter(r => band(r.value) === n).length })) },
      }),
      tip: i => hoursText(source.t[i][j]),
    };
  }

  /** The place as the route service wants it. */
  function location_(p) {
    if (p.type === "district") return { type: "district", district: p.raw, state: p.state, ...(missing(p.code) ? {} : { district_code: p.code }) };
    const kind = KINDS[p.kind];
    return kind.api && p.code ? { type: "hub", hub_type: kind.api, code: p.code } : { type: "coordinate", latitude: p.lat, longitude: p.lon, label: p.name };
  }

  const calls = {};
  /** Asks the local server. A second question of the same kind cancels the first, so that a late answer cannot replace a newer one. */
  async function call(slot, path, body) {
    calls[slot]?.abort();
    const stop = calls[slot] = new AbortController();
    const answer = await fetch(API + path, { signal: stop.signal, ...(body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}) });
    const data = await answer.json().catch(() => null);
    if (!answer.ok) throw new Error(data?.detail?.message || `The local server answered with ${answer.status}.`);
    return data;
  }

  /** A route belongs to its two ends and its vehicle. When one of them changes it goes, and so does the one that is being calculated. */
  function noRoute() { calls.route?.abort(); route = null; if (asking === "route") asking = null; }

  async function findRoute() {
    const from = spot(state.from), to = spot(state.to), vehicle = D.meta.vehicles.find(v => v.id === state.vehicle);
    if (!from || !to) return;
    const straight = distance(from, to);
    noRoute(); asking = "route"; render();
    try {
      const r = await call("route", "/route/highway", { origin: location_(from), destination: location_(to), vehicle_type: vehicle.id, geometry_detail: "simplified" });
      route = { from, to, vehicle, r, straight, lines: r.route_geometry ? [{ geometry: r.route_geometry, look: "route" }] : [] };
    } catch (error) {
      if (error.name === "AbortError") return;
      route = { from, to, vehicle, straight, error: error.message, lines: [] };
    }
    asking = null;
    render();
  }

  function distance(a, b) {
    const rad = Math.PI / 180, h = Math.sin((b.lat - a.lat) * rad / 2) ** 2 + Math.cos(a.lat * rad) * Math.cos(b.lat * rad) * Math.sin((b.lon - a.lon) * rad / 2) ** 2;
    return 2 * 6371.0088 * Math.asin(Math.sqrt(h));
  }

  function routeText() {
    if (asking === "route") return `<p role="status">Calculating… The first route after a start takes about half a minute, because the server loads the highway network.</p>`;
    if (!route) return "";
    const { r, from, to, vehicle, straight } = route, line = `<p><b>${esc(from.name)}</b> to <b>${esc(to.name)}</b></p>`;
    if (route.error) {
      const near = [...hubs.values()].filter(h => h.kind === "ports").map(h => [distance(from, h), h]).sort((a, b) => a[0] - b[0]).slice(0, 3);
      return `${line}<p class="trouble">${esc(route.error)}</p><p>The straight line is ${number(straight, 0)} km. The nearest ports to the start, also in a straight line: ${near.map(([km, h]) => `${esc(h.short)} (${number(km, 0)} km)`).join(", ")}. Try one of them, or another start.</p>`;
    }
    const q = r.route_quality || {}, long = longDetour(r.distance_km, straight, D.meta.detour);
    return line + facts([
      ["By road", `${number(r.distance_km, 0)} km`], ["Drive time", `${esc(r.drive_time_formatted || hoursText(r.drive_time_hours))} (${esc(inline(vehicle.label))})`], ["Straight line", `${number(straight, 0)} km`],
      ["To the highway", `${number(r.origin_access_distance_km, 1)} km at the start and ${number(r.destination_access_distance_km, 1)} km at the end, in a straight line`],
      r.toll_estimate && !missing(r.toll_estimate.total_toll_inr) && ["Tolls, estimated", "₹ " + number(r.toll_estimate.total_toll_inr, 0)],
    ]) + (long ? `<p class="trouble">⚠ The road is over three times the straight line. Either the terrain is like that, or the network lacks a road.</p>` : "")
      + (q.warnings || []).map(w => `<p class="help">${esc(plainNote(w))}</p>`).join("") + `<p class="help">National Highways and selected links only. State roads, traffic and closures are not in the network.</p>`;
  }

  // ---- port choice ----

  const FIRST = ["Paradip", "Mundra", "Visakhapatnam", "Kolkata/Haldia", "JNPT", "Chennai"];       // the six ports with the most districts have a colour of their own

  function portList() {
    if (!D.port_hours) return waitFor("port_hours");
    const list = D.port_hours.ports, result = portChoice(D.port_hours.t, list, { alpha: state.alpha, beta: state.beta, cargo: list.map((p, j) => cargo[j] ?? p.cap_mt), majorOnly: state.major });
    const rows = inState().map(d => { const r = result[d.i]; return { id: d.id, i: d.i, r, name: d.name, under: d.state, find: `${d.name} ${d.state} ${r ? list[r.best].name : ""}`, value: r ? r.best : null }; });
    const colour = j => FIRST.includes(list[j].short) ? "k" + FIRST.indexOf(list[j].short) : "other", changed = state.major || state.alpha !== START.alpha || state.beta !== START.beta || Object.keys(cargo).length;
    const names = state.major ? "the 12 major ports" : "all 22 ports";
    return {
      title: count => `${count} districts and their most likely port`, rows, basis: { ...D.metrics.basis.gravity, denominator: `Choice among ${names}.` },
      note: ["A model, not observed cargo flows: it weighs the cargo of each port against the drive time to it, and is not fitted to real flows.", changed ? "You changed the settings, so these results differ from the published ones." : ""].filter(Boolean),
      columns: [{ label: "District", of: r => r.name, main: true }, { label: "Most likely port", of: r => r.r ? list[r.r.best].short : null, show: r => r.r ? `${esc(list[r.r.best].short)}<small>${hoursText(r.r.hours)}</small>` : "none" },
        { label: "Share", of: r => r.r?.share ?? null, show: r => r.r ? `${number(r.r.share, 0)} %` : "—", num: true }, { label: "Second", of: r => r.r && r.r.second >= 0 ? list[r.r.second].short : null, show: r => r.r && r.r.second >= 0 ? `${esc(list[r.r.second].short)}<small>${number(r.r.share2, 0)} %</small>` : "none" }],
      sort: { column: 0, up: true },
      file: { name: "port_choice", columns: ["state", "district", "lgd_code", "most_likely_port", "share_pct", "drive_time_hours", "second_port", "second_share_pct", "openness_0_to_1", "ports_compared", "alpha", "beta", "cargo_changed", "run"],
        row: r => [dist[r.i].state, dist[r.i].raw, dist[r.i].code, ...(r.r ? [list[r.r.best].name, r.r.share, r.r.hours, r.r.second < 0 ? null : list[r.r.second].name, r.r.share2, r.r.open] : [null, null, null, null, null, null]), names, state.alpha, state.beta, Object.keys(cargo).length ? "yes" : "", D.meta.stage4_run_id] },
      map: rows => {
        const count = list.map(() => 0);
        for (const r of rows) if (r.r) count[r.r.best]++;
        const used = list.map((p, j) => j).filter(j => count[j]).sort((a, b) => count[b] - count[a]), points = used.map(j => ({ ...at(list[j].lon, list[j].lat), id: [...hubs.values()].find(h => h.name === list[j].name)?.id, look: "k-ports", letter: "P", tip: `<b>${esc(list[j].name)}</b><br>${count[j]} districts` }));
        const names = used.map(j => ({ ...at(list[j].lon, list[j].lat), text: list[j].short }));
        if (state.paint !== "port") {
          const share = state.paint === "share", limits = share ? [15, 20, 30, 50] : [0.5, 0.7, 0.8, 0.9], of = v => classOf(v, limits), text = share ? v => v + " %" : v => String(v);
          const seen = shade(rows.map(r => ({ i: r.i, value: r.r ? (share ? r.r.share : r.r.open) : null })), { names: classNames([], limits, text), of, look: n => "c" + n }, share ? "Share of the most likely port" : "How open the choice is, 0 to 1", share ? "A high share means a clear choice." : "Near 1 means that many ports compete.");
          return { ...seen, points, names, single: true };
        }
        const mine = new Map(rows.map(r => [r.i, r.r ? colour(r.r.best) : "none"])), top = used.filter(j => colour(j) !== "other"), rest = used.filter(j => colour(j) === "other"), none = rows.filter(r => !r.r).length;
        return { colour: i => mine.get(i) || "off", points, names, single: true, legend: { title: "Most likely port", note: rest.length ? "Zoom in for the names of all ports in grey." : "", items: [...top.map(j => ({ look: colour(j), text: list[j].short, count: count[j] })), ...(rest.length ? [{ look: "other", text: rest.map(j => list[j].short).join(", "), count: rest.reduce((s, j) => s + count[j], 0) }] : []), ...(none ? [{ look: "none", text: "no road to a port", count: none }] : [])] } };
      },
      tip: i => result[i] ? `${list[result[i].best].short}, ${number(result[i].share, 0)} %` : "no road to a port",
    };
  }

  // ---- hub sites ----

  function siteList() {
    if (!D.park_hours) return waitFor("park_hours");
    const parks = D.park_hours.mmlps, hours = D.park_hours.t, weight = i => state.people === "equal" ? 1 : dist[i][state.people];
    const all = inState(), served = all.filter(d => hours[d.i].some(h => h !== null) && weight(d.i) > 0), left = all.length - served.length, count = Math.max(1, Math.min(10, Math.round(Number(state.count) || 1))), limit = Number(state.hours) || 8;
    if (!served.length) return { title: "No district here has a road to a logistics park", rows: [], columns: [], note: [], map: () => blank(state.state) };
    const w = served.map(d => weight(d.i)), found = findSites(hours, served.map(d => d.i), w, count, state.goal, limit), total = w.reduce((a, b) => a + b, 0);
    const best = (i, set) => set.reduce((a, s) => hours[i][s] !== null && (a < 0 || hours[i][s] < hours[i][a]) ? s : a, -1), everyone = parks.map((_, s) => s);
    const rows = served.map((d, n) => { const s = best(d.i, found.sites); return { id: d.id, i: d.i, n, site: s, name: d.name, under: d.state, find: `${d.name} ${d.state} ${s < 0 ? "" : parks[s].short}`, value: s < 0 ? null : hours[d.i][s] }; });
    const mean = set => served.reduce((sum, d, n) => { const s = best(d.i, set); return sum + w[n] * (s < 0 ? 0 : hours[d.i][s]); }, 0) / total, within = set => 100 * served.reduce((sum, d, n) => { const s = best(d.i, set); return sum + (s >= 0 && hours[d.i][s] <= limit ? w[n] : 0); }, 0) / total;
    const people = { pop26: "residents of 2026", pop11: "residents of 2011", equal: "districts" }[state.people];
    const summary = found.sites.map((s, n) => { const mine = rows.filter(r => r.site === s), part = mine.reduce((sum, r) => sum + w[r.n], 0); return [`<span class="key ${n < 5 ? "k" + n : "other"}"></span> ${button(parks[s].short, "pick", "h:" + parks[s].code, 'class="name"')}`, String(mine.length), number(100 * part / total, 0) + " %", hoursText(part ? mine.reduce((sum, r) => sum + w[r.n] * r.value, 0) / part : null)]; });
    return {
      title: `${found.sites.length} of 20 parks: ${found.sites.map(s => parks[s].short).join(", ")}`, rows,
      basis: { ...D.metrics.basis.drive, title: "Hub sites", method: "Starts with the best single park, adds the next best one by one, then swaps parks while that helps. Such a search finds a good set, not always the best possible one. Of two sets that reach as many, the one with the shorter mean drive is better. Drive times are for a car or van.", denominator: `${served.length} districts, counted by ${people}.` },
      note: [{ html: table(["Park", "Districts", "Share", "Mean drive"], summary) }, `Mean drive ${hoursText(mean(found.sites))}, against ${hoursText(mean(everyone))} if all 20 parks were open. ${number(within(found.sites), 0)} % of the ${people} are within ${number(limit, 1)} h, against ${number(within(everyone), 0)} %.`,
        left ? `${left} districts have no highway to a park or no residents on record, and are left out.` : "", "15 of the 20 points are those of a city, not of the park. Land, cost and capacity are not considered. For your own sites and costs use “Plan a study”."].filter(Boolean),
      columns: [{ label: "District", of: r => r.name, main: true }, { label: "Nearest open park", of: r => r.site < 0 ? null : parks[r.site].short }, { label: "Drive time", of: r => r.value, show: r => hoursText(r.value), num: true }], sort: { column: 2, up: false },
      file: { name: "hub_sites", columns: ["state", "district", "lgd_code", "park", "park_code", "drive_time_hours", "weight", "aim", "sites", "run"], row: r => [dist[r.i].state, dist[r.i].raw, dist[r.i].code, r.site < 0 ? null : parks[r.site].name, r.site < 0 ? null : parks[r.site].code, r.value, w[r.n], state.goal === "time" ? "shortest mean drive time" : `most within ${limit} h`, count, D.meta.stage4_run_id] },
      map: rows => {
        const mine = new Map(rows.map(r => [r.i, found.sites.indexOf(r.site)])), look = n => n < 0 ? "none" : n < 5 ? "k" + n : "other";
        const points = parks.map((p, s) => ({ ...at(p.lon, p.lat), id: "h:" + p.code, look: found.sites.includes(s) ? "k-mmlps" : "k-mmlps closed", letter: found.sites.includes(s) ? "M" : "", shape: found.sites.includes(s) ? "round" : "dot", tip: `<b>${esc(p.name)}</b><br>${found.sites.includes(s) ? "open in this result" : "not chosen"}` }));
        return { colour: i => mine.has(i) ? look(mine.get(i)) : state.state && dist[i].state !== state.state ? "off" : "none", points, names: found.sites.map(s => ({ ...at(parks[s].lon, parks[s].lat), text: parks[s].short })), single: true,
          legend: { title: "Nearest open park", note: found.sites.length > 5 ? "Parks after the fifth are grey." : "", items: found.sites.slice(0, 5).map((s, n) => ({ look: "k" + n, text: parks[s].short, count: rows.filter(r => r.site === s).length })).concat(found.sites.length > 5 ? [{ look: "other", text: found.sites.slice(5).map(s => parks[s].short).join(", "), count: rows.filter(r => found.sites.indexOf(r.site) >= 5).length }] : []) } };
      },
      tip: i => { const r = rows.find(r => r.i === i); return r && r.site >= 0 ? `${parks[r.site].short}, ${hoursText(r.value)}` : "no park"; },
    };
  }

  // ---- sources ----

  function sourcesPage() {
    const m = D.meta, b = D.metrics.basis;
    const gaps = ["Highway routes cover National Highways and selected links, not most state roads. Traffic, gradients and closures are not included.", "Village distances are straight lines. The road is longer.",
      "Cargo terminals: the 2023 list and later official statements. Only 7 of the 45 terminals documented as open have a known point.", "693 railway stations come from a list of 2016; some may be closed.",
      "Most points of logistics parks, container depots, border posts and food depots are those of a city or are unchecked.", `Residents of today's districts are Census counts added up. Where a sub-district was divided after 2011 they are some per cent off, and in ${D.metrics.population_method.filter(m => m === "land_share").length} districts a part is shared out by land.`,
      "Freight costs, CO₂ and port choice are models with illustrative rates. They are not quotes and not observed flows.", "Four districts have no LGD code. Mirpur and Muzaffarabad were not counted in the Census of 2011 and show 0 residents, and so does Nazul, the bed of the Yamuna."];
    return `<h2 id="page-title" tabindex="-1">Sources and limits</h2><p>Data ${esc(m.data_version)}, model run ${esc(m.stage4_run_id)}, highways of ${esc(m.roads_date)}. ${away(m.links.repository, "Project")} · ${away(m.links.manual, "Manual")} · ${away(m.links.assumptions, "Model assumptions")} · ${away(m.links.licence, "Licences")}</p>
      <h3>Known limits</h3><ul>${gaps.map(g => `<li>${esc(g)}</li>`).join("")}</ul><h3>District and site</h3><p>${WHY_DISTRICT}</p>
      <h3>How the figures are made</h3>${Object.values(b).map(x => `<details class="about"><summary>${esc(x.title)}</summary>${basisText(x)}</details>`).join("")}
      <h3>${m.sources.length} datasets</h3><div class="wide">${table(["Dataset", "Provider", "Date", "Licence", "Checked"], m.sources.map(s => [away(s.url, s.name), esc(s.provider), esc(s.date), esc(s.licence), esc(s.quality)]))}</div>`;
  }

  // ---- details ----

  function districtDetail(d) {
    const near = D.metrics.nearest, m = key => metric[key], shape = D.districts?.features[d.i].properties, pinned = state.pins.includes(d.id), density = m("population_density_per_sqkm").v[d.i];
    const drives = Object.entries(NEAREST).map(([f, label]) => { const n = near[f], h = metric[f + "_drive_time_hours"]?.v[d.i]; return [label, missing(n.i[d.i]) ? "none by road" : esc(n.names[n.i[d.i]]), hoursText(h), missing(n.road[d.i]) ? "—" : number(n.road[d.i], 0) + (n.detour.includes(d.i) ? ' <span title="Long detour">⚠</span>' : ""), missing(n.straight[d.i]) ? "—" : number(n.straight[d.i], 0)]; });
    const detour = Object.keys(NEAREST).filter(f => near[f].detour.includes(d.i)).map(f => inline(NEAREST[f]));
    const shares = [["National Highway", "highway"], ["Railway station", "rail"], ["Cargo terminal on the list", "freight_terminal"], ["Port", "port"]].map(([label, k]) => [label, ...["10km", "25km"].map(r => { const v = m(`${k}_village_share_${r}`).v[d.i]; return missing(v) ? "—" : number(v, 0) + " %"; }), missing(m(`${k}_village_median_km`)?.v[d.i]) ? "—" : number(m(`${k}_village_median_km`).v[d.i], 0) + " km"]);
    const choiceNow = D.port_hours && portChoice([D.port_hours.t[d.i]], D.port_hours.ports, { alpha: START.alpha, beta: START.beta, cargo: D.port_hours.ports.map(p => p.cap_mt) })[0];
    const top = choiceNow ? choiceNow.shares.map((s, j) => [s, j]).sort((a, b) => b[0] - a[0]).slice(0, 4) : [];
    const modes = shape && !missing(shape.road_cost) ? [["Road", shape.road_cost, shape.road_co2], ["Rail", shape.rail_cost, shape.rail_co2], ["Freight corridor", shape.dfc_cost, shape.dfc_co2]].filter(x => !missing(x[1])) : [], high = Math.max(...modes.map(x => x[1]));
    const here = D.hubs ? Object.entries(KINDS).map(([k, v]) => [v.label, [...hubs.values()].filter(h => h.kind === k && h.i === d.i)]).filter(([, list]) => list.length) : [];
    const gaps = [shape?.dfc_warning, d.island && "An island district: no highway leads to the mainland, so drive times, freight costs and port choice have no value.", missing(d.code) && "This district has no LGD code yet.", d.pop11 === 0 && (d.state === "Delhi" ? "This district is the bed and the banks of the Yamuna. The Census counts the people there in the districts on both sides, so it has 0 residents in the data." : "The Census of 2011 did not count this district, so it has 0 residents in the data."),
      detour.length && `Long detour to the nearest ${detour.join(", ")}: the road is over three times the straight line. The network may lack a road.`].filter(Boolean);
    return heading(d.name, `District in ${d.state}${missing(d.code) ? "" : `, LGD code ${d.code}`}${d.also.length ? `. Also: ${d.also.join(", ")}` : ""}`)
      + `<p class="actions">${button(pinned ? "Remove from comparison" : "Compare", pinned ? "unpin" : "pin", d.id, !pinned && state.pins.length >= 5 ? "disabled" : "")}${button("Compare freight to the ports", "study", d.id)}</p>`
      + (gaps.length ? `<ul class="gaps">${gaps.map(g => `<li>${esc(g)}</li>`).join("")}</ul>` : "")
      + `<h3>Residents</h3>` + facts([["2011", `${number(d.pop11, 0)}<small>${esc(METHOD[D.metrics.population_method[d.i]] || "")}</small>`], ["2026", `${number(d.pop26, 0)}<small>projected with the growth of the state</small>`], ["Area", `${number(d.area, 0)} km²${missing(density) ? "" : `, ${number(density, 0)} residents per km²`}`], ["Villages on the map", number(d.villages, 0)]])
      + `<h3>Nearest facilities by highway</h3>${table(["Facility", "Nearest", "Drive", "Road km", "Straight km"], drives.map(r => r))}<p class="help">From one representative point of the district, in a car or van. ${away(D.metrics.basis.drive.link, "Method")}</p>`
      + `<h3>Villages near a facility</h3>${table(["Facility", "Within 10 km", "Within 25 km", "Middle village"], shares)}<p class="help">Straight lines from every village. ${away(D.metrics.basis.village.link, "Method")}</p>${API && !(state.mode === "villages" && state.of === d.id) ? `<p>${button("Show the villages on the map", "villages", d.id)}</p>` : ""}`
      + (top.length ? `<h3>Likely ports</h3>${table(["Port", "Share", "Drive"], top.map(([s, j]) => [esc(D.port_hours.ports[j].short), number(s, 0) + " %" + bar(s), hoursText(D.port_hours.t[d.i][j])]))}<p class="help">A gravity model, not observed flows. ${away(D.metrics.basis.gravity.link, "Method")}</p>` : "")
      + (modes.length ? `<h3>Freight cost to ${esc(shape.port_name)}</h3>${table(["Way", "₹ per tonne", "CO₂ per tonne"], modes.map(([label, cost, co2]) => [label, number(cost, 0) + bar(100 * cost / high), number(co2, 0) + " kg"]))}<p class="help">A model with illustrative rates. Rail runs from the nearest cargo terminal on the list, which may not be open. ${away(D.metrics.basis.cost.link, "Method")}</p>` : "")
      + (here.length ? `<h3>Facilities in the district</h3><ul>${here.map(([label, l]) => `<li>${esc(label)}: ${l.slice(0, 12).map(h => button(h.name, "pick", h.id, 'class="name"')).join(", ")}${l.length > 12 ? ` and ${l.length - 12} more` : ""}</li>`).join("")}</ul>` : "")
      + `<h3>District and site</h3><p>${WHY_DISTRICT}</p>`;
  }

  const heading = (title, under) => `<button type="button" class="close" data-do="close" aria-label="Close the details">×</button><h2 id="detail-title" tabindex="-1">${esc(title)}</h2><p class="under">${esc(under)}</p>`;

  function facilityDetail(h) {
    const estate = h.kind === "industrial_estates", d = h.i === undefined ? null : dist[h.i], far = d ? distance(h, d) : null;
    const status = h.kind === "freight_terminals" ? `${esc(h.status_note || h.status)}. ${h.status_source ? away(h.status_source, "Document") : ""}` : h.status ? esc(h.status) + ", as listed in the source" : "not recorded";
    const more = [["Operator", h.operator], ["Kind", h.estate_type || h.node_type || h.facility_type || h.market_type], ["Corridor", h.corridor], ["Area", h.area_sqkm ? number(h.area_sqkm, 2) + " km²" : h.area_acres ? number(h.area_acres, 0) + " acres" : ""], ["Cargo", h.cap_mt ? number(h.cap_mt, 1) + " million tonnes a year, as used in the port model" : ""], ["Goods", h.commodities || h.primary_commodities], ["Note", h.note]].filter(x => x[1]).map(([k, v]) => [k, esc(v)]);
    return heading(h.name, `${KINDS[h.kind].one}${h.i === undefined ? ` in ${h.state}` : ` in ${whereOf(h.i)}`}${h.code ? `, code ${h.code}` : ""}`)
      + `<p class="actions">${["ports", "mmlps"].includes(h.kind) ? button("Show its reach", "reach", h.code) : ""}${API && h.x !== undefined ? button("Route from here", "from", h.id) + button("Route to here", "to", h.id) : ""}${estate && d ? button("Compare freight to the ports", "ask-estate", h.id) : ""}${d ? button("Open the district", "pick", d.id) : ""}</p>`
      + (asking === h.id ? `<div class="trouble" role="alert"><p>The freight comparison starts in a district, not at a point. It would use ${esc(d.name)}, whose representative point is ${number(far, 0)} km from this estate in a straight line. Drive times of the estate itself can differ.</p><p>${button(`Use ${d.name}`, "study", d.id, 'class="main"')} ${button("Cancel", "ask-estate", "")}</p></div>` : "")
      + facts([["Operating status", status], ["Point", `${esc(PRECISION[h.precision] || "")}${h.x === undefined ? "" : `<small>${h.lat.toFixed(4)}° N, ${h.lon.toFixed(4)}° E</small>`}`], ...more, ["Source", h.source ? away(h.source, "Document or page") : "none recorded"]])
      + (estate && D.estates ? estateFacts(h) : "");
  }

  function estateFacts(h) {
    const n = [...hubs.values()].filter(x => x.kind === "industrial_estates").indexOf(h), near = D.estates.nearest, cover = D.estates.terminals;
    const rows = Object.entries(MEASURES).map(([k, v]) => [v.label, esc(near[k].name[n] || ""), missing(near[k].km[n]) ? "unknown" : number(near[k].km[n], 1)]);
    const quick = [["port", "Port"], ["mmlp", "Logistics park"], ["icd", "Inland container depot"]].map(([kind, label]) => { let best = -1; D.estates.facilities.forEach((f, j) => { const v = D.estates.hours[n][j]; if (f[0] === kind && !missing(v) && (best < 0 || v < D.estates.hours[n][best])) best = j; }); return best < 0 ? [label, "none by road", "—"] : [label, esc(D.estates.facilities[best][2]), hoursText(D.estates.hours[n][best])]; });
    return `<h3>Nearest, in a straight line</h3>${table(["To", "Name", "km"], rows)}<p class="help">${cover.open_with_point} of the ${cover.open} terminals documented as open have a known point, so a nearer one may exist. A station nearby does not show that it handles freight.</p><h3>Shortest drive</h3>${table(["To", "Name", "Drive"], quick)}<p class="help">Car or van on National Highways, from the estate's own point. This point is not the truck gate.</p>`;
  }

  function stationDetail(s) {
    return heading(s.name, `Railway station in ${whereOf(s.i)}, code ${s.code}`)
      + `<p class="actions">${API ? button("Route from here", "from", s.id) + button("Route to here", "to", s.id) : ""}${button("Open the district", "pick", dist[s.i].id)}</p>`
      + facts([["Former code", s.former ? esc(s.former) : "none recorded"], ["Freight", "not recorded. Being a station does not show that it handles freight."], ["Point", `${s.old ? "From a list of 2016 that OpenStreetMap does not confirm. The station may be closed." : "OpenStreetMap 2026."}<small>${s.lat.toFixed(4)}° N, ${s.lon.toFixed(4)}° E</small>`], ["Source", away(D.meta.links.sources, "Sources of the project")]]);
  }

  function villageDetail(r) {
    return heading(r.name, `Village in ${[r.sub, whereOf(r.i)].filter(Boolean).join(", ")}${r.code ? `, code ${r.code}` : ""}`)
      + `<p class="actions">${button("Open the district", "pick", dist[r.i].id)}</p>`
      + (r.outside ? `<ul class="gaps"><li>This village lies outside the outlines of today's districts and is counted with the nearest one.</li></ul>` : "")
      + `<h3>Nearest, in a straight line</h3>${table(["To", "Name", "km"], Object.entries(TO).map(([key, to]) => [esc(to.label), esc(nearName(key, r)), number(r.v[`dist_${key}_km`], 1)]))}
      <p class="help">From a point inside the village. The road is longer. The point of a facility can be that of its city, most cargo terminals on the list are only proposed, and a station nearby does not show that it handles freight. ${away(D.metrics.basis.village.link, "Method")}</p>`;
  }

  // ---- drawing the page ----

  /** New content, with the focus and a half-typed name kept in the same field or on the same button. */
  function fill(el, html) {
    const now = el.contains(document.activeElement) ? document.activeElement : null, id = now?.id, typed = now?.type === "text" ? now.value : null, { do: act, arg } = now?.dataset || {};
    el.innerHTML = html;
    const again = id ? $(id) : act && [...el.querySelectorAll("[data-do]")].find(b => b.dataset.do === act && b.dataset.arg === arg);
    if (again) { if (typed !== null) again.value = typed; again.focus({ preventScroll: true }); }
  }

  const waitsForVillages = () => state.mode === "villages" && !!villages && villages.id === state.of && !villages.list && !villages.error;

  function render({ keep = false, list = true } = {}) {
    const page = PAGES[state.mode], free = ["plan", "sources"].includes(state.mode);
    if (D.metrics && D.meta) need(...page.needs(), ...fileOf(state.pick));
    $("troubles").innerHTML = notes.map((n, k) => `<p class="trouble">${esc(n)} ${button("OK", "note", k)}</p>`).join("")
      + Object.entries(failed).map(([name, why]) => `<p class="trouble" role="alert">The ${esc(FILES[name][1])} could not be loaded (${esc(why)}). ${name === "districts" || name === "states" ? "The list still works; the map stays empty. " : ""}${button("Try again", "retry", name)}</p>`).join("");
    const busy = [...Object.keys(loading).map(n => FILES[n][1]), ...(waitsForVillages() ? ["villages of " + resolve(state.of).name] : [])];
    if (busy.length) say(`Loading the ${busy.join(", ")}…`, true); else if ($("status").dataset.busy) say("");
    if (!D.metrics || !D.meta) { if (failed.metrics || failed.meta) $("list-title").textContent = "The figures are not available"; return; }

    document.title = `${MODES[state.mode]} · GISIndia4Logistics atlas`;
    const view = NARROW.matches && state.view === "both" ? "map" : state.view;
    document.body.className = `view-${view} mode-${state.mode}${free ? " free" : ""}${state.pick && !free ? " open" : ""}`;
    for (const b of $("views").children) b.setAttribute("aria-pressed", b.dataset.arg === view);
    const tabsNow = $("modes");
    for (const b of tabsNow.children) {
      const on = b.dataset.arg === state.mode;
      if (on && !b.hasAttribute("aria-current")) tabsNow.scrollLeft = b.offsetLeft - tabsNow.offsetLeft - (tabsNow.clientWidth - b.offsetWidth) / 2;        // on a phone the row is wider than the screen
      if (on) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    }

    model = page.show();
    if (free) {
      $("page").hidden = false;
      if (model.page !== null) fill($("page"), model.page); else if (window.AtlasPlan) window.AtlasPlan.show($("page"));
      $("detail").hidden = true;
      return;
    }
    $("page").hidden = true;
    if (!keep) {
      const search = $("controls").contains(document.activeElement) && openSearch();
      fill($("controls"), page.controls() + `<p>${button("Start again", "reset")}</p>`); connect();
      if (search) $(search)?.dispatchEvent(new Event("input"));          // the list under it was drawn away; the event stays at the field, as nobody typed
    }
    if (list) { renderList(); renderMap(); }
    renderDetail();
    const here = state.mode === "villages" ? state.of : "";              // the map goes to the district whose villages it shows, and back
    if (here !== placed) { placed = here; lookAt(); }
  }

  const connected = new WeakSet();
  /** Search fields that belong to a page. */
  function connect() {
    const box = (id, types, done) => { const el = $(id); if (el && !connected.has(el)) { connected.add(el); combobox(el, types, done); } };
    box("c-add", ["district"], e => pin(e.id));
    const chosen = resolve(state.of), written = chosen ? `${chosen.name}, ${chosen.state}` : "";
    if ($("c-of") && document.activeElement !== $("c-of")) $("c-of").value = written;
    box("c-of", ["district"], e => { go({ of: e.id, pick: "" }); $("c-of").value = `${e.name}, ${e.state}`; });
    for (const [id, key] of [["c-from", "from"], ["c-to", "to"]]) {
      if ($(id) && document.activeElement !== $(id)) $(id).value = resolve(state[key])?.name || "";
      box(id, ["district", "station", "hub"], e => { noRoute(); go({ [key]: e.id }); $(id).value = e.name; });
    }
  }

  /** Each list keeps the order that was chosen for it. */
  const sortKey = () => [state.mode, state.mode === "districts" ? (ofFacilities() ? "facilities" : state.metric) : state.mode === "estates" ? state.measure : ""].join();
  const sortOf = () => { const s = sorts[sortKey()]; return s && model.columns[s.column] ? s : model.sort; };
  /** The rows that have the text typed above the list. */
  const withText = rows => { const words = norm(within); return words ? rows.filter(r => norm(r.find).includes(words)) : [...rows]; };

  function rowsShown() {
    const rows = withText(model.rows), sort = sortOf();
    if (!sort || !model.columns.length) return rows;
    const of = model.columns[sort.column].of, way = sort.up ? 1 : -1;
    return rows.sort((a, b) => { const [x, y] = [of(a), of(b)]; return missing(x) - missing(y) || (typeof x === "string" ? x.localeCompare(y) : x - y) * way || (a.name < b.name ? -1 : 1); });
  }

  function renderList() {
    shown = rowsShown();
    $("list-title").textContent = typeof model.title === "function" ? model.title(shown.length) : model.title;
    $("list-filter").hidden = !!model.html || !model.rows.length;
    $("list-note").innerHTML = (model.note || []).map(n => n.html ? n.html : `<p>${esc(n)}</p>`).join("");
    $("list-take").innerHTML = !API || model.html ? "" : (model.take || []).filter(as => shown.length && shown.length <= TAKE[as].most).map(as => button(`${shown.length === 1 ? "Use it" : `Use these ${shown.length}`} as ${TAKE[as].text}`, "take", as)).join("");
    if (model.html) { fill($("list"), model.html + (model.file ? `<p>${button("Download CSV", "csv")}</p>` : "")); return; }
    if (!shown.length) { $("list").innerHTML = model.rows.length ? `<p class="empty">No row has “${esc(within)}”. ${button("Show all", "all")}</p>` : model.columns.length ? `<p class="empty">Nothing matches these choices.</p>` : ""; return; }
    const sort = sortOf(), arrow = k => sort?.column === k ? (sort.up ? "ascending" : "descending") : "none";
    const head = model.columns.map((c, k) => `<th scope="col" aria-sort="${arrow(k)}"${c.num ? ' class="num"' : ""}><button type="button" data-do="sort" data-arg="${k}">${esc(c.label)}</button></th>`).join("");
    const cell = (r, c) => c.main ? `<th scope="row"><button type="button" class="name" data-do="pick" data-arg="${esc(r.id)}">${esc(r.name)}</button><small>${esc(r.under)}</small></th>` : `<td${c.num ? ' class="num"' : ""}>${c.show ? c.show(r) : esc(c.of(r) ?? "—")}</td>`;
    const most = shown[0].i === undefined ? SHOWN : Infinity;          // the districts are always all there
    $("list").innerHTML = `<table><thead><tr>${head}</tr></thead><tbody>${shown.slice(0, most).map(r => `<tr${r.id === state.pick ? ' class="now"' : ""}>${model.columns.map(c => cell(r, c)).join("")}</tr>`).join("")}</tbody></table>`
      + (shown.length > most ? `<p class="help">The first ${SHOWN} of ${number(shown.length, 0)} rows. The CSV has them all; the text field above narrows the list.</p>` : "");
  }

  let drawing = null;
  function renderMap() {
    drawing = typeof model.map === "function" ? model.map(shown) : model.map;
    if (!drawing) return;
    if (map.ready()) map.colour(drawing.colour);
    map.areas(drawing.areas || []);
    map.lines(drawing.lines || []);
    map.points(drawing.points || [], drawing.names || [], { cluster: !drawing.single });
    $("legend").innerHTML = legendHtml(drawing);           // if its size changes, the map moves aside: see the end of this file
  }

  function legendHtml({ legend, layers = [], points = [] }) {
    const key = item => `<li><span class="key ${item.look}${item.mark ? " mark" : ""}">${item.letter || ""}</span>${esc(item.text)}<span class="count">${missing(item.count) ? "" : number(item.count, 0)}</span></li>`;
    const marks = layers.map(k => `<li><span class="key letter">${KINDS[k].letter || "•"}</span>${esc(KINDS[k].label)}<span class="count">${points.filter(p => p.look.startsWith("k-" + k)).length}</span></li>`).join("");
    return (legend ? `<h3>${esc(legend.title)}</h3><ul>${legend.items.map(key).join("")}</ul>${legend.note ? `<p>${esc(legend.note)}</p>` : ""}` : "") + (marks ? `<ul>${marks}</ul>${points.some(p => p.look.includes("rough")) ? "<p>A dashed ring marks an unchecked or city-level point.</p>" : ""}` : "");
  }

  function renderDetail() {
    const el = $("detail"), p = resolve(state.pick), waiting = !p && fileOf(state.pick).some(name => !D[name] && !failed[name]);
    if (state.pick && !p && !waiting) { notes = [...new Set([...notes, "The chosen place is not in this data."])]; state.pick = ""; document.body.classList.remove("open"); }
    // The thick outline of a district is coarser than its villages, so it is left out where they are drawn.
    map.choose([...(drawing?.chosen || []), ...(p?.type === "district" && !(drawing?.areas?.length && p.id === state.of) ? [p.i] : [])], p?.type === "village" ? [p.d] : []);
    el.hidden = !state.pick;
    if (!state.pick) { el.innerHTML = ""; return; }
    fill(el, p ? (p.type === "district" ? districtDetail(p) : p.type === "station" ? stationDetail(p) : p.type === "village" ? villageDetail(p) : facilityDetail(p)) : heading("Loading…", ""));
    for (const row of $("list").querySelectorAll("tr.now")) row.classList.remove("now");
    $("list").querySelector(`button[data-arg="${CSS.escape(state.pick)}"]`)?.closest("tr")?.classList.add("now");
  }

  // ---- choosing ----

  let back = null;                                           // where the focus goes when the details close
  /** Gives the focus to a row, to the title of the list or page, or to the search where neither is on the screen. */
  const toList = (row, how) => [row, $("page").hidden ? $("list-title") : $("page-title"), $("find")].find(el => el && el.offsetParent !== null)?.focus(how);

  function pick(id, { focus = false, to = null } = {}) {
    const free = ["plan", "sources"].includes(state.mode);
    if (id.startsWith("state:")) { go({ state: id.slice(6), pick: "", ...(free || state.mode === "villages" ? { mode: "districts" } : {}) }); lookAt(); toList(); return; }
    asking = null;
    if (!state.pick) back = document.activeElement?.dataset?.arg || null;
    go({ pick: id, ...(free ? { mode: "districts" } : {}) }, free ? {} : { keep: true, list: false });
    const p = resolve(id);
    if (to) map.to(...to); else if (p?.type === "district") { if (focus) map.at([p.i]); } else if (p && p.x !== undefined && focus) map.to(p.lon, p.lat);
    if (focus) $("detail-title")?.focus();
    $("detail").scrollTop = 0;
  }

  function close() {
    if (!state.pick) return;
    const id = back || state.pick;
    go({ pick: "" }, { keep: true, list: false });
    toList($("list").querySelector(`button[data-arg="${CSS.escape(id)}"]`));
  }

  function pin(id) {
    if (state.pins.includes(id) || state.pins.length >= 5) return;
    go({ pins: [...state.pins, id], ...(state.mode === "compare" ? {} : { mode: "compare", pick: "" }) });
    if (state.mode === "compare") ($("c-add")?.disabled ? $("list-title") : $("c-add"))?.focus();
  }

  // ---- a field that searches places, after the ARIA combobox pattern ----

  const searches = new Set();                                // lists that are open, to be filled again when a file arrives
  let indexes = {};
  function indexFor(types, all) {
    const parts = [entries.districts, entries.hubs, entries.places].filter(Boolean), key = types.join() + parts.length + !!all;
    return indexes[key] ||= searchIndex(parts.flat().filter(e => types.includes(e.type) && (all || !e.nowhere)));
  }

  /** "22.72, 75.86" as a place; null for any other text. Latitude comes first. */
  function pointIn(text) {
    const m = /^\s*(\d{1,2}(?:\.\d+)?)\s*[,;\s]\s*(\d{1,3}(?:\.\d+)?)\s*$/.exec(text), [lat, lon] = m ? [Number(m[1]), Number(m[2])] : [];
    return !m ? null : lat >= 6 && lat <= 38 && lon >= 68 && lon <= 98 ? { type: "point", name: `${lat}, ${lon}`, kind: "Point", where: `${lat}° N, ${lon}° E`, lat, lon } : { wrong: true };
  }

  /** The id of the search field whose list is open. Who draws the field again has to open the list again too. */
  function openSearch() { const el = document.activeElement; return el?.getAttribute("role") === "combobox" && el.getAttribute("aria-expanded") === "true" ? el.id : ""; }

  /** ``all`` also offers places without a known point. They can be looked up, but nothing can be calculated from them. */
  function combobox(input, types, done, all = false) {
    const box = document.createElement("div"), list = document.createElement("ul"), say = document.createElement("p");
    box.className = "options"; box.hidden = true; list.id = input.id + "-options"; list.setAttribute("role", "listbox"); list.setAttribute("aria-label", "Places"); say.setAttribute("role", "status");
    box.append(list, say); input.after(box);
    for (const [k, v] of Object.entries({ role: "combobox", "aria-expanded": "false", "aria-controls": list.id, "aria-autocomplete": "list" })) input.setAttribute(k, v);
    let found = [], now = -1;
    const again = () => { if (input.isConnected && !box.hidden) find(); };
    const open = on => { box.hidden = !on; searches[on ? "add" : "delete"](again); input.setAttribute("aria-expanded", String(on)); if (!on) { now = -1; input.removeAttribute("aria-activedescendant"); } };
    const mark = n => { now = n; [...list.children].forEach((li, k) => li.setAttribute("aria-selected", String(k === n))); if (n < 0) input.removeAttribute("aria-activedescendant"); else { input.setAttribute("aria-activedescendant", list.children[n].id); list.children[n].scrollIntoView({ block: "nearest" }); } };
    const find = () => {
      if (!input.value.trim()) { open(false); return; }
      const point = types.includes("point") ? pointIn(input.value) : null;
      found = point ? (point.wrong ? [] : [{ entry: point, exact: true, why: "" }]) : search(indexFor(types, all), input.value, 14);
      list.innerHTML = found.map((f, n) => `<li role="option" id="${list.id}-${n}" aria-selected="false" data-n="${n}"><b>${esc(f.entry.name)}</b> <span>${esc([f.entry.kind, f.entry.where, f.entry.nowhere ? "point not known" : f.entry.rough ? "approximate point" : "", f.why].filter(Boolean).join(" · "))}</span></li>`).join("");
      const late = types.some(t => t !== "district") ? ["hubs", "places"].filter(name => !entries[name]) : [], wait = !late.length ? "" : late.some(name => failed[name]) ? " Stations and facilities could not be loaded." : " Stations and facilities are still loading.";
      if (late.length && D.metrics && D.meta) need(...late);        // they refer to the list of districts
      say.textContent = point?.wrong ? "This point is not in India. Give the latitude first, then the longitude." : (found.length ? "" : `No place ${all ? "" : "with a known point "}has this name or code.`) + wait;
      open(true); mark(-1);
    };
    const take = f => { input.value = ""; open(false); done(f.entry); };
    input.addEventListener("input", find);
    input.addEventListener("focus", () => { if (input.value.trim() && input.id === "find") find(); });
    input.addEventListener("blur", () => setTimeout(() => open(false), 150));
    input.addEventListener("keydown", e => {
      if (e.key === "Escape") { if (!box.hidden) { e.stopPropagation(); open(false); } return; }
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (box.hidden) find();
        if (found.length && !box.hidden) mark(e.key === "ArrowDown" ? (now + 1) % found.length : (now + found.length - (now < 0 ? 0 : 1)) % found.length);
      } else if (e.key === "Enter") {
        e.preventDefault();
        if (box.hidden) find();
        const exact = found.filter(f => f.exact);
        if (now >= 0) take(found[now]); else if (exact.length === 1) take(exact[0]);
        else if (exact.length > 1) say.textContent = `${exact.length} places have this name. Choose one with the arrow keys.`;
        else if (found.length) say.textContent = "No exact match. Choose a place with the arrow keys.";
      }
    });
    list.addEventListener("mousedown", e => e.preventDefault());
    list.addEventListener("click", e => { const li = e.target.closest("li"); if (li) take(found[+li.dataset.n]); });
  }

  /** A short message over the page. It moves nothing, and goes after some seconds unless it is about something that is going on. */
  let silence = 0;
  function say(text, busy = false) {
    const el = $("status");
    clearTimeout(silence);
    if (el.textContent !== text) el.textContent = text;
    if (busy) el.dataset.busy = "1"; else { delete el.dataset.busy; if (text) silence = setTimeout(() => say(""), 9000); }
  }

  // ---- files to keep ----

  function save(name, text, type) {
    const a = document.createElement("a"), url = URL.createObjectURL(new Blob([text], { type }));
    a.href = url; a.download = name; document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  }

  function saveCsv() {
    const f = model?.file;
    if (!f) return;
    const rows = f.rows || (f.everything ? withText(f.everything) : shown).map(f.row);
    save(`${f.name}${state.state && hasState() ? "_" + norm(state.state).replace(/ /g, "_") : ""}.csv`, csv(f.columns, rows), "text/csv;charset=utf-8");
    say(`Saved ${number(rows.length, 0)} rows.`);
  }

  function print() {
    if (state.mode === "plan") { if (!window.AtlasPlan?.print()) say("There is no result to print yet."); return; }
    if (!model) return;
    if (Object.keys(loading).length || waitsForVillages()) { setTimeout(print, 150); return; }          // the map belongs to the brief
    if (state.mode === "sources") { $("brief").innerHTML = model.page; for (const el of $("brief").querySelectorAll("details")) el.open = true; window.print(); return; }
    const title = $("list-title").textContent, b = model.basis, rows = shown.slice(0, 40), today = new Date().toLocaleDateString("en-IN", { day: "numeric", month: "long", year: "numeric" }), picture = map.picture(), p = resolve(state.pick);
    const body = model.html || (rows.length ? table(model.columns.map(c => c.label), rows.map(r => model.columns.map(c => c.main ? `${esc(r.name)} <small>${esc(r.under)}</small>` : c.show ? c.show(r) : esc(c.of(r) ?? "—")))) + (shown.length > rows.length ? `<p>The first ${rows.length} of ${number(shown.length, 0)} rows. The CSV file has them all.</p>` : "") : "");
    $("brief").innerHTML = `<h1>${esc(title)}</h1><p>${hasState() ? esc(state.state || "All India") + " · " : ""}${norm(within) && model.rows.length ? `Only rows with “${esc(within.trim())}” · ` : ""}Printed on ${esc(today)} · data ${esc(D.meta.data_version)}, highways of ${esc(D.meta.roads_date)}, model run ${esc(D.meta.stage4_run_id)}</p>
      <div class="sheet"><div id="brief-map">${map.ready() ? "" : "<p>The outlines could not be loaded, so this page has no map.</p>"}</div><div class="legend">${legendHtml(drawing)}</div></div><p class="boundary">${$("boundary-note").textContent}</p>
      ${(model.note || []).map(n => n.html ? n.html : `<p>${esc(n)}</p>`).join("")}${body}
      ${p ? `<div class="one">${$("detail").innerHTML}</div>` : ""}<h2>Method</h2>${b ? basisText(b) : (model.method || []).map(t => `<p>${esc(t)}</p>`).join("")}<h2>District and site</h2><p>${WHY_DISTRICT}</p>
      <h2>Limits</h2><p>Highway routes cover National Highways and selected links only. Drive times are for a car or van unless another vehicle is named. Facility points can be approximate, and their operating status is mostly not recorded.</p>
      <h2>Sources</h2><p>GISIndia4Logistics ${esc(D.meta.data_version)}, ${esc(D.meta.links.repository)}. Outlines: Survey of India. Highways and stations: OpenStreetMap contributors (ODbL). The full list with licences: ${esc(D.meta.links.sources)}</p>`;
    for (const el of $("brief").querySelectorAll("button")) if (el.classList.contains("name")) el.replaceWith(...el.childNodes); else el.remove();       // names stay, commands go
    for (const el of $("brief").querySelectorAll("input")) el.replaceWith(el.getAttribute("value") || "");
    for (const el of $("brief").querySelectorAll(".one .help a")) el.remove();
    for (const el of $("brief").querySelectorAll("a[href]")) if (el.parentElement.childNodes.length === 1) el.append(`: ${el.href}`);
    for (const el of $("brief").querySelectorAll("[id]:not(#brief-map)")) el.removeAttribute("id");
    if (map.ready()) $("brief-map").append(picture);
    window.print();
  }

  async function share() {
    const url = location.href.split("#")[0] + "#" + address(), left = Object.keys(cargo).length ? " Your changes to the cargo of the ports are not part of it." : "";
    try { await navigator.clipboard.writeText(url); say("The link is copied. It holds the filters and the chosen places, nothing you typed." + left); }
    catch { say("Copy the address of this page. It holds the filters and the chosen places, nothing you typed." + left); }
  }

  // ---- events ----

  /** The value of a field, undefined for a number out of its limits. Weights go in steps of 0.05 with the arrows, but any other can be typed. */
  function value(el) {
    if (el.type === "checkbox") return el.checked;
    if (el.type !== "number") return el.value;
    const v = el.validity;
    return el.value.trim() === "" || v.badInput || v.rangeUnderflow || v.rangeOverflow || (v.stepMismatch && !el.dataset.weight) ? undefined : Number(el.value);
  }

  const ACTIONS = {
    skip(_, e) { e.preventDefault(); toList(); },       // as a plain link it would change the address, which holds what is chosen
    mode: arg => { noRoute(); asking = null; go({ mode: arg, pick: "" }); if (NARROW.matches) $("main").scrollIntoView(); },
    view: arg => go({ view: arg }, { keep: true }), pick: (arg, e) => pick(arg, { focus: e.detail === 0 || !!e.target.closest("#list, #detail, #list-note") }), close,
    pin, unpin: arg => go({ pins: state.pins.filter(id => id !== arg) }), "drop-metric": arg => { const w = { ...state.weights }; delete w[arg]; go({ weights: w }); }, weights: () => go({ weights: { ...START.weights } }),
    table: arg => go({ table: arg }), reach: arg => go({ mode: "reach", hub: arg, pick: "" }), from: arg => { noRoute(); go({ mode: "reach", from: arg, pick: "" }); }, to: arg => { noRoute(); go({ mode: "reach", to: arg, pick: "" }); }, route: findRoute,
    study: arg => { asking = null; go({ mode: "plan", pick: "" }); window.AtlasPlan?.open("freight", resolve(arg)); },
    take(as) { const said = window.AtlasPlan.take(as, shown.map(r => r.h || dist[r.i]), TAKE[as].most); if (said.done) { go({ mode: "plan", pick: "" }); window.AtlasPlan.open("warehouses"); } say(said.text); },
    "ask-estate": arg => { asking = arg || null; renderDetail(); },
    villages: arg => go({ mode: "villages", of: arg, pick: "" }), "villages-again": () => { villages = null; render(); },
    gravity: () => { cargo = {}; go({ alpha: START.alpha, beta: START.beta, major: false }); }, all: () => { within = ""; $("within").value = ""; render({ keep: true }); },
    sort: arg => { const k = Number(arg), now = sortOf(); sorts[sortKey()] = { column: k, up: now?.column === k ? !now.up : model.columns[k].up ?? !model.columns[k].num }; renderList(); $("list").querySelector(`[data-do="sort"][data-arg="${k}"]`)?.focus(); },
    csv: saveCsv, print, share, reset, retry: arg => { delete failed[arg]; need(arg); render(); }, note: arg => { notes.splice(Number(arg), 1); render({ keep: true, list: false }); },
    "zoom-in": () => map.zoom(0.6), "zoom-out": () => map.zoom(1.6), "zoom-home": () => map.home(),
    theme: () => { const dark = document.documentElement.dataset.theme !== "dark"; setTheme(dark ? "dark" : "light"); try { localStorage.setItem("atlas-theme", dark ? "dark" : "light"); } catch { /* private window */ } },
  };

  document.addEventListener("click", e => {
    const b = e.target.closest("[data-do]");
    if (!b || !ACTIONS[b.dataset.do]) return;
    ACTIONS[b.dataset.do](b.dataset.arg, e);
    if (!b.isConnected && document.activeElement === document.body) toList(null, { preventScroll: true });       // the button is gone: go on from the list
  });
  document.addEventListener("change", e => {
    const el = e.target, d = el.dataset, v = value(el);
    if (v === undefined && (d.set || d.weight || d.cargo)) { el.setAttribute("aria-invalid", "true"); say(`Enter a ${el.step === "1" ? "whole " : ""}number from ${el.min} to ${el.max}.`); return; }
    if (d.set) {
      if (d.set === "measure" && !!MEASURES[v] !== !!MEASURES[state.measure]) state.limit = MEASURES[v] ? 25 : 8;
      if (d.set === "vehicle") noRoute();
      go({ [d.set]: d.set === "reach" ? Number(v) : v });
      if (d.set === "state") lookAt();
    } else if (d.layer) go({ layers: v ? [...state.layers, d.layer] : state.layers.filter(k => k !== d.layer), table: state.table });
    else if (d.weight) go({ weights: { ...state.weights, [d.weight]: v } });
    else if (d.cargo) { const j = Number(d.cargo); if (v === D.port_hours.ports[j].cap_mt) delete cargo[j]; else cargo[j] = v; render(); }
    else if (d.act === "add-metric" && v) go({ weights: { ...state.weights, [v]: metric[v].default_weight } });
    else if (d.slide) go({ [d.slide]: Number(v || el.value) });
  });
  document.addEventListener("input", e => {
    const el = e.target;
    if (el.id === "within") { within = el.value; if (model) { renderList(); renderMap(); } }
    else if (el.dataset.slide) { state[el.dataset.slide] = Number(el.value); $(el.id + "-now").textContent = number(Number(el.value), 2); render({ keep: true }); }
  });
  document.addEventListener("keydown", e => { if (e.key === "Escape" && state.pick) close(); });
  $("controls").addEventListener("toggle", e => { if (e.target.dataset.fold) folds.set(e.target.dataset.fold, e.target.open); }, true);
  window.addEventListener("popstate", () => {
    if (!D.metrics || !D.meta) return;
    const before = state.state;
    follow(location.hash); noRoute(); render();
    if (state.state !== before) lookAt();                    // the map goes back together with the list
  });
  NARROW.addEventListener("change", () => render());

  // ---- start ----

  function setTheme(theme) { document.documentElement.dataset.theme = theme; $("theme").textContent = theme === "dark" ? "Light" : "Dark"; }
  let theme = window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  try { theme = localStorage.getItem("atlas-theme") || theme; } catch { /* private window */ }
  setTheme(theme);

  /** Shows a note beside the pointer, inside the box of a map; without text it goes away. */
  function beside(tip, box, e, html) {
    tip.hidden = !html;
    if (!html) return;
    tip.innerHTML = html;
    const b = box.getBoundingClientRect(), x = e.clientX - b.left, y = e.clientY - b.top;
    tip.style.left = Math.max(6, Math.min(x + 14, b.width - tip.offsetWidth - 6)) + "px";
    tip.style.top = (y + 18 + tip.offsetHeight > b.height ? y - tip.offsetHeight - 10 : y + 18) + "px";
  }

  let covered = 0;                                           // pixels at the left of the map that the legend covers
  const map = window.AtlasMap.create($("map"), {
    inset: () => covered,
    district: i => pick(dist[i].id),
    point: p => { if (p.id) pick(p.id); }, area: a => pick(a.id),
    tip: (t, e) => beside($("tip"), $("map-box"), e, !t || !dist.length ? "" : t.point ? (t.point.items ? `<b>${t.point.items.length} facilities</b><br>Click to look closer` : t.point.tip || "") : t.area ? t.area.tip() : `<b>${esc(dist[t.district].name)}</b><br>${esc(dist[t.district].state)}${model?.tip ? `<br>${esc(model.tip(t.district))}` : ""}`),
  });
  new ResizeObserver(() => { const box = $("legend"), now = box.offsetWidth && getComputedStyle(box).position === "absolute" ? box.offsetWidth + 24 : 0; if (now !== covered) { covered = now; map.refit(); } }).observe($("legend"));
  $("modes").innerHTML = Object.entries(MODES).map(([k, label]) => button(label, "mode", k)).join("");
  combobox($("find"), ["district", "subdistrict", "station", "hub", "state"], e => pick(e.id, { focus: true, to: e.at }), true);

  /** For plan.js. */
  window.Atlas = { API, D, $, esc, number, resolve, nice, combobox, openSearch, button, table, facts, option, call, save, say, beside, districts: () => dist, state: () => state, location: location_, doubtful: p => !!p.precision && !SURE.has(p.precision) };

  need("metrics", "meta");
  render();
})();
