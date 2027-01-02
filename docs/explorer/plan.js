/* "Plan a study": forms for the planning studies. The local server calculates; this page asks and shows the answer.
 * What is entered stays in this page. It never goes into a link, the browser's storage or another server, and it is gone when the page is
 * closed, unless it is saved as a file. */
(function () {
  "use strict";

  const { API, D, $, esc, number, resolve, combobox, openSearch, option, call, save, say, beside, location } = window.Atlas;

  const STUDIES = {
    freight: ["Freight to the ports", "Which port and which way suit the freight of one district, and what would change the answer?"],
    warehouses: ["Warehouse sites", "Which one to three sites of your list reach the most demand within a time limit?"],
    resilience: ["What if", "What does a closed port or road, a new terminal or a new expressway change?"],
    network: ["Own network", "Which plan carries your shipments over your own lanes at the least cost?"],
    saved: ["Open a study", "Open a study that you saved, and ask its question again of today's data."],
  };
  const ANYWHERE = ["district", "subdistrict", "station", "hub", "point"];
  const VEHICLE = { LMV: "Car or van", LCV: "Small truck", "2_AXLE_TRUCK": "Two-axle truck", MAV_20T: "Multi-axle truck, 20 t", "7_AXLE_OVERSIZED": "Oversized, seven axles" };
  const UNITS = { tonnes_per_month: "Tonnes a month", orders_per_month: "Orders a month", customers: "Customers", residents_proxy: "Residents, in place of customers" };
  const CENSUS = "Census 2011";
  const today = () => new Date().toLocaleDateString("en-CA");                          // YYYY-MM-DD in local time

  // ---- what is entered ----

  const nowhere = () => ({ text: "", ref: null });
  const settings = () => ({ rates: {}, note: "", date: today(), feeder: "", km: "", kmNote: "", hours: "" });
  const LISTS = {
    sites: { one: "Site", file: "sites.csv", row: n => ({ id: "S" + n, place: nowhere(), role: "candidate" }) },
    demand: { one: "Place of demand", file: "demand.csv", row: n => ({ id: "C" + n, place: nowhere(), weight: "" }) },
    facilities: { one: "Facility", file: "facilities.csv", row: n => ({ id: "F" + n, place: nowhere() }) },
    records: { one: "Place of demand", file: "records.csv", row: n => ({ id: "C" + n, place: nowhere(), weight: "1", assigned: "" }) },
  };
  const list = (key, rows) => ({ rows: Array.from({ length: rows }, (_, n) => LISTS[key].row(n + 1)), file: null });
  const START = {
    freight: () => ({ origin: nowhere(), tonnes: "", cargo: "general", only: false, ports: [], modes: ["road", "rail", "dfc"], evidence: "screen", objective: "generalised_cost", base: settings(), services: [], cases: [] }),
    warehouses: () => ({ sites: list("sites", 2), demand: list("demand", 3), unit: "tonnes_per_month", vintage: "", count: "1", hours: "4", vehicle: "MAV_20T", locked: [] }),
    resilience: () => ({ from: "", run: null, of: "", facilities: list("facilities", 2), records: list("records", 3), unit: "tonnes_per_month", basis: "model_selected", adaptation: "best_permitted", objective: "transit_time", cost: "none", hours: "", vehicle: "MAV_20T", cargo: "general", cases: [change(1)] }),
    network: () => ({ files: {}, mapping: {}, study: { period: today().slice(0, 7), assessment_date: today(), cost_basis: "quoted", max_new_sites: "1", allow_split: true, require_full_service: true, fixed_budget_inr_month: "", accept_expired_rates: false, accept_assumed_services: false }, checked: null, cases: [], without: [], seconds: "120" }),
    saved: () => ({}),
  };
  /** One "what if", with room for every kind of event. */
  const change = n => ({ name: "Case " + n, type: "facility_closed", facility: "", way: "near", near: nowhere(), radius: "2", a: nowhere(), b: nowhere(), found: null, chosen: [], factor: "0.5", id: "NEW", place: nowhere(), cargo: "general", direction: "both", access: "public", handling: "", onward: false, destination: "", rate: "4.2", note: "", date: today(), road: "Proposed road", line: "", joins: "", speed: "100", toll: "", vehicles: Object.keys(VEHICLE) });
  const CASE = { freight: n => ({ name: "Case " + n, ...settings(), noPorts: [], noModes: [] }), resilience: change, network: n => ({ name: "Case " + n, note: "", changes: [{ what: "close nodes", id: "", field: "", value: "", mode: "" }] }) };

  const forms = Object.fromEntries(Object.entries(START).map(([k, start]) => [k, start()])), results = {}, open = new Set();
  const waiting = {};                                                                     // what went wrong in a form that was not on the screen
  let kind = "freight", options = null, refused = null, problem = null, running = null, unsaved = false, sure = false, roads = null;

  const form = () => forms[kind];
  const at = path => path.split(".").reduce((o, k) => o?.[k], form());
  function put(path, value) { const keys = path.split("."), last = keys.pop(); keys.reduce((o, k) => o[k], form())[last] = value; }

  /** Something to correct, with the field it belongs to. */
  class Wrong extends Error { constructor(path, message) { super(message); this.path = path; } }

  // ---- pieces of a form: every field names the path of its value ----

  const id = path => "p-" + path.replace(/[^\w-]/g, "-");
  const bad = path => problem?.path === path ? ' aria-invalid="true" aria-describedby="plan-problem"' : "";
  const act = (text, name, arg, more = "") => `<button type="button" data-plan="${name}"${arg === undefined ? "" : ` data-arg="${esc(arg)}"`} ${more}>${esc(text)}</button>`;
  const field = (path, label, inner, help) => `<div class="field"><label for="${id(path)}">${esc(label)}</label>${inner}${help ? `<p class="help">${help}</p>` : ""}</div>`;
  const input = (path, more = "", type = "text") => `<input id="${id(path)}" type="${type}" data-f="${path}" value="${esc(at(path))}" autocomplete="off"${bad(path)} ${more}>`;
  const text = (path, label, help, more) => field(path, label, input(path, more), help);
  const date = (path, label, help) => field(path, label, input(path, "", "date"), help);
  const amount = (path, label, help, more = 'min="0"') => field(path, label, input(path, `step="any" ${more}`, "number"), help);
  const select = (path, label, pairs, help, again = false) => field(path, label, `<select id="${id(path)}" data-f="${path}"${again ? " data-again" : ""}${bad(path)}>${pairs.map(([v, t]) => option(v, t, at(path))).join("")}</select>`, help);
  const tick = (path, label, again = false) => `<label class="tick" for="${id(path)}"><input id="${id(path)}" type="checkbox" data-f="${path}"${at(path) ? " checked" : ""}${again ? " data-again" : ""}> ${esc(label)}</label>`;
  const ticks = (path, label, pairs) => `<div class="field" role="group" aria-label="${esc(label)}"><b>${esc(label)}</b><div class="ticks">${pairs.map(([v, t]) => `<label class="tick" for="${id(path + "." + v)}"><input id="${id(path + "." + v)}" type="checkbox" data-f="${path}" data-in="${esc(v)}"${at(path).includes(v) ? " checked" : ""}> ${esc(t)}</label>`).join("")}</div></div>`;
  const placeInput = (path, types, label = "") => `<input id="${id(path)}" type="text" data-place="${path}" data-types="${types.join()}" value="${esc(at(path).text)}" placeholder="${types.length > 1 ? "Name, code, or latitude, longitude" : "Name or LGD code"}" autocomplete="off" spellcheck="false"${label ? ` aria-label="${esc(label)}"` : ""}${bad(path)}>`;
  const place = (path, label, types = ANYWHERE, help) => field(path, label, placeInput(path, types), help);
  const group = (title, inner) => `<fieldset><legend>${esc(title)}</legend>${inner}</fieldset>`;
  const fold = (key, title, inner) => `<details class="about" data-fold="${key}"${open.has(kind + key) ? " open" : ""}><summary>${esc(title)}</summary>${inner}</details>`;
  const row = (...cells) => `<div class="row">${cells.join("")}</div>`;
  const grid = (heads, rows) => `<div class="wide"><table><thead><tr>${heads.map(h => `<th scope="col">${esc(h)}</th>`).join("")}</tr></thead><tbody>${rows.map(r => `<tr>${r.map(c => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
  const chooser = (path, label, accept, many = false, help) => `<div class="field"><label for="${id(path)}">${esc(label)}</label><input id="${id(path)}" type="file" data-file="${path}" accept="${accept}"${many ? " multiple" : ""}${bad(path)}>${help ? `<p class="help">${help}</p>` : ""}</div>`;

  // ---- reading the fields ----

  function amountOf(path, name, { low = 0, above = false, high = Infinity, whole = false } = {}) {
    const given = String(at(path) ?? "").trim(), n = Number(given);
    if (given === "" || !Number.isFinite(n) || (above ? n <= low : n < low) || n > high || (whole && !Number.isInteger(n)))
      throw new Wrong(path, `${name}: enter a ${whole ? "whole " : ""}number ${above ? "above" : "of at least"} ${low}${high < Infinity ? `, and at most ${high}` : ""}.`);
    return n;
  }
  const given = path => String(at(path) ?? "").trim() !== "";
  function textOf(path, name, least = 1) {
    const value = String(at(path) ?? "").trim();
    if (value.length < least) throw new Wrong(path, `${name} is missing.`);
    return value;
  }
  function oneOf(path, name, allowed) {
    const value = textOf(path, name);
    if (!Object.hasOwn(allowed, value)) throw new Wrong(path, `${name} is missing.`);
    return value;
  }
  /** Where a number comes from, with its date, as one sentence. */
  const sourceOf = (path, name) => `${textOf(path + ".note", name, 3)}, ${textOf(path + ".date", "The date of the source")}`;
  function placeOf(path, name) {
    const p = at(path);
    if (p.ref) return p.ref;
    throw new Wrong(path, p.text.trim() ? `${name}: choose the place in the list that opens while you type.` : `${name}: no place is chosen.`);
  }
  function rowsOf(key, make) {
    const l = form()[key], ids = new Set();
    if (l.file) {
      if (!l.file.answer?.ready) throw new Wrong(key + ".file", `${l.file.name}: correct the rows below, or remove the file.`);
      return l.file.answer.records;
    }
    const blank = LISTS[key].row(1).weight, used = l.rows.map((r, n) => [r, n]).filter(([r]) => r.place.text.trim() || r.weight !== blank);   // rows that were never filled in do not count
    if (!used.length) throw new Wrong(key + ".rows.0.place", `${LISTS[key].one}: give at least one.`);
    return used.map(([, n]) => {
      const path = `${key}.rows.${n}`, own = textOf(path + ".id", "The ID of row " + (n + 1));
      if (ids.has(own)) throw new Wrong(path + ".id", `Two rows have the ID “${own}”. Give each its own.`);
      ids.add(own);
      return make(own, path, `Row ${n + 1}`);
    });
  }
  /** Points as "latitude, longitude" on lines of their own, or as GeoJSON; the server wants [longitude, latitude]. */
  function pointsOf(path, name, least) {
    const value = textOf(path, name);
    let points = null;
    if (value.startsWith("{") || value.startsWith("[")) {
      try { const g = JSON.parse(value), shape = g.features?.[0]?.geometry || g.geometry || g; points = Array.isArray(g) ? g : shape.coordinates; } catch { /* said below */ }
    } else points = value.split(/\n|;/).map(line => line.trim()).filter(Boolean).map(line => line.split(/[,\s]+/).map(Number).reverse());
    if (!Array.isArray(points) || points.some(p => !Array.isArray(p) || p.length !== 2 || p.some(v => !Number.isFinite(v)))) throw new Wrong(path, `${name}: give one “latitude, longitude” on each line.`);
    if (points.length < least) throw new Wrong(path, `${name}: give at least ${least} points.`);
    return points;
  }
  function casesOf(make) {
    const names = new Set();
    return form().cases.map((c, n) => {
      const name = textOf(`cases.${n}.name`, "The name of the case");
      if (names.has(name.toLowerCase()) || ["baseline", "optimised"].includes(name.toLowerCase())) throw new Wrong(`cases.${n}.name`, `“${name}” cannot be used twice, and “baseline” is taken. Choose another name.`);
      names.add(name.toLowerCase());
      return { case_id: name, ...make(c, `cases.${n}`) };
    });
  }

  // ---- lists of places, typed or from a file ----

  function editor(key, extra = "") {
    const l = form()[key], spec = LISTS[key];
    if (l.file) return fileBlock(key, l.file);
    const last = (r, path, n) => key === "sites" ? `<select id="${id(path + ".role")}" data-f="${path}.role" aria-label="Role of site ${n + 1}">${[["candidate", "possible"], ["existing", "open today"], ["mandatory", "must open"], ["excluded", "left out"]].map(([v, t]) => option(v, t, r.role)).join("")}</select>`
      : key === "facilities" ? "" : input(path + ".weight", `min="0" step="any" aria-label="Amount in row ${n + 1}" placeholder="Amount"`, "number");
    const rows = l.rows.map((r, n) => { const path = `${key}.rows.${n}`; return `<div class="entry${key === "facilities" ? " short" : ""}" role="group" aria-label="${esc(spec.one)} ${n + 1}">${input(path + ".id", `aria-label="ID of row ${n + 1}"`)}<div class="field">${placeInput(path + ".place", ANYWHERE, `${spec.one} ${n + 1}`)}</div>${last(r, path, n)}${act("×", "drop-row", `${key} ${n}`, `class="small" aria-label="Remove row ${n + 1}"`)}${key === "records" && form().basis !== "model_selected" ? `<div class="under-entry">${input(path + ".assigned", `aria-label="Facility that row ${n + 1} uses today" placeholder="ID of the facility it uses today"`)}</div>` : ""}</div>`; }).join("");
    return `${rows}<p class="actions">${act("Add a row", "row", key)}${extra}</p>${fold(key + "-file", "From a CSV file", chooser(key + ".file", "File", ".csv,text/csv", false, "The rows are checked on this computer. Columns can have other names; you can say below which is which.") + `<p>${act("Save a blank file", "template", spec.file)}</p>`)}`;
  }

  function fileBlock(key, f) {
    const a = f.answer, head = `<p><b>${esc(f.name)}</b> ${act("Remove the file", "drop-file", key, 'class="plain"')}</p>`;
    if (f.error) return head + `<p class="trouble">${esc(f.error)}</p>`;
    if (!a) return head + `<p role="status">Checking the file…</p>`;
    return head + `<p role="status">${a.ready ? "✓ " : ""}${number(a.accepted, 0)} of ${number(a.rows, 0)} rows can be used${a.total_weight === undefined ? "" : `, ${number(a.total_weight, 1)} in total`}.</p>${issues(a.issues)}`
      + fold(key + "-columns", "Which column is which", `<div class="columns">${options.place_columns[key].map(name => column(name, f.mapping, f.header, `${key} ${name}`)).join("")}</div>`);
  }
  const column = (name, mapping, header, arg) => `<label for="${id("map." + arg)}">${esc(name.replace(/_/g, " "))}</label><select id="${id("map." + arg)}" data-column="${esc(arg)}">${option("", header.includes(name) ? name : "not in the file", mapping[name] || "")}${header.filter(h => h !== name).map(h => option(h, h, mapping[name] || "")).join("")}</select>`;
  const issues = all => !all?.length ? "" : `<p>${all.length} to correct:</p>` + grid(["Where", "What", "What to do"], all.slice(0, 20).map(i => [esc([i.file, i.line && "line " + i.line, i.field].filter(Boolean).join(", ")), esc(i.reason), esc(i.remedy)])) + (all.length > 20 ? `<p class="help">The first 20 are shown.</p>` : "");

  /** The names in the header line of a CSV text. */
  function headerOf(content) {
    const names = [];
    let cell = "", quoted = false;
    for (const c of content.replace(/^\ufeff/, "")) {
      if (c === '"') quoted = !quoted;
      else if (c === "," && !quoted) { names.push(cell.trim()); cell = ""; }
      else if ((c === "\n" || c === "\r") && !quoted) break;
      else cell += c;
    }
    return [...names, cell.trim()].filter(Boolean);
  }

  async function checkPlaces(key) {
    const f = form()[key].file, mine = form();
    delete f.error; delete f.answer; draw();
    try { f.answer = await call("places-" + key, "/planning/places/preview", { kind: key, content: f.content, mapping: Object.fromEntries(Object.entries(f.mapping).filter(([, v]) => v)) }); }
    catch (error) { if (error.name === "AbortError") return; f.error = error.message; }
    if (f.answer && !f.answer.ready) open.add(kind + key + "-columns");
    if (form() === mine) draw();
  }

  // ---- rates and cases ----

  /** Settings of a freight comparison: rates that were changed, the truck leg and the time limit. In a case, blank means "as in the first calculation". */
  function settingsFields(path, first) {
    const s = at(path), left = options.rates.filter(r => !(r.name in s.rates));
    const rows = options.rates.filter(r => r.name in s.rates).map(r => `<div class="rate"><label for="${id(`${path}.rates.${r.name}`)}">${esc(r.label)}<small>normally ${number(r.default, 2)}</small></label>${input(`${path}.rates.${r.name}`, 'min="0" step="any"', "number")}${act("×", "drop-rate", `${path} ${r.name}`, `class="small" aria-label="Keep the normal ${esc(r.label)}"`)}</div>`).join("");
    return `<div class="field"><label for="${id(path + ".add")}">Change a rate or a speed</label><select id="${id(path + ".add")}" data-rate="${path}"><option value="">Choose…</option>${left.map(r => option(r.name, `${r.label} (${number(r.default, 2)})`)).join("")}</select></div>${rows}`
      + (rows ? row(text(path + ".note", "Where the new value comes from"), date(path + ".date", "Date of the source")) : "")
      + select(path + ".feeder", "Truck leg to the rail terminal", [["", first ? "as published: at most 100 km are priced" : "as in the first calculation"], ["published", "at most 100 km are priced"], ["listed_distance", "the full listed distance is priced"], ["user_distance", "my own distance"]].filter(([v]) => !first || v !== "published"), "", true)
      + (s.feeder === "user_distance" ? row(amount(path + ".km", "Kilometres"), text(path + ".kmNote", "How you know it")) : "")
      + amount(path + ".hours", "At most this many hours on the way", first ? "Leave it empty for no limit." : "Leave it empty to keep the limit of the first calculation.");
  }
  function settingsOf(path) {
    const s = at(path), names = Object.keys(s.rates), out = {};
    if (names.length) {
      out.custom_parameters = Object.fromEntries(names.map(name => { const r = options.rates.find(x => x.name === name); return [name, amountOf(`${path}.rates.${name}`, r.label, { above: r.above_zero })]; }));
      out.rate_note = sourceOf(path, "Where the new value comes from");
    }
    if (s.feeder) out.feeder_policy = s.feeder;
    if (s.feeder === "user_distance") { out.feeder_km = amountOf(path + ".km", "Kilometres of the truck leg", { high: 3000 }); out.feeder_note = textOf(path + ".kmNote", "How you know the distance", 3); }
    if (given(path + ".hours")) out.max_transit_hours = amountOf(path + ".hours", "Hours on the way", { above: true, high: 2000 });
    return out;
  }

  const caseBlock = (intro, fields) => group("Cases to compare", `<p class="help">${intro}</p>` + form().cases.map((c, n) => `<div class="case" role="group" aria-label="${esc(c.name || "Case " + (n + 1))}"><div class="case-head">${text(`cases.${n}.name`, "Name of the case")}${act("Remove", "drop-case", n, `aria-label="Remove ${esc(c.name || "case " + (n + 1))}"`)}</div>${fields(c, `cases.${n}`, n)}</div>`).join("")
    + (form().cases.length < options.limits.scenarios ? `<p>${act("Add a case", "case")}</p>` : `<p class="help">Five cases are the most.</p>`));

  // ---- what if: the kinds of event ----

  const EVENTS = {
    facility_closed: {
      label: "A port, warehouse or terminal closes",
      fields: (c, p) => { const known = facilitiesNow(); return known.length ? select(p + ".facility", "Which one", [["", "Choose…"], ...known]) : `<p class="help">Give the starting point above first; its facilities are then listed here.</p>`; },
      event(c, p) {
        const own = textOf(p + ".facility", "The facility that closes");
        if (!facilitiesNow().some(([known]) => known === own)) throw new Wrong(p + ".facility", `“${own}” is no longer one of the facilities above. Choose again which one closes.`);
        return { facility_id: own };
      },
    },
    road_closed: { label: "A road closes", fields: roadFields, event: roadEvent },
    road_slowed: {
      label: "A road becomes slower", fields: (c, p, n) => amount(p + ".factor", "Speed that is left, as a part of today's", "0.5 means half the speed.", 'min="0.01" max="0.99"') + roadFields(c, p, n),
      event: (c, p) => ({ ...roadEvent(c, p), speed_factor: amountOf(p + ".factor", "The speed that is left", { above: true, high: 0.999 }) }),
    },
    terminal_opened: {
      label: "A freight terminal opens",
      fields: (c, p) => place(p + ".place", "Where") + row(text(p + ".id", "Its ID"), text(p + ".cargo", "Cargo it handles")) + row(select(p + ".direction", "Work", [["both", "loading and unloading"], ["loading", "loading"], ["unloading", "unloading"]]), select(p + ".access", "Open to", [["public", "everybody"], ["restricted", "some users only"]]))
        + tick(p + ".onward", "I know what happens after the terminal", true) + (c.onward ? row(text(p + ".destination", "Goods go on to"), amount(p + ".rate", "Truck rate, ₹ per tonne and km")) + amount(p + ".handling", "Handling at the terminal, ₹ per tonne", "Leave it empty if you do not know it.") + row(text(p + ".note", "How you know this"), date(p + ".date", "Date")) : `<p class="help">Without this, only distances and drive times are compared, not costs.</p>`),
      event: (c, p) => ({ terminal_id: textOf(p + ".id", "The ID of the terminal"), location: placeOf(p + ".place", "The terminal"), cargo: textOf(p + ".cargo", "The cargo").split(",").map(s => s.trim()).filter(Boolean), direction: c.direction, access: c.access,
        ...(c.onward ? { onward_service: { destination: textOf(p + ".destination", "Where the goods go on to", 2), truck_rate_inr_per_tonne_km: amountOf(p + ".rate", "The truck rate", { above: true, high: 1000 }), note: sourceOf(p, "How you know this") }, ...(given(p + ".handling") ? { handling_inr_per_tonne: amountOf(p + ".handling", "Handling") } : {}) } : {}) }),
    },
    expressway_opened: {
      label: "An expressway opens",
      fields: (c, p) => { const area = (path, label, help) => field(path, label, `<textarea id="${id(path)}" data-f="${path}" rows="4" spellcheck="false"${bad(path)}>${esc(at(path))}</textarea>`, help); return text(p + ".road", "Name") + area(p + ".line", "Its course", "One “latitude, longitude” on each line, in order. GeoJSON of a line also works.") + area(p + ".joins", "Interchanges", "The points where one can get on or off, at least two. The road is joined to the network only there.") + row(amount(p + ".speed", "Speed, km/h", "", 'min="1" max="150"'), amount(p + ".toll", "Toll, ₹ per km", "Empty if unknown.")) + ticks(p + ".vehicles", "Open to", Object.entries(VEHICLE)); },
      event: (c, p) => ({ name: textOf(p + ".road", "The name of the road"), alignment: pointsOf(p + ".line", "The course", 2), interchanges: pointsOf(p + ".joins", "The interchanges", 2), speed_kmh: amountOf(p + ".speed", "The speed", { above: true, high: 150 }), ...(given(p + ".toll") ? { toll_inr_per_km: amountOf(p + ".toll", "The toll", { high: 1000 }) } : {}), ...vehiclesOf(c, p) }),
    },
  };

  function vehiclesOf(c, p) {
    if (!c.vehicles.length) throw new Wrong(`${p}.vehicles.${Object.keys(VEHICLE)[0]}`, "Tick at least one vehicle that may use the road.");
    return c.vehicles.length < Object.keys(VEHICLE).length ? { allowed_vehicles: c.vehicles } : {};
  }
  function roadFields(c, p, n) {
    const found = c.found, near = point => stationNear(point);
    return select(p + ".way", "Find the sections", [["near", "near a place"], ["along", "along the route between two places"]], "", true)
      + (c.way === "near" ? row(place(p + ".near", "Place"), amount(p + ".radius", "Within km", "", 'min="0.1" max="25"')) : row(place(p + ".a", "From"), place(p + ".b", "To")))
      + `<p>${act("List the road sections", "sections", n)} <span role="status">${c.busy ? "Looking… The first time after a start this takes about half a minute." : ""}</span></p>${c.error ? `<p class="trouble">${esc(c.error)}</p>` : ""}`
      + (!found ? "" : !found.sections.length ? `<p>No road of the network is here. Try a larger distance.</p>`
        : `<div class="sections" role="group" aria-label="Road sections">${found.sections.map(s => `<label class="tick" for="${id(p + ".chosen." + s.section_id)}"><input id="${id(p + ".chosen." + s.section_id)}" type="checkbox" data-f="${p}.chosen" data-in="${esc(s.section_id)}" data-road="${n}"${c.chosen.includes(s.section_id) ? " checked" : ""}><span><b>${esc(s.road || "road without a number")}</b>, ${number(s.km, 1)} km<small>${esc(near(s.start))} to ${esc(near(s.end))}</small></span></label>`).join("")}</div>`
        + `<div class="small-map"><svg id="${id(p + ".map")}" class="atlas-map" data-roads="${n}" role="img" aria-label="Map of the listed road sections. The list has the same sections."></svg><p class="boundary">Chosen sections are red. Indicative boundaries.</p></div><p class="help"><span id="${id(p + ".count")}" role="status">${chosenIn(c)}</span>${found.sections_found > found.sections.length ? `. The first ${found.sections.length} of ${found.sections_found} sections are listed` : ""}. ${esc(found.note_on_selection)}</p>`);
  }
  const chosenIn = c => `${c.chosen.length} chosen, ${number(c.found.sections.filter(s => c.chosen.includes(s.section_id)).reduce((sum, s) => sum + s.km, 0), 1)} km`;
  function roadEvent(c, p) {
    if (!c.found || !c.chosen.length) throw new Wrong(p + ".way", "List the road sections and tick at least one.");
    return { graph_fingerprint: c.found.graph_fingerprint, section_ids: c.chosen };
  }
  /** The station nearest to a [latitude, longitude], to say where a road section begins and ends. */
  function stationNear([lat, lon]) {
    let best = null, least = Infinity;
    for (const s of D.places?.stations || []) { const d = (s[5] - lat) ** 2 + (0.92 * (s[4] - lon)) ** 2; if (d < least) { least = d; best = s; } }
    return best ? `near ${best[0]}` : `${lat.toFixed(3)}, ${lon.toFixed(3)}`;
  }
  async function listSections(n) {
    const c = form().cases[n], p = `cases.${n}`, mine = form();
    problem = null;
    try {
      const body = c.way === "near" ? { near: placeOf(p + ".near", "The place"), radius_km: amountOf(p + ".radius", "The distance", { above: true, high: 25 }) } : { origin: placeOf(p + ".a", "From"), destination: placeOf(p + ".b", "To") };
      Object.assign(c, { busy: true, error: "", found: null, chosen: [] }); draw();
      c.found = await call("sections", "/planning/roads/sections", { ...body, limit: 200 });
    } catch (error) {
      if (error instanceof Wrong) return stopAt(error);
      if (error.name !== "AbortError") c.error = error.message;
    }
    c.busy = false;
    if (form() === mine) draw();
  }
  function drawRoads() {
    roads = null;
    for (const svg of document.querySelectorAll("#plan-form [data-roads]")) {
      const c = form().cases[svg.dataset.roads], line = s => ({ geometry: { type: "LineString", coordinates: s.line.map(([lat, lon]) => [lon, lat]) }, look: c.chosen.includes(s.section_id) ? "route" : "found" });
      if (!D.states || !D.districts) continue;
      const map = window.AtlasMap.create(svg, { inset: () => 0, calm: true, district() {}, point() {}, tip() {} });
      map.outlines(D.states, D.districts); map.colour(() => "plain");
      const paint = () => map.lines(c.found.sections.map(line).sort((x, y) => (x.look === "route") - (y.look === "route")));
      paint(); map.around(c.found.sections.map(s => line(s).geometry));
      (roads ||= {})[svg.dataset.roads] = paint;
    }
  }

  // ---- the starting point of a what if ----

  const caseName = (key, result) => ({ baseline: "Today", optimised: result?.cases.find(c => c.case_id === key)?.totals.solver?.status === "optimal" ? "Best plan" : "Plan" }[key] || key.replace(/^open_(\d)$/, (_, n) => `${n} new site${n === "1" ? "" : "s"}`));
  /** A study as it is saved: the question, the answer and the software that gave it. */
  const runOf = r => r.saved || { format: "gisindia4logistics.planning-run", format_version: 1, software_version: r.result.metadata.package_version, saved_at: r.at, request: r.request, result: r.result };
  const startRun = () => { const f = forms.resilience; return f.from === "file" ? f.run : results[f.from] ? runOf(results[f.from]) : null; };
  const casesIn = run => run.result.cases.filter(c => c.status !== "unavailable" && (run.result.operation === "freight" || c.totals.open_site_ids?.length));
  function facilitiesNow() {
    const f = forms.resilience, run = startRun();
    if (run?.result.operation === "freight") return run.result.inputs.port_codes.map(code => [code, options.ports.find(p => p.port_code === code)?.name || code]);
    if (run) { const c = casesIn(run).find(c => c.case_id === f.of) || casesIn(run).at(-1); return (c?.totals.sites || []).map(s => [s.site_id, `${s.site_id}, ${s.place}`]); }
    return f.facilities.file ? (f.facilities.file.answer?.records || []).map(r => [r.facility_id, r.facility_id]) : f.facilities.rows.filter(r => r.place.ref).map(r => [r.id, `${r.id}, ${r.place.text}`]);
  }

  /** The list of a case, after a facility got another name. */
  function relist() { for (const box of document.querySelectorAll('#plan-form select[data-f$=".facility"]')) box.innerHTML = [["", "Choose…"], ...facilitiesNow()].map(([v, t]) => option(v, t, at(box.dataset.f))).join(""); }

  // ---- network cases ----

  const CHANGES = {
    "close nodes": ["Close a warehouse or port", "node"], "close lanes": ["Close a lane", "lane"],
    "set lanes": ["Change one lane", "lane", { unit_cost_inr_tonne: "price, ₹ per tonne", hours: "hours", capacity_tonnes: "capacity, tonnes" }],
    "set warehouses": ["Change one warehouse", "warehouse", { capacity_tonnes: "capacity, tonnes", fixed_inr_month: "fixed cost, ₹ a month", handling_inr_tonne: "handling, ₹ per tonne", handling_hours: "handling hours", status: "status" }],
    "set shipments": ["Change one shipment", "shipment", { max_hours: "time limit, hours" }],
    "set study": ["Change a rule of the study", null, { max_new_sites: "new warehouses at most", allow_split: "a shipment may be split", require_full_service: "everything must be delivered", fixed_budget_inr_month: "budget for fixed costs, ₹ a month" }],
    "scale lanes": ["Multiply all lanes", null, { unit_cost_inr_tonne: "price", hours: "hours", capacity_tonnes: "capacity" }],
    "scale warehouses": ["Multiply all warehouses", null, { capacity_tonnes: "capacity", fixed_inr_month: "fixed cost", handling_inr_tonne: "handling cost" }],
    "scale shipments": ["Multiply all time limits", null, { max_hours: "time limit" }],
  };
  const YES_NO = ["allow_split", "require_full_service"], STATUS = { existing: "open today", candidate: "possible", required_new: "must open", excluded: "left out" };
  function changeFields(c, p) {
    const known = form().checked?.request, ids = { node: (known?.nodes || []).filter(n => ["warehouse", "port"].includes(n.kind)).map(n => n.node_id), lane: (known?.lanes || []).slice(0, 500).map(l => l.lane_id), warehouse: (known?.warehouses || []).map(w => w.node_id), shipment: (known?.shipments || []).slice(0, 500).map(s => s.shipment_id) };
    return text(p + ".note", "Note", "Where a changed price or time comes from.") + c.changes.map((x, k) => {
      const path = `${p}.changes.${k}`, [, of, fields] = CHANGES[x.what], now = fields && (x.field in fields ? x.field : Object.keys(fields)[0]);
      if (fields) x.field = now;
      const value = !fields ? "" : x.what.startsWith("scale") ? amount(path + ".value", "Times", "", 'min="0.01" max="100"') : now === "status" ? select(path + ".value", "New value", [["", "Choose…"], ...Object.entries(STATUS)]) : YES_NO.includes(now) ? select(path + ".value", "New value", [["", "Choose…"], ["yes", "yes"], ["no", "no"]]) : amount(path + ".value", "New value");
      return `<div class="change">${select(path + ".what", "What changes", Object.entries(CHANGES).map(([v, [t]]) => [v, t]), "", true)}${c.changes.length > 1 ? act("×", "drop-change", `${p} ${k}`, 'class="small" aria-label="Remove this change"') : ""}`
        + row(of ? field(path + ".id", "ID", input(path + ".id", `list="${id(path + ".ids")}"`) + `<datalist id="${id(path + ".ids")}">${ids[of].map(v => `<option value="${esc(v)}">`).join("")}</datalist>`) : "", fields ? select(path + ".field", "Of", Object.entries(fields), "", true) : "", value, x.what === "scale lanes" ? select(path + ".mode", "Only for", [["", "every way"], ["road", "road"], ["rail", "rail"], ["dfc", "freight corridor"], ["waterway", "waterway"], ["sea", "sea"], ["air", "air"]]) : "") + `</div>`;
    }).join("") + `<p>${act("Another change in this case", "change", p)}</p>`;
  }
  const changesOf = (c, p) => ({ ...(c.note.trim() ? { note: textOf(p + ".note", "The note", 3) } : {}), changes: c.changes.map((x, k) => {
    const path = `${p}.changes.${k}`, [type, table] = x.what.split(" "), [, of] = CHANGES[x.what], which = of ? { id: textOf(path + ".id", "The ID") } : {};
    if (type === "close") return { type, table, ...which };
    if (type === "scale") return { type, table, field: x.field, factor: amountOf(path + ".value", "The factor", { above: true, high: 100 }), ...(table === "lanes" && x.mode ? { mode: x.mode } : {}) };
    return { type, table, ...which, field: x.field, value: x.field === "status" ? oneOf(path + ".value", "The new status", STATUS) : YES_NO.includes(x.field) ? oneOf(path + ".value", "The new value", { yes: 1, no: 1 }) === "yes" : amountOf(path + ".value", "The new value") };
  }) });

  const FILES = ["nodes.csv", "warehouses.csv", "shipments.csv", "lanes.csv", "paths.csv", "alternatives.csv"];
  /** The files as they are sent: the study settings come from the form, whether or not a study.json was loaded. */
  function networkFiles() {
    const f = forms.network, s = f.study;
    return { ...f.files, "study.json": JSON.stringify({ ...f.loaded, period: textOf("study.period", "The month"), assessment_date: textOf("study.assessment_date", "The date of the assessment"), currency: f.loaded?.currency ?? "INR", cost_basis: s.cost_basis, max_new_sites: amountOf("study.max_new_sites", "New warehouses", { high: 25, whole: true }), allow_split: s.allow_split, require_full_service: s.require_full_service,
      fixed_budget_inr_month: given("study.fixed_budget_inr_month") ? amountOf("study.fixed_budget_inr_month", "The budget") : null, accept_expired_rates: s.accept_expired_rates, accept_assumed_services: s.accept_assumed_services }) };
  }
  async function checkNetwork(complete = false) {
    const f = forms.network, more = complete ? { scenarios: casesOf(changesOf), compare_without_sites: f.without, solver_seconds: amountOf("seconds", "The time for each case", { above: true, high: 3600 }) } : {};
    f.checked = await call("network", "/planning/network/preview", { files: networkFiles(), mapping: f.mapping, ...more });
    return f.checked;
  }
  async function readNetwork(files) {
    const f = forms.network, unknown = [];
    for (const [name, content] of files) {
      const known = name.toLowerCase();
      if (known === "study.json") {
        try { f.loaded = JSON.parse(content.replace(/^\ufeff/, "")); } catch { throw new Wrong("files", "study.json is not valid JSON."); }
        if (typeof f.loaded !== "object" || !f.loaded || Array.isArray(f.loaded)) { f.loaded = undefined; throw new Wrong("files", "study.json must hold the settings of one study, between { and }."); }
        for (const [key, value] of Object.entries(START.network().study)) {
          if (!(key in f.loaded)) continue;
          if (typeof value === "boolean" && typeof f.loaded[key] !== "boolean") throw new Wrong("files", `study.json: ${key} must be true or false, without quotation marks.`);
          f.study[key] = typeof value === "boolean" ? f.loaded[key] : f.loaded[key] === null ? "" : String(f.loaded[key]);
        }
      } else if (FILES.includes(known)) f.files[known] = content; else unknown.push(name);
    }
    if (unknown.length) throw new Wrong("files", `Not a file of a network study: ${unknown.join(", ")}. The names are study.json, ${FILES.join(", ")}.`);
    unsaved = true;
    draw();
    let wrong = null;
    try { await checkNetwork(); } catch (error) { if (error.name === "AbortError") return; wrong = error instanceof Wrong ? error : new Wrong("files", error.message); }
    if (kind === "network") { problem = wrong; draw(); } else waiting.network = wrong;
  }

  // ---- the forms, and the question each one asks ----

  const FORMS = {
    freight: {
      html: f => group("The freight", place("origin", "From the district", ["district"]) + row(amount("tonnes", "Tonnes a month"), text("cargo", "Cargo", "", 'placeholder="general"')))
        + group("The choice", ticks("modes", "Ways", Object.entries({ road: "Road", rail: "Rail", dfc: "Rail on the freight corridor" })) + tick("only", "Only some of the 22 ports", true) + (f.only ? ticks("ports", "Ports", options.ports.map(p => [p.port_code, p.name])) : "")
          + select("objective", "Best means", [["generalised_cost", "lowest cost, with the value of time"], ["transit_time", "shortest time"]]) + select("evidence", "Rail terminals", [["screen", "count all on the list, and mark what to verify"], ["documented", "count only services with documents"]], "Most terminals on the list are only proposed."))
        + fold("base", "Your own rates, truck leg and time limit", settingsFields("base", true))
        + fold("services", "Rail services you confirmed yourself", f.services.map((s, n) => `<div class="case">${row(select(`services.${n}.port`, "Port", options.ports.map(p => [p.port_code, p.name])), select(`services.${n}.mode`, "Way", [["rail", "Rail"], ["dfc", "Freight corridor"]]))}${row(date(`services.${n}.date`, "Confirmed on"), text(`services.${n}.note`, "By whom, and what"))}<p>${act("Remove", "drop-service", n)}</p></div>`).join("") + `<p class="help">They are shown as your assumption, never as public evidence.</p><p>${act("Add a service", "service")}</p>`)
        + caseBlock("Each case changes something and is compared with the settings above: a quote, a closed port, a limit on time.", (c, p) => settingsFields(p, false) + fold(p + "-out", "Leave out ports or ways", ticks(p + ".noModes", "Ways", [["road", "Road"], ["rail", "Rail"], ["dfc", "Freight corridor"]].filter(([way]) => f.modes.includes(way))) + ticks(p + ".noPorts", "Ports", options.ports.filter(x => !f.only || f.ports.includes(x.port_code)).map(x => [x.port_code, x.name])))),
      request(f) {
        if (f.only && !f.ports.length) throw new Wrong("only", "Tick at least one port.");
        if (!f.modes.length) throw new Wrong("modes.road", "Tick at least one way.");
        return { origin: placeOf("origin", "From the district"), tonnes_per_month: amountOf("tonnes", "Tonnes a month", { above: true, high: 1e9 }), cargo: textOf("cargo", "The cargo"), ...(f.only ? { port_codes: f.ports } : {}), modes: f.modes, evidence_policy: f.evidence, objective: f.objective, baseline: settingsOf("base"),
          scenarios: casesOf((c, p) => ({ ...settingsOf(p), exclude_port_codes: c.noPorts.filter(code => !f.only || f.ports.includes(code)), exclude_modes: c.noModes.filter(way => f.modes.includes(way)) })), confirmed_services: f.services.map((s, n) => ({ port_code: s.port, mode: s.mode, confirmed_on: textOf(`services.${n}.date`, "The date"), note: textOf(`services.${n}.note`, "By whom the service was confirmed", 3) })) };
      },
    },

    warehouses: {
      html: f => group("Sites", `<p class="help">Up to ${options.limits.candidates} possible sites and ${options.limits.existing_sites} that are open today. A sub-district stands for a point in its middle. A list of the atlas with at most ${options.limits.candidates} estates, facilities or districts has a button that puts them here.</p>` + editor("sites"))
        + group("Demand", `<p class="help">Up to ${options.limits.demand} places with their amount. A list of districts has a button that puts them here with their residents.</p>` + editor("demand") + row(select("unit", "The amounts are", Object.entries(UNITS), "", true), f.unit === "residents_proxy" ? text("vintage", "Year and source of the residents") : "") + (f.unit === "residents_proxy" ? `<p class="help">The results are then residents within reach, not sales or cargo.</p>` : ""))
        + group("Question", row(select("count", "Open new sites", [["1", "one"], ["2", "one or two"], ["3", "one, two or three"]]), amount("hours", "Reach within hours", "", 'min="0.1" max="48"')) + select("vehicle", "Vehicle", options.vehicle_types.map(v => [v, VEHICLE[v] || v]), "Limits for trucks on single roads are not in the network.")
          + (f.locked.length ? `<p>Only these new sites are looked at: <b>${esc(f.locked.join(", "))}</b> ${act("Search all sites again", "unlock", undefined, 'class="plain"')}</p>` : "") + `<p id="plan-tally" class="help" role="status"></p>`),
      request: f => ({
        sites: rowsOf("sites", (own, p, name) => ({ site_id: own, location: placeOf(p + ".place", name), role: at(p + ".role") })), demand: rowsOf("demand", (own, p, name) => ({ demand_id: own, location: placeOf(p + ".place", name), weight: amountOf(p + ".weight", name + ", amount", { above: true }) })),
        weight_unit: f.unit, ...(f.unit === "residents_proxy" ? { weight_vintage: textOf("vintage", "The year and source of the residents") } : {}), new_site_count: Number(f.count), max_hours: amountOf("hours", "Hours", { above: true, high: 48 }), vehicle_type: f.vehicle, ...(f.locked.length ? { locked_site_ids: f.locked, new_site_count: f.locked.length } : {}),
      }),
    },

    resilience: {
      html(f) {
        const run = startRun(), lists = f.from === "own" || f.from === "districts", mine = ["freight", "warehouses"].filter(k => results[k]).map(k => [k, `the study on this page: ${STUDIES[k][0].toLowerCase()}`]);
        return group("Starting point", select("from", "Start from", [["", "Choose…"], ...mine, ["file", "a study that I saved"], ["own", "my own places and facilities"], ["districts", "all 780 districts"]], "Every case is compared with this.", true)
            + (f.from === "file" ? chooser("run", "Saved freight or warehouse study", ".zip,.json", false, f.run ? `✓ ${esc(STUDIES[f.run.result.operation][0])}, saved ${esc(f.run.saved_at.slice(0, 10))}` : "The ZIP file, or the run.json in it.") : "")
            + (run && casesIn(run).length > 1 ? select("of", "Its case", casesIn(run).map(c => [c.case_id, caseName(c.case_id)]), "", true) : "")
            + (f.from === "districts" ? `<p class="help">Every district counts as one. The result shows which districts gain and which lose.</p>` : ""))
          + (lists ? group("Facilities", `<p class="help">The ports, warehouses or terminals that can be used${f.from === "districts" ? `, ${Math.floor(options.limits.routes / D.metrics.districts.length)} at most for all districts` : ""}. Leave this empty when every case opens a terminal.</p>` + editor("facilities", f.from === "districts" ? "" : act("Add the 22 ports", "ports")))
            + (f.from === "own" ? group("Places of demand", select("basis", "Who uses which facility today", [["model_selected", "take the best one for each place"], ["user_assigned", "as I plan it"], ["observed", "as it is in reality"]], "", true) + editor("records") + select("unit", "The amounts are", Object.entries(UNITS))) : "")
            + group("How to choose", row(select("objective", "Best means", [["transit_time", "shortest time"], ["generalised_cost", "lowest cost"]]), select("cost", "Costs", [["none", "leave them out"], ["road_model", "by road, with the model rates"]])) + row(select("vehicle", "Vehicle", options.vehicle_types.map(v => [v, VEHICLE[v] || v])), amount("hours", "At most this many hours", "Empty for no limit.")) + text("cargo", "Cargo")) : "")
          + (f.from ? group("When something fails", select("adaptation", "Its users", [["best_permitted", "move to the best facility that is left"], ["fixed", "stay without service"]])) + caseBlock("One event for each case.", (c, p, n) => select(p + ".type", "What happens", Object.entries(EVENTS).map(([v, e]) => [v, e.label]), "", true) + EVENTS[c.type].fields(c, p, n)) : "");
      },
      request(f) {
        const run = startRun();
        if (!f.from || (f.from === "file" && !run)) throw new Wrong(f.from ? "run" : "from", "Choose the starting point.");
        if (run && !casesIn(run).length) throw new Wrong("from", "This study has no result to start from. Choose another starting point.");
        if (!f.cases.length) throw new Wrong("from", "Add at least one case.");
        const shared = { adaptation: f.adaptation, scenarios: casesOf((c, p) => ({ event: { type: c.type, ...EVENTS[c.type].event(c, p) } })) };
        if (run) return { baseline_run: run, baseline_run_case_id: casesIn(run).some(c => c.case_id === f.of) ? f.of : (run.result.operation === "freight" ? "baseline" : casesIn(run).at(-1).case_id), ...shared };
        if (f.objective === "generalised_cost" && f.cost === "none") throw new Wrong("cost", "The lowest cost needs costs. Choose the model rates.");
        const none = f.cases.every(c => c.type === "terminal_opened") && !f.facilities.file && !f.facilities.rows.some(r => r.place.text.trim());
        const facilities = none ? [] : rowsOf("facilities", (own, p, name) => ({ facility_id: own, location: placeOf(p + ".place", name) }));
        return { facilities, ...(f.from === "districts" ? { all_districts: true } : { weight_unit: f.unit, allocation_basis: f.basis, records: rowsOf("records", (own, p, name) => ({ record_id: own, location: placeOf(p + ".place", name), weight: amountOf(p + ".weight", name + ", amount", { above: true }), ...(f.basis !== "model_selected" && at(p + ".assigned").trim() ? { assigned_facility_id: at(p + ".assigned").trim() } : {}) })) }),
          objective: f.objective, cost_basis: f.cost, vehicle_type: f.vehicle, cargo: textOf("cargo", "The cargo"), ...(given("hours") ? { max_hours: amountOf("hours", "Hours", { above: true, high: 2000 }) } : {}), ...shared };
      },
    },

    network: {
      html(f) {
        const names = Object.keys(f.files), a = f.checked;
        return group("Your files", chooser("files", "Choose all files of the study together", ".csv,.json", true, "They are read by the server on this computer and are not stored.") + `<p class="actions">${act("Try a made-up example", "example")}</p>` + fold("blank", "Blank files", `<p class="actions">${["study.json", ...FILES].map(n => act(n, "template", "network/" + n)).join("")}</p>`)
            + (names.length ? grid(["File", "Rows", "Can be used"], names.map(n => { const s = a?.files?.[n]; return [esc(n), s ? number(s.rows, 0) : "–", s ? number(s.accepted, 0) : "–"]; })) : "")
            + (a ? `<p role="status">${a.ready ? "✓ The files are complete." : "The files cannot be used yet."} ${number(a.tonnes.accepted || 0, 0)} t can be used${a.tonnes.rejected ? `, ${number(a.tonnes.rejected, 0)} t cannot` : ""}.</p>${issues(a.issues)}${a.notices?.length ? `<p>To look at:</p><ul>${a.notices.slice(0, 10).map(n => `<li>${esc(n.file)}${n.line ? ` line ${n.line}` : ""}: ${esc(n.reason)}. ${esc(n.remedy)}</li>`).join("")}</ul>` : ""}` : "")
            + (names.length ? fold("columns", "Which column is which", names.map(n => { const s = a?.files?.[n], header = headerOf(f.files[n]), known = columnsOf(n); return `<h3>${esc(n)}</h3><div class="columns">${known.map(name => column(name, f.mapping[n] || {}, header, `network/${n} ${name}`)).join("")}</div>`; }).join("")) : ""))
          + group("The study", row(field("study.period", "Month", input("study.period", 'placeholder="YYYY-MM"', "month")), date("study.assessment_date", "Date of the assessment")) + select("study.cost_basis", "The prices are", [["quoted", "quotes and invoices"], ["generalised", "model costs with the value of time"]])
            + row(amount("study.max_new_sites", "New warehouses at most", "", 'min="0" max="25"'), amount("study.fixed_budget_inr_month", "Budget for fixed costs, ₹ a month", "Empty for none.")) + tick("study.allow_split", "A shipment may be split over several paths") + tick("study.require_full_service", "Everything must be delivered")
            + tick("study.accept_expired_rates", "I have looked at the rates that ran out before this date") + tick("study.accept_assumed_services", "I have looked at the lanes whose service is not confirmed"))
          + caseBlock("Each case is solved on its own and compared with today's network and with the best plan.", changeFields)
          + fold("solver", "Compare without a site, and time to search", (a?.request?.warehouses?.length ? ticks("without", "Also find the best plan without", a.request.warehouses.filter(w => w.status === "candidate").map(w => [w.node_id, w.node_id])) : `<p class="help">The warehouses are listed here once the files are complete.</p>`) + amount("seconds", "Seconds for each case at most", "", 'min="1" max="3600"'));
      },
      async request(f) {
        if (!Object.keys(f.files).length) throw new Wrong("files", "Choose the files of the study, or try the example.");
        const a = await checkNetwork(true);
        if (!a.ready) throw new Wrong("files", "Correct the files first. What is wrong is listed below them.");
        return a.request;
      },
    },

    saved: {
      html: () => group("A saved study", chooser("study", "The ZIP file, or the run.json in it", ".zip,.json", false, "The file is read by the server on this computer. The page shows the saved result and what has changed in the data since.")),
    },
  };
  const columnsOf = name => (options.templates.network[name] || "").trim().split(",").filter(Boolean);

  // ---- running a study ----

  /** Asks for a study. The answer comes as lines of JSON: steps, then the result or an error. */
  async function ask(path, body, stop) {
    const answer = await fetch(API + "/planning/" + path, { method: "POST", signal: stop.signal, headers: { "Content-Type": "application/json", Accept: "application/x-ndjson" }, body: JSON.stringify(body) });
    if (!answer.ok) throw new Error((await answer.json().catch(() => null))?.detail?.message || `The local server answered with ${answer.status}.`);
    const reader = answer.body.pipeThrough(new TextDecoderStream()).getReader();
    let rest = [];
    for (;;) {
      const { done, value } = await reader.read();
      if (done) throw new Error("The server stopped before the study was finished. Try again.");
      const lines = value.split("\n");
      for (const end of lines.slice(0, -1)) {
        const line = JSON.parse(rest.join("") + end);
        rest = [];
        if (line.type === "result") return line.result;
        if (line.type === "error") throw new Error(line.detail.message);
        told(line);
      }
      rest.push(lines.at(-1));
    }
  }
  async function pageOf(entry, stop) {
    const answer = await post("export", { kind: "private", format: "page", ...studyOf(entry) }, stop);
    return answer.text();
  }
  /** What the maps of a study show. A freight study has one origin and no map. */
  async function mapsOf(entry, stop) {
    if (entry.result.operation === "freight") return { cases: [] };
    return (await post("export", { kind: "private", format: "map", ...studyOf(entry) }, stop)).json();
  }
  const studyOf = entry => entry.saved ? { run: entry.saved } : { request: entry.request, result: entry.result };
  async function post(path, body, stop) {
    const answer = await fetch(API + "/planning/" + path, { method: "POST", signal: stop?.signal, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!answer.ok) throw new Error((await answer.json().catch(() => null))?.detail?.message || `The local server answered with ${answer.status}.`);
    return answer;
  }

  /** Runs a study. An earlier result stays until the new one is there in full. */
  async function run(make) {
    if (running) { say("Another study is running. Wait for it, or stop it first."); return; }
    const mine = kind, stop = new AbortController();
    problem = null; sure = false;
    running = { kind, stop, stage: "Checking what you entered", done: 0, total: 0, since: Date.now() };
    running.clock = setInterval(() => told({}), 1000);
    draw(); told({});
    if (document.activeElement === document.body) $("plan-progress").firstChild.focus({ preventScroll: true });       // the button that was pressed rests now
    let failure = null, entry = null;
    try { entry = await make(stop); [entry.page, entry.map] = await Promise.all([pageOf(entry, stop), mapsOf(entry, stop)]); entry.on = entry.result.operation === "warehouses" ? entry.map.cases.length - 1 : 0; } catch (error) { failure = error; }
    clearInterval(running.clock);
    running = null;
    if (entry?.page) { results[mine] = entry; if (!entry.saved) unsaved = true; }
    if (failure && !(failure instanceof Wrong)) failure = new Wrong("", failure.name === "AbortError" ? `Stopped. What you entered is still here${results[mine] ? ", and so is the last result" : ""}.` : failure.message);
    if (kind !== mine || !$("plan-form")) {                    // somebody is at work elsewhere: that form is not drawn again under their hands
      if (failure) waiting[mine] = failure;
      for (const b of document.querySelectorAll('#plan-form [data-plan="run"]')) b.disabled = false;
      say(`${STUDIES[mine][0]}: ${failure ? "the study was not finished. Its page says why." : "the result is ready."}`);
      return;
    }
    const focus = document.activeElement, free = !focus || focus === document.body || $("plan-progress").contains(focus);       // nobody is typing
    draw(); drawAnswer(); told({});
    if (failure) stopAt(failure); else if (free) $("plan-title")?.focus(); else say("The result is ready.");
  }
  function told({ stage, done, total }) {
    const el = $("plan-progress");
    if (!running) { if (el) el.innerHTML = ""; return; }
    if (stage) Object.assign(running, { stage, done, total });
    if (!el || running.kind !== kind) { if (el) el.innerHTML = ""; return; }
    if (!el.firstChild) el.innerHTML = `<div class="progress" tabindex="-1"><p role="status"></p><progress aria-label="Progress of the study"></progress><p class="help"></p>${act("Stop", "stop")}</div>`;
    const [say, note] = el.querySelectorAll("p"), bar = el.querySelector("progress"), seconds = Math.round((Date.now() - running.since) / 1000);
    if (say.textContent !== running.stage) say.textContent = running.stage;
    if (running.total > 1) { bar.max = running.total; bar.value = running.done; } else bar.removeAttribute("value");
    note.textContent = `${running.total > 1 ? `${number(running.done, 0)} of ${number(running.total, 0)}, ` : ""}${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")} minutes${seconds > 5 && running.total <= 1 ? ". After a start the server first loads the highway network, which takes about half a minute." : ""}`;
  }
  const PATH = { freight: "freight", warehouses: "warehouses", resilience: "resilience", network: "network" };
  const calculate = () => run(async stop => { const path = PATH[kind], request = await FORMS[kind].request(form()); return { request, result: await ask(path, request, stop), at: new Date().toISOString() }; });       // the tab can change while the files are checked

  // ---- saved studies ----

  /** The text of run.json in an exported ZIP file; null when there is none. */
  async function fromZip(buffer) {
    const view = new DataView(buffer), bytes = new Uint8Array(buffer), read = new TextDecoder();
    let end = bytes.length - 22;
    while (end >= 0 && view.getUint32(end, true) !== 0x06054b50) end--;
    if (end < 0) return null;
    for (let n = view.getUint16(end + 10, true), p = view.getUint32(end + 16, true); n > 0; n--) {
      const name = read.decode(bytes.subarray(p + 46, p + 46 + view.getUint16(p + 28, true)));
      if (name === "run.json" || name.endsWith("/run.json")) {
        const local = view.getUint32(p + 42, true), from = local + 30 + view.getUint16(local + 26, true) + view.getUint16(local + 28, true), data = bytes.subarray(from, from + view.getUint32(p + 20, true));
        return view.getUint16(p + 10, true) === 0 ? read.decode(data) : new Response(new Blob([data]).stream().pipeThrough(new DecompressionStream("deflate-raw"))).text();
      }
      p += 46 + view.getUint16(p + 28, true) + view.getUint16(p + 30, true) + view.getUint16(p + 32, true);
    }
    return null;
  }
  async function readRun(file, path) {
    const buffer = await file.arrayBuffer(), zip = new Uint8Array(buffer.slice(0, 2)).join() === "80,75";
    let saved = null;
    try { saved = JSON.parse((zip ? await fromZip(buffer) : new TextDecoder().decode(buffer)).replace(/^\ufeff/, "")); } catch { /* said below */ }
    const whole = saved?.format === "gisindia4logistics.planning-run" && typeof saved.saved_at === "string" && saved.request && Object.hasOwn(PATH, saved.result?.operation) && saved.result.inputs && Array.isArray(saved.result.cases) && saved.result.cases.every(c => c?.totals);
    if (!whole) throw new Wrong(path, "This is not a saved study. Choose the ZIP file of an export, or the run.json in it.");
    return saved;
  }
  const openStudy = file => running ? stopAt(new Wrong("study", "Another study is running. Wait for it or stop it, and then choose the file again.")) : run(async stop => { const saved = await readRun(file, "study"), told_ = await (await post("open", saved, stop)).json(); return { saved, result: told_.result, request: told_.request, differences: told_.differences }; });

  // ---- drawing ----

  /** Where the focus goes when the last one of its kind was removed: to the button that adds one. */
  const AFTER = { "drop-row": arg => ["row", arg.split(" ")[0]], "drop-file": key => ["row", key], "drop-case": () => ["case"], "drop-service": () => ["service"], "drop-change": arg => ["change", arg.split(" ")[0]], "drop-rate": arg => ["", id(arg.split(" ")[0] + ".add")], unlock: () => ["", id("hours")] };
  function draw() {
    const el = $("plan-form"), before = document.activeElement, now = before?.id, { plan, arg } = before?.dataset || {}, f = form(), search = el?.contains(before) && openSearch();
    if (!el) return;
    if (refused) { el.innerHTML = `<p class="trouble" role="alert">${esc(refused)}</p><p>${act("Try again", "options")}</p>`; return; }
    if (!options) { el.innerHTML = `<p role="status">Asking the local server…</p>`; return; }
    const busy = !!running, end = kind === "saved" ? "" : `<p class="actions">${act("Calculate", "run", undefined, `class="main"${busy ? " disabled" : ""}`)}${act("Clear the form", "clear")}</p>`;
    el.innerHTML = `<p class="lead">${esc(STUDIES[kind][1])}</p>${problem ? `<p id="plan-problem" class="trouble" role="alert" tabindex="-1">${esc(problem.message)}</p>` : ""}${FORMS[kind].html(f)}${end}`;
    for (const box of el.querySelectorAll("[data-place]")) combobox(box, box.dataset.types.split(","), e => choose(box, e));
    drawRoads(); tally();
    const button = (name, of) => [...el.querySelectorAll("[data-plan]")].find(b => b.dataset.plan === name && b.dataset.arg === of), list = AFTER[plan]?.(arg);
    (now ? $(now) : plan ? button(plan, arg) || (list && (button(...list) || $(list[1]))) : null)?.focus({ preventScroll: true });
    if (search) $(search)?.dispatchEvent(new Event("input"));            // a study that ends while a place is typed takes no list away
  }
  function choose(box, entry) {
    const middle = entry.type === "subdistrict", p = entry.type === "point" || middle ? null : resolve(entry.id), path = box.dataset.place;
    const text = middle ? `${entry.name} sub-district, ${entry.where.split(", ")[0]}` : !p ? entry.name : p.type === "district" ? `${p.name}, ${p.state}` : p.type === "station" ? `${p.name} (${p.code})` : p.name;
    put(path, { text, ref: p ? location(p) : middle ? { type: "coordinate", latitude: entry.at[1], longitude: entry.at[0], label: text } : { type: "coordinate", latitude: entry.lat, longitude: entry.lon } });
    if (path.startsWith("facilities.") && p?.kind === "ports") { const own = path.replace(/place$/, "id"); if (/^F\d+$/.test(at(own))) { put(own, p.code); $(id(own)).value = p.code; } }
    box.value = text; unsaved = true; tally();
    if (kind === "resilience" && path.startsWith("facilities.")) draw();
  }
  function stopAt(error) {
    problem = error;
    draw();
    ($(id(error.path)) || $("plan-problem"))?.focus();
    $("plan-problem")?.scrollIntoView({ block: "nearest" });
  }

  /** What a warehouse study would look at, while it is typed. */
  function tally() {
    const el = $("plan-tally");
    if (!el) return;
    const f = form(), sites = f.sites.file ? f.sites.file.answer?.records || [] : f.sites.rows.filter(r => r.place.ref), demand = f.demand.file ? f.demand.file.answer?.records || [] : f.demand.rows.filter(r => r.place.ref && Number(r.weight) > 0);
    const count = role => sites.filter(s => role.includes(s.role)).length, open_ = f.demand.file ? 0 : f.demand.rows.filter(r => (r.place.text.trim() || r.weight) && !(r.place.ref && Number(r.weight) > 0)).length, used = sites.length - count(["excluded"]);
    el.textContent = `${count(["candidate", "mandatory"])} possible and ${count(["existing"])} open sites, ${demand.length} places of demand with ${number(demand.reduce((s, r) => s + Number(r.weight), 0), 1)} ${UNITS[f.unit].split(",")[0].toLowerCase()}, ${number(used * demand.length, 0)} routes.${open_ ? ` ${open_} ${open_ === 1 ? "row is" : "rows are"} not complete.` : ""}`;
  }

  function drawAnswer() {
    const el = $("plan-answer"), r = results[kind];
    if (!el) return;
    if (!r) { el.innerHTML = `<p class="help">The result appears here as a page to read, print and save.</p>`; return; }
    const what = r.result.operation, best = kind === "warehouses" ? r.result.cases.at(-1)?.totals.new_site_ids : null, old = r.differences;
    el.innerHTML = `<h2 id="plan-title" tabindex="-1">Result: ${esc(STUDIES[what][0].toLowerCase())}</h2>`
      + (old ? old.length ? `<div class="trouble"><p>Saved on ${esc(r.saved.saved_at.slice(0, 10))}. These have changed since, so the same question can have another answer today:</p>${grid(["What", "Then", "Now"], old.map(d => [d.what, d.saved, d.now].map(v => esc(v ?? "–"))))}</div>` : `<p>Saved on ${esc(r.saved.saved_at.slice(0, 10))}. Data and software are still the same.</p>` : "")
      + `<p class="actions">${act("Print", "print")}${act("Save everything", "keep")}${act("Save a summary to share", "export", "shared")}${old ? act("Ask again of today's data", "again") : ""}${["freight", "warehouses"].includes(what) ? act("What if…", "whatif") : ""}${best?.length ? act(`Keep ${best.join(" and ")}, try another limit`, "lock") : ""}</p>`
      + (sure ? `<div class="trouble" role="alert"><p>This file holds everything you entered: places, amounts and rates. Keep it where only the right people can read it. The summary to share has none of that.</p><p>${act("Save it", "export", "private", 'class="main"')} ${act("Do not save", "keep-not")}</p></div>` : "") + mapHtml(r) + `<iframe title="Result of the study" sandbox="allow-same-origin allow-modals"></iframe>`;
    shownMap = null; drawMap();
    const frame = el.querySelector("iframe"), fit = () => { const page = frame.contentDocument?.documentElement; if (page) frame.style.height = page.scrollHeight + 6 + "px"; };
    frame.addEventListener("load", () => { fit(); new ResizeObserver(fit).observe(el); });
    frame.srcdoc = r.page;
  }

  // ---- the maps of a result ----

  let shownMap = null;
  const mapHtml = r => !r.map?.cases.length ? "" : `<section id="plan-map" aria-label="Map of the result">${r.map.cases.length > 1 ? `<div class="tabs" role="group" aria-label="Case on the map">${r.map.cases.map((c, n) => act(caseName(c.case_id, r.result), "on-map", n)).join("")}</div>` : ""}
      <div class="result-map"><svg class="atlas-map" role="img"></svg><div class="map-tools">${act("+", "zoom", "0.6", 'aria-label="Closer" title="Closer"')}${act("−", "zoom", "1.6", 'aria-label="Farther" title="Farther"')}${act("⌂", "whole", undefined, 'aria-label="The whole map" title="The whole map"')}</div><div class="tip" hidden></div></div>
      <div class="legend"><ul></ul></div><p class="help"></p></section>`;
  /** One map for all cases of a result: the view stays when another case is chosen, so that two can be compared. */
  function drawMap() {
    const box = $("plan-map"), r = results[kind];
    if (shownMap || !box || !D.states || !D.districts) return;
    const frame = box.querySelector(".result-map"), tip = box.querySelector(".tip");
    shownMap = window.AtlasMap.create(frame.querySelector("svg"), { inset: () => 0, calm: true, district() {}, point() {}, area() {}, tip(t, e) {
      const lines = !t ? [] : t.point ? [t.point.name, ...t.point.about] : [window.Atlas.districts()[t.district].name, window.Atlas.districts()[t.district].state];
      beside(tip, frame, e, lines.map((line, n) => n ? esc(line) : `<b>${esc(line)}</b>`).join("<br>"));
    } });
    shownMap.outlines(D.states, D.districts); shownMap.colour(() => "plain");
    paintMap(); wholeMap();
  }
  const course = points => ({ type: "LineString", coordinates: points.map(([lat, lon]) => [lon, lat]) });
  const crowded = c => c.layers.reduce((n, g) => n + g.spots.length, 0) > 200;                      // then the places are drawn smaller, and only those with a name keep their size
  function wholeMap() { shownMap?.around(results[kind].map.cases.flatMap(c => [course(c.layers.flatMap(g => g.spots.map(s => [s.latitude, s.longitude]))), ...c.lines.map(l => course(l.points))])); }
  function paintMap() {
    const box = $("plan-map"), r = results[kind], c = r.map.cases[r.on], size = crowded(c) ? 0.6 : 1;
    const spots = c.layers.flatMap(g => g.spots.map(s => { const [x, y] = window.AtlasMap.project(s.longitude, s.latitude); return { x, y, shape: g.shape, look: g.tone + (g.hollow ? " hollow" : ""), name: s.name, about: [g.label, ...s.about], text: s.label, size: s.label ? 1 : size }; }));
    shownMap.points(spots, spots.filter(p => p.text));
    shownMap.lines(c.lines.map(l => ({ geometry: course(l.points), look: "flow " + l.tone, width: 1 + 3 * l.share })));
    box.querySelector("svg.atlas-map").setAttribute("aria-label", `Map of the case “${caseName(c.case_id, r.result)}”. The tables have the same places.`);
    box.querySelector(".legend ul").innerHTML = c.layers.map(g => `<li><svg class="key-mark" viewBox="-11 -11 22 22" aria-hidden="true"><g class="point ${g.tone}${g.hollow ? " hollow" : ""}"><path d="${window.AtlasMap.MARKS[g.shape]}"></path></g></svg>${esc(g.label)}<span class="count">${number(g.spots.length, 0)}</span></li>`).join("");
    box.querySelector(".help").textContent = `${c.about}. Point at a place for its figures; the wheel zooms together with Ctrl. ${r.map.boundary_note}`;
    for (const b of box.querySelectorAll(".tabs button")) b.setAttribute("aria-pressed", String(Number(b.dataset.arg) === r.on));
  }

  function show(root) {
    if ($("plan-form")) { drawMap(); return; }                 // the outlines can come later than the result
    if (!API) {
      root.innerHTML = `<h2 id="page-title" tabindex="-1">Plan a study</h2><p>Four studies need the local server, because they calculate routes and read your own files. This page is not connected to one.</p><ul>${Object.values(STUDIES).slice(0, 4).map(([t, d]) => `<li><b>${esc(t)}.</b> ${esc(d)}</li>`).join("")}</ul>
        <p>Install the package, start <code>gisindia4logistics serve --port 8000</code> and open <code>/atlas</code> on that server. In a terminal the same studies run with <code>gisindia4logistics plan</code>. What you enter stays on your computer.</p>`;
      return;
    }
    root.innerHTML = `<h2 id="page-title" tabindex="-1">Plan a study</h2><p>The studies run on this computer. What you enter goes only to the server on it, is never part of a link, and is gone when you close the page unless you save it.</p>
      <div id="plan-tabs" class="tabs" role="group" aria-label="Which study"></div><div class="plan"><div id="plan-form"></div><div><div id="plan-progress"></div><div id="plan-answer"></div></div></div>`;
    turn(kind);
    if (!options && !refused) ask_options();
  }
  async function ask_options() {
    refused = null; draw();
    try { const [a, b] = await Promise.all([call("options", "/planning/options"), call("templates", "/planning/templates")]); options = { ...a, templates: b }; }
    catch (error) { refused = error.message; }
    draw();
  }
  function turn(to) {
    kind = to; problem = waiting[to] || null; sure = false;
    delete waiting[to];
    const tabs = $("plan-tabs");
    if (!tabs) return;
    tabs.innerHTML = Object.entries(STUDIES).map(([k, [label]]) => act(label, "turn", k, `aria-pressed="${k === kind}"`)).join("");
    draw(); drawAnswer(); $("plan-progress").innerHTML = ""; told({});
  }

  // ---- events ----

  const drop = (items, n) => items.splice(Number(n), 1);
  /** One more row or case, with the next number that is not taken. */
  function add(all, make, name) { let n = all.length + 1; while (all.some(x => x[name].trim().toLowerCase() === make(n)[name].toLowerCase())) n++; all.push(make(n)); }
  const ACTIONS = {
    turn(arg) { turn(arg); $("plan-tabs").querySelector(`[data-arg="${arg}"]`)?.focus(); },
    run: () => calculate(), stop: () => running?.stop.abort(), options: ask_options, clear() { forms[kind] = START[kind](); problem = null; draw(); },
    row(key) { const l = form()[key]; add(l.rows, LISTS[key].row, "id"); draw(); $(id(`${key}.rows.${l.rows.length - 1}.place`)).focus(); },
    "drop-row"(arg) { const [key, n] = arg.split(" "); drop(form()[key].rows, n); draw(); },
    ports() { const l = form().facilities; l.rows = [...l.rows.filter(r => r.place.ref && !/^PRT-/.test(r.id)), ...options.ports.map(p => ({ id: p.port_code, place: { text: p.name, ref: { type: "hub", hub_type: "port", code: p.port_code } } }))]; draw(); },
    "drop-file"(key) { form()[key].file = null; draw(); }, case() { const f = form(); add(f.cases, CASE[kind], "name"); draw(); $(id(`cases.${f.cases.length - 1}.name`)).focus(); }, "drop-case"(n) { drop(form().cases, n); draw(); },
    "drop-rate"(arg) { const [path, name] = arg.split(" "); delete at(path).rates[name]; draw(); }, service() { form().services.push({ port: options.ports[0].port_code, mode: "rail", date: today(), note: "" }); draw(); }, "drop-service"(n) { drop(form().services, n); draw(); },
    change(path) { at(path).changes.push({ what: "close lanes", id: "", field: "", value: "", mode: "" }); draw(); }, "drop-change"(arg) { const [path, k] = arg.split(" "); drop(at(path).changes, k); draw(); },
    sections: n => listSections(Number(n)), unlock() { form().locked = []; draw(); },
    template(name) { const [folder, file] = name.includes("/") ? name.split("/") : ["places", name]; save(file, options.templates[folder][file], file.endsWith(".json") ? "application/json" : "text/csv"); },
    example() { forms.network = START.network(); readNetwork(Object.entries(options.templates.network_example)); },
    print() { const w = $("plan-answer").querySelector("iframe").contentWindow; w.focus(); w.print(); }, keep() { sure = true; drawAnswer(); $("plan-answer").querySelector(".trouble .main").focus(); }, "keep-not"() { sure = false; drawAnswer(); },
    async export(way) {
      const r = results[kind];
      try { save(`${r.result.operation}-${r.result.run_id.slice(0, 8)}-${way}.zip`, await (await post("export", { kind: way, format: "zip", ...studyOf(r) })).blob(), "application/zip"); if (way === "private") unsaved = false; say("Saved in the folder for downloads."); }
      catch (error) { if (r === results[kind]) { problem = new Wrong("", error.message); draw(); } else say(error.message); }
      sure = false; drawAnswer();
    },
    again: () => { const r = results[kind]; run(async stop => ({ request: r.request, result: await ask("rerun", r.saved, stop), at: new Date().toISOString() })); },
    whatif() { const r = results[kind], f = forms.resilience; if (kind === "saved") { f.from = "file"; f.run = r.saved || runOf(r); } else f.from = kind; f.of = r.result.operation === "warehouses" ? r.result.cases.at(-1).case_id : "baseline"; turn("resilience"); $(id("cases.0.type"))?.focus(); },
    "on-map"(n) { results[kind].on = Number(n); paintMap(); }, zoom: by => shownMap?.zoom(Number(by)), whole: wholeMap,
    lock() { const f = forms.warehouses; f.locked = results.warehouses.result.cases.at(-1).totals.new_site_ids; draw(); $(id("hours")).focus(); },
  };

  document.addEventListener("click", e => { const b = e.target.closest("[data-plan]"); if (b && ACTIONS[b.dataset.plan]) ACTIONS[b.dataset.plan](b.dataset.arg); });
  document.addEventListener("input", e => {
    const el = e.target, d = el.dataset;
    if (d.place) { put(d.place, { text: el.value, ref: null }); unsaved = true; tally(); }
    else if (d.f && !d.in && el.type !== "checkbox") { put(d.f, el.value); unsaved = true; tally(); }
  });
  document.addEventListener("change", e => {
    const el = e.target, d = el.dataset;
    if (d.in) { const now = at(d.f); put(d.f, el.checked ? [...now, d.in] : now.filter(v => v !== d.in)); if (d.road) { roads?.[d.road]?.(); $(id(`cases.${d.road}.count`)).textContent = chosenIn(form().cases[d.road]); } }
    else if (d.f && el.type === "checkbox") put(d.f, el.checked);
    if (d.rate && el.value) { at(d.rate).rates[el.value] = ""; const path = `${d.rate}.rates.${el.value}`; draw(); $(id(path)).focus(); }
    if (/\.changes\.\d+\.(what|field)$/.test(d.f || "")) at(d.f.replace(/\.\w+$/, "")).value = "";        // the old value was one of another field
    if (d.again !== undefined || (kind === "freight" && ["ports", "modes"].includes(d.f) && form().cases.length)) draw();        // the cases list what the study has
    if (/^facilities\.rows\.\d+\.id$/.test(d.f || "")) relist();
    if (d.column) {
      const [where, name] = d.column.split(" "), [network, file] = where.split("/");
      if (file) { (form().mapping[file] ||= {})[name] = el.value; if (!el.value) delete form().mapping[file][name]; readNetwork([]); } else { form()[network].file.mapping[name] = el.value; checkPlaces(network); }
    }
    if (d.file && el.files.length) readFiles(d.file, [...el.files]).catch(error => stopAt(error instanceof Wrong ? error : new Wrong(d.file, error.message)));
  });
  document.addEventListener("toggle", e => { const key = e.target.dataset?.fold; if (key) open[e.target.open ? "add" : "delete"](kind + key); }, true);
  window.addEventListener("beforeunload", e => { if (unsaved && (Object.keys(results).length || running)) e.preventDefault(); });

  async function readFiles(path, files) {
    problem = null;
    if (path === "study") return openStudy(files[0]);
    if (path === "run") { const saved = await readRun(files[0], path); if (!["freight", "warehouses"].includes(saved.result.operation)) throw new Wrong(path, "Only a freight or warehouse study can be a starting point."); form().run = saved; form().of = ""; draw(); return; }
    if (path === "files") return readNetwork(await Promise.all(files.map(async f => [f.name, await f.text()])));
    const key = path.split(".")[0], content = await files[0].text();
    form()[key].file = { name: files[0].name, content, header: headerOf(content), mapping: {} };
    unsaved = true;
    return checkPlaces(key);
  }

  /** Puts places of a list into the warehouse study. Residents of 2011 are the weight of a district; other amounts are never mixed with them. */
  function take(as, places, most) {
    const f = forms.warehouses, now = f[as], people = as === "demand", keep = now.rows.filter(r => r.place.text.trim() || r.weight), ids = new Set(keep.map(r => r.id)), what = people ? "places of demand" : "possible sites";
    if (now.file) return { done: false, text: `The warehouse study has its ${what} from the file “${now.file.name}”. Remove the file there first. Nothing was added.` };
    const mine = UNITS[f.unit].split(",")[0].toLowerCase() + (f.unit === "residents_proxy" ? ` (${f.vintage.trim() || "no year given"})` : "");
    if (people && keep.length && mine !== `residents (${CENSUS})`)
      return { done: false, text: `The warehouse study has places of demand in ${mine}, and these would be residents (${CENSUS}). The two cannot be added up. Remove the places there first. Nothing was added.` };
    const usable = places.filter(p => (p.type === "district" || p.x !== undefined) && (!people || p.pop11 > 0));
    const fresh = usable.map(p => ({ id: String(p.code || p.name).slice(0, 64), place: { text: p.type === "district" ? `${p.name}, ${p.state}` : p.name, ref: location(p) }, ...(people ? { weight: String(p.pop11) } : { role: "candidate" }) })).filter(r => !ids.has(r.id));
    const rows = [...keep, ...fresh], many = rows.filter(r => r.role !== "existing").length, left = places.length - usable.length, unsure = usable.filter(window.Atlas.doubtful).length;
    if (!fresh.length) return { done: false, text: usable.length ? "They are already in the warehouse study." : "None of them can be used: no point or no residents are known." };
    if (many > most) return { done: false, text: `The warehouse study would then have ${many} ${what}, and ${most} are the most. Nothing was added.` };
    f[as] = { rows, file: null };
    if (people) Object.assign(f, { unit: "residents_proxy", vintage: CENSUS });
    unsaved = true; problem = null;
    return { done: true, text: [`The warehouse study now has ${many} ${people ? "places of demand, with their residents of 2011" : "possible sites"}.`, left ? `${left} left out: no ${people ? "residents" : "point"} known.` : "", !people && unsure ? `${unsure} of the points ${unsure === 1 ? "is" : "are"} unchecked or stand${unsure === 1 ? "s" : ""} for a whole town.` : ""].filter(Boolean).join(" ") };
  }

  /** ``open`` starts a study from a place on another page; ``print`` prints the result, if there is one. */
  window.AtlasPlan = {
    show, take,
    print() { if (results[kind] && $("plan-answer")) ACTIONS.print(); return !!results[kind]; },
    open(study, place_) { if (place_ && study === "freight") forms.freight.origin = { text: `${place_.name}, ${place_.state}`, ref: location(place_) }; if ($("plan-form")) { turn(study); ($(id("tonnes")) || $("plan-tabs").querySelector('[aria-pressed="true"]')).focus(); } else kind = study; },
  };
})();
