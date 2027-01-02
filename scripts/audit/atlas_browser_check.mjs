/* Checks the atlas (docs/explorer) in a real browser: speed, keyboard, narrow screen, contrast, print, links, failures, planning.

     gisindia4logistics serve --port 8000
     node scripts/audit/atlas_browser_check.mjs http://127.0.0.1:8000 [--out FOLDER] [--only keys,print]

   Needs Node 22 or newer and Edge, Chrome or Chromium (ATLAS_BROWSER can hold its path). No packages. The browser runs without a
   window, with a profile of its own that is removed at the end. --out keeps pictures, printed pages and results.json.
   Ends with code 1 if a check fails. What the page calculates is tested in tests/atlas_core.test.js; this is about using it. */
import { spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

const args = process.argv.slice(2), value = name => args.includes(name) ? args[args.indexOf(name) + 1] : null;
const BASE = (args[0] && !args[0].startsWith("--") ? args[0] : "http://127.0.0.1:8000").replace(/\/$/, ""), OUT = value("--out"), ONLY = value("--only")?.split(",");
const q = JSON.stringify, pause = ms => new Promise(r => setTimeout(r, ms));
const MODES = ["districts", "compare", "estates", "villages", "reach", "ports", "sites", "plan", "sources"];

// ---- the browser, over the DevTools protocol ----

async function start() {
  const known = [process.env.ATLAS_BROWSER, "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", "C:/Program Files/Microsoft/Edge/Application/msedge.exe", "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/microsoft-edge", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"].find(f => f && existsSync(f));
  if (!known) throw new Error("No Edge, Chrome or Chromium found. Give its path in ATLAS_BROWSER.");
  const profile = mkdtempSync(path.join(tmpdir(), "atlas-check-")), portFile = path.join(profile, "DevToolsActivePort");
  const child = spawn(known, ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-background-networking", "--disable-sync", "about:blank"], { stdio: "ignore" });
  for (let i = 0; i < 200 && !existsSync(portFile); i++) await pause(100);
  await pause(200);
  const [port, address] = readFileSync(portFile, "utf8").trim().split("\n"), socket = new WebSocket(`ws://127.0.0.1:${port}${address}`);
  await new Promise((ok, no) => { socket.onopen = ok; socket.onerror = () => no(new Error("The browser does not answer.")); });
  let last = 0;
  const waiting = new Map(), listeners = new Set();
  socket.onmessage = message => {
    const data = JSON.parse(message.data);
    if (data.id === undefined) { listeners.forEach(f => f(data)); return; }
    const [ok, no] = waiting.get(data.id) || [() => {}, () => {}];
    waiting.delete(data.id);
    if (data.error) no(new Error(data.error.message)); else ok(data.result);
  };
  const send = (method, params = {}, sessionId) => new Promise((ok, no) => {
    const id = ++last, late = setTimeout(() => { waiting.delete(id); no(new Error(`The browser does not answer to ${method} ${q(params).slice(0, 200)}`)); }, 40000);
    waiting.set(id, [result => { clearTimeout(late); ok(result); }, error => { clearTimeout(late); no(error); }]);
    socket.send(JSON.stringify({ id, method, params, sessionId }));
  });
  async function close() {
    const gone = new Promise(r => child.once("exit", r));
    await Promise.race([send("Browser.close").catch(() => {}), pause(3000)]);
    await Promise.race([gone, pause(5000)]);
    child.kill();
    for (let i = 0; existsSync(profile); i++) {              // the browser can hold a file for a moment after its end
      try { rmSync(profile, { recursive: true, force: true }); } catch (error) { if (i > 30) { console.error(`Please delete ${profile}`); return; } await pause(300); }
    }
  }
  return { send, listeners, profile, close };
}

const KEY = { Enter: 13, Tab: 9, Escape: 27, ArrowDown: 40, " ": 32 };

/** A page in a browser context of its own: nothing is shared with another page, not even the cache. */
async function newPage(browser, { width = 1280, height = 800, mobile = false, dark = false } = {}) {
  const { send } = browser, { browserContextId } = await send("Target.createBrowserContext"), { targetId } = await send("Target.createTarget", { url: "about:blank", browserContextId });
  const { sessionId } = await send("Target.attachToTarget", { targetId, flatten: true }), s = (method, params) => send(method, params, sessionId);
  const log = { requests: [], errors: [] }, downloads = mkdtempSync(path.join(browser.profile, "saved-"));
  const held = [];                                          // [part of an address, what to do with it]
  const listen = ({ sessionId: from, method, params }) => {
    if (from !== sessionId) return;
    if (method === "Network.requestWillBeSent") log.requests.push(params.request.url);
    if (method === "Runtime.exceptionThrown") log.errors.push(params.exceptionDetails.exception?.description || params.exceptionDetails.text);
    if (method === "Runtime.consoleAPICalled" && params.type === "error") log.errors.push(params.args.map(a => a.value ?? a.description).join(" "));
    if (method === "Fetch.requestPaused") {
      const [, what] = held.find(([part]) => params.request.url.includes(part)) || [], id = { requestId: params.requestId };
      if (/^fail/.test(what)) setTimeout(() => s("Fetch.failRequest", { ...id, errorReason: "ConnectionFailed" }).catch(() => {}), Number(what.split(" ")[1]) || 0);
      else if (what === "broken") s("Fetch.fulfillRequest", { ...id, responseCode: 200, body: Buffer.from("{\"type\": \"Feat").toString("base64") });
      else setTimeout(() => s("Fetch.continueRequest", id).catch(() => {}), Number(what) || 0);
    }
  };
  browser.listeners.add(listen);
  await Promise.all(["Page.enable", "Runtime.enable", "Network.enable"].map(m => s(m)));
  await s("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile });
  await s("Emulation.setFocusEmulationEnabled", { enabled: true });
  await s("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: dark ? "dark" : "light" }] });
  await send("Browser.setDownloadBehavior", { behavior: "allow", downloadPath: downloads, browserContextId });
  // Counts calls of print(), and notes when the list of all districts is there.
  await s("Page.addScriptToEvaluateOnNewDocument", { source: `window.print = () => { window.printed = (window.printed || 0) + 1; };
    if (window === top) { const look = () => { if (document.querySelectorAll("#list tbody tr").length >= 780) window.listed = performance.now(); else requestAnimationFrame(look); }; requestAnimationFrame(look); }` });

  const p = {
    log, send: s, downloads,
    async eval(expression) {
      const answer = await s("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true, userGesture: true });
      if (answer.exceptionDetails) throw new Error(answer.exceptionDetails.exception?.description || answer.exceptionDetails.text);
      return answer.result.value;
    },
    async until(expression, most = 15000) {
      for (const from = Date.now(); Date.now() - from < most; await pause(25)) if (await p.eval(`!!(${expression})`).catch(() => false)) return;
      throw new Error(`Not true after ${most / 1000} s: ${expression.slice(0, 160)}`);
    },
    /** Opens the atlas and waits until it has something to show. */
    async open(link = "", ready = `!document.querySelector("#status").dataset.busy && (!/^Loading/.test(document.querySelector("#list-title").innerText) || document.querySelector("#page h2"))`) {
      await s("Page.navigate", { url: "about:blank" });
      await s("Page.navigate", { url: `${BASE}/atlas/${link && "#" + link}` });
      if (ready) await p.until(ready);
      return p;
    },
    text: selector => p.eval(`document.querySelector(${q(selector)})?.innerText`), value: selector => p.eval(`document.querySelector(${q(selector)})?.value`),
    count: selector => p.eval(`document.querySelectorAll(${q(selector)}).length`),
    async key(key, times = 1, shift = false) {
      for (let i = 0; i < times; i++) for (const type of ["keyDown", "keyUp"]) await s("Input.dispatchKeyEvent", { type, key, code: key === " " ? "Space" : key, windowsVirtualKeyCode: KEY[key], modifiers: shift ? 8 : 0, ...(type === "keyDown" && key === "Enter" ? { text: "\r" } : type === "keyDown" && key === " " ? { text: " " } : {}) });
    },
    async type(text) { for (const letter of text) await s("Input.dispatchKeyEvent", { type: "char", text: letter }); },
    async click(selector) {
      const spot = await p.eval(`(async () => { document.querySelector(${q(selector)})?.scrollIntoView({ block: "center" }); await Promise.race([new Promise(r => requestAnimationFrame(() => setTimeout(r))), new Promise(r => setTimeout(r, 200))]);
        const e = document.querySelector(${q(selector)}); if (!e) return null; const b = e.getBoundingClientRect(), x = b.x + b.width / 2, y = b.y + b.height / 2, on = document.elementFromPoint(x, y); return [x, y, !!on && (e.contains(on) || on.contains(e))]; })()`);
      if (!spot) throw new Error("There is no " + selector);
      if (!spot[2]) throw new Error("Something covers " + selector);
      for (const type of ["mousePressed", "mouseReleased"]) await s("Input.dispatchMouseEvent", { type, x: spot[0], y: spot[1], button: "left", clickCount: 1 });
      await pause(60);
    },
    /** A new value for a field, as if chosen or typed. Returns the milliseconds until it is drawn. */
    set: (selector, to) => p.eval(`(async () => { const e = document.querySelector(${q(selector)}); if (!e) throw new Error("There is no " + ${q(selector)}); const from = performance.now();
      if (e.type === "checkbox") e.checked = ${q(to)}; else e.value = ${q(String(to))};
      for (const kind of ["input", "change"]) e.dispatchEvent(new Event(kind, { bubbles: true })); await new Promise(r => requestAnimationFrame(() => setTimeout(r))); return performance.now() - from; })()`),
    /** Types into a field that searches places and takes the first one. */
    async place(selector, words) {
      await p.eval(`(() => { const e = document.querySelector(${q(selector)}); e.scrollIntoView({ block: "center" }); e.focus(); e.select(); })()`);
      await p.type(words); await p.until(`document.querySelector(${q(selector + "-options li[role=option]")})`, 10000); await p.key("ArrowDown"); await p.key("Enter"); await pause(60);
      return p.value(selector);
    },
    /** Presses Tab until an element has the focus. Every stop on the way must show that it has it. */
    async tabTo(selector, most = 80) {
      for (let i = 0; i <= most; i++) {
        const [there, name, seen] = await p.eval(`(() => { const e = document.activeElement, c = getComputedStyle(e); return [e.matches(${q(selector)}), e.tagName + "#" + e.id + "." + e.className, e === document.body || e.tabIndex < 0 || (c.outlineStyle !== "none" && parseFloat(c.outlineWidth) >= 2)]; })()`);
        if (!seen) throw new Error("No sign of the focus on " + name);
        if (there) return i;
        await p.key("Tab");
      }
      throw new Error("The Tab key does not reach " + selector);
    },
    /** Lets requests fail ("fail", or "fail 800" for after 800 ms), answers them with half a file ("broken"), or keeps them waiting for some milliseconds. */
    async hold(part, what) { held.push([part, what]); await s("Network.setCacheDisabled", { cacheDisabled: true }); await s("Fetch.enable", { patterns: [{ urlPattern: "*" }] }); },
    async release() { held.length = 0; await s("Fetch.disable"); await s("Network.setCacheDisabled", { cacheDisabled: false }); },
    async saved(ending, most = 10000) {
      for (const from = Date.now(); Date.now() - from < most; await pause(50)) { const name = readdirSync(downloads).find(f => f.endsWith(ending)); if (name) return path.join(downloads, name); }
      throw new Error("No file was saved: " + ending);
    },
    give: async (selector, file) => { const { root } = await s("DOM.getDocument"), { nodeId } = await s("DOM.querySelector", { nodeId: root.nodeId, selector }); await s("DOM.setFileInputFiles", { nodeId, files: [file] }); },
    async picture(name) { if (OUT) writeFileSync(path.join(OUT, name + ".png"), Buffer.from((await s("Page.captureScreenshot", { format: "png" })).data, "base64")); },
    async pdf(name) { const { data } = await s("Page.printToPDF", { printBackground: true, paperWidth: 8.27, paperHeight: 11.69 }); if (OUT) writeFileSync(path.join(OUT, name + ".pdf"), Buffer.from(data, "base64")); return data.length * 0.75; },
    async close() { browser.listeners.delete(listen); await send("Target.disposeBrowserContext", { browserContextId }).catch(() => {}); },
  };
  return p;
}

// ---- helpers of the checks ----

const legend = p => p.eval(`[...document.querySelectorAll("#legend .count")].map(e => Number(e.textContent.replace(/,/g, ""))).filter(Boolean).reduce((a, b) => a + b, 0)`);
const lines = file => readFileSync(file, "utf8").trim().split("\r\n");
const percentile = (list, share) => [...list].sort((a, b) => a - b)[Math.ceil(share * list.length) - 1];
const RESULT = `document.querySelector("#plan-answer iframe")?.contentDocument`;
/** Runs the study of the open form; returns the text of the result, or the problem. The first one after a start of the server waits for the highway network. */
async function study(p, most = 120000) {
  await p.click(`[data-plan="run"]`);
  await p.until(`!document.querySelector("#plan-progress .progress") && (${RESULT}?.querySelector("h1") || document.querySelector("#plan-problem"))`, most);
  return (await p.text("#plan-problem")) || p.eval(`${RESULT}.body.innerText.replace(/\\s+/g, " ")`);
}
const troublesOf = p => p.text("#troubles");
const press = async (p, name, arg) => { await p.click(`[data-plan="${name}"]${arg === undefined ? "" : `[data-arg="${arg}"]`}`); await pause(80); };
const planning = async (p, which) => { await p.open("show=plan", `document.querySelector("#plan-form .actions")`); if (which !== "freight") { await press(p, "turn", which); await p.until(`document.querySelector("#plan-tabs [data-arg='${which}'][aria-pressed='true']")`); } return p; };

/** Text with too little contrast (WCAG 2.2 AA: 4.5, or 3 for large text), as "what: ratio". */
const CONTRAST = root => `(() => {
  const rgb = c => { const m = c.match(/[\\d.]+/g).map(Number); return m.length < 4 ? [...m, 1] : m; }, light = c => { const [r, g, b] = c.map(v => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  const root = ${root}, view = root.defaultView, bad = new Map(), walk = root.createTreeWalker(root.body, 4);
  while (walk.nextNode()) {
    const el = walk.currentNode.parentElement; if (!walk.currentNode.textContent.trim() || el.closest("svg, script, style, option, [hidden], [aria-hidden=true]") || el.matches(":disabled")) continue;
    const box = el.getBoundingClientRect(), css = view.getComputedStyle(el); if (!box.width || !box.height || css.visibility === "hidden" || css.clipPath !== "none" || box.width <= 1) continue;
    const layers = []; for (let e = el; e; e = e.parentElement) { const c = rgb(view.getComputedStyle(e).backgroundColor); if (c[3] > 0) { layers.push(c); if (c[3] === 1) break; } }
    let back = [255, 255, 255]; for (const c of layers.reverse()) back = back.map((v, k) => v * (1 - c[3]) + c[k] * c[3]);
    const ink = rgb(css.color), front = back.map((v, k) => v * (1 - ink[3]) + ink[k] * ink[3]), [a, b] = [light(front), light(back)].sort((x, y) => y - x), ratio = (a + 0.05) / (b + 0.05), size = parseFloat(css.fontSize), large = size >= 24 || (size >= 18.66 && Number(css.fontWeight) >= 700);
    if (ratio < (large ? 3 : 4.5)) bad.set(el.tagName.toLowerCase() + "." + el.className + " " + JSON.stringify(walk.currentNode.textContent.trim().slice(0, 24)), ratio.toFixed(2));
  }
  return [...bad].map(([k, v]) => k + ": " + v);
})()`;

/** Parts of the page that reach beyond a screen of 360 pixels. */
const WIDE = `[...document.querySelectorAll("#top *, #troubles *, #main *")].filter(e => { const b = e.getBoundingClientRect(); return b.width && b.right > 361 && !e.closest(".wide, #list, #modes, svg, option"); }).map(e => e.tagName + "#" + e.id + "." + e.className + " to " + Math.round(e.getBoundingClientRect().right)).slice(0, 5)`;

/** The map of a result: what it draws, what its legend counts, and what it says about the first place with some mark. */
const DRAWN_CASE = `(() => { const box = document.querySelector("#plan-map"), n = e => Number(e.textContent.replace(/,/g, "")); if (!box) return null;
  return { marks: box.querySelectorAll(".result-map .point").length, counted: [...box.querySelectorAll(".count")].reduce((sum, e) => sum + n(e), 0), lines: box.querySelectorAll(".layer-lines path").length, on: box.querySelector(".tabs [aria-pressed=true]")?.innerText,
    of: Object.fromEntries([...box.querySelectorAll(".legend li")].map(e => [e.innerText.replace(/[\\s\\d,]+$/, ""), n(e.querySelector(".count"))])) }; })()`;
async function pointAt(p, look) {
  const spot = await p.eval(`(async () => { document.querySelector("#plan-map").scrollIntoView({ block: "center" }); await new Promise(r => setTimeout(r, 150)); const e = document.querySelector("#plan-map .result-map .point.${look}"); if (!e) return null; const b = e.getBoundingClientRect(); return [b.x + b.width / 2, b.y + b.height / 2]; })()`);
  if (!spot) throw new Error("No mark on the map is " + look);
  await p.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: spot[0], y: spot[1] }); await pause(80);
  return p.text("#plan-map .tip");
}

const VILLAGES = "&villages=d:Madhya Pradesh~BHOPAL", DRAWN = `document.querySelectorAll(".layer-areas .village").length`;

// ---- the checks ----

const CHECKS = {
  async speed({ page, ok, note }) {
    const opened = [];
    for (let i = 0; i < 20; i++) { const p = await page(); await p.open("", `window.listed`); opened.push(await p.eval("window.listed")); await p.close(); }
    const p = await (await page()).open(), changed = [], states = await p.eval(`[...document.querySelectorAll("#c-state option")].map(o => o.value)`), figures = await p.eval(`[...document.querySelectorAll("#c-metric option")].map(o => o.value)`);
    for (let i = 0; i < 20; i++) changed.push(await (i % 2 ? p.set("#c-metric", figures[(i * 7) % figures.length]) : p.set("#c-state", i % 4 ? "" : states[(i * 5 + 1) % states.length])));
    const [list, filter] = [percentile(opened, 0.95), percentile(changed, 0.95)];
    note(`list of 780 districts: median ${Math.round(percentile(opened, 0.5))} ms, 95th percentile ${Math.round(list)} ms (limit 3,000); change of a filter: median ${Math.round(percentile(changed, 0.5))} ms, 95th percentile ${Math.round(filter)} ms (limit 300); 20 runs each`);
    ok(list <= 3000, `the list takes ${Math.round(list)} ms`); ok(filter <= 300, `a filter takes ${Math.round(filter)} ms`);
    if (!(await p.eval(`!!document.querySelector('meta[name="gis4l-api"]')`))) return;              // the villages come from the server
    const from = Date.now(), other = [], zoom = []; await p.open("show=villages&villages=d:West Bengal~PASCHIM MEDINIPUR", DRAWN); const drawn = Date.now() - from, middle = times => Math.round(percentile(times, 0.5));
    for (let i = 0; i < 10; i++) { other.push(await p.set("#c-near", i % 2 ? "nh" : "icd")); zoom.push(await p.eval(`(async () => { const from = performance.now(); document.querySelector('[data-do="zoom-${i % 2 ? "out" : "in"}"]').click(); await new Promise(r => requestAnimationFrame(() => setTimeout(r))); return performance.now() - from; })()`)); }
    note(`largest district, ${await p.eval(DRAWN)} villages: on the map after ${(drawn / 1000).toFixed(1)} s, another facility in ${middle(other)} ms, a step of the zoom in ${middle(zoom)} ms (medians of 10)`);
    ok(drawn <= 10000, `the largest district takes ${drawn} ms`); ok(middle(other) <= 1000, `another facility takes ${middle(other)} ms`); ok(middle(zoom) <= 300, `a step of the zoom takes ${middle(zoom)} ms`);
  },

  async explore({ page, ok, same, note }) {
    const p = await (await page()).open();
    same(await p.count("#list tbody tr"), 780, "rows of the national list"); same(await p.count(".layer-districts path"), 780, "districts on the map"); same(await legend(p), 780, "districts in the legend");
    await p.picture("districts");
    const figures = await p.eval(`[...document.querySelectorAll("#c-metric option")].map(o => [o.value, o.textContent])`);
    for (const [key, label] of figures) { await p.set("#c-metric", key); ok((await p.text("#list-title")).includes(label), "the title names " + label); same(await legend(p), 780, "districts in the legend of " + label); }
    await p.set("#c-state", "Madhya Pradesh");
    same(await p.count("#list tbody tr"), 55, "districts of Madhya Pradesh"); same(await legend(p), 55, "districts in the legend"); same(await p.count(".layer-districts path:not(.off)"), 55, "coloured districts");
    // Both Bilaspurs, and no choice for the reader.
    await p.open(); await p.eval(`document.querySelector("#find").focus()`); await p.type("Bilaspur"); await pause(100);
    const offered = await p.eval(`[...document.querySelectorAll("#find-options li")].map(e => e.innerText)`);
    ok(["Chhattisgarh", "Himachal Pradesh"].every(s => offered.some(o => /District/.test(o) && o.includes(s))), "both Bilaspurs are offered: " + offered);
    await p.key("Enter");
    ok(/places have this name/.test(await p.text(".options [role=status]")) && !(await p.eval("location.hash")), "an ambiguous name opens nothing");
    await p.eval(`document.querySelector("#find").value = ""`); await p.type("AWB"); await pause(100); await p.key("Enter");
    ok(/CPSN/.test(await p.text("#detail")), "the former station code AWB opens CPSN");
    same(p.log.requests.filter(u => u.includes("/api/")), [], "requests to the server while searching");
    note(`780 districts, ${figures.length} figures, search without a route`);
  },

  async keys({ page, ok, same, note }) {
    const p = await (await page()).open();
    await p.key("Tab"); ok(await p.eval(`document.activeElement.classList.contains("skip")`), "the first stop skips to the list");
    await p.tabTo("#find"); await p.type("Bhopal"); await pause(80); await p.key("ArrowDown"); await p.key("Enter"); await p.until(`document.activeElement.id === "detail-title"`, 3000);
    await p.tabTo(`#detail [data-do="pin"]`); await p.key("Enter"); await p.until(`document.activeElement.id === "c-add"`, 3000);
    await p.type("Indore"); await pause(80); await p.key("ArrowDown"); await p.key("Enter"); await p.until(`document.querySelectorAll("table.compare thead th").length === 2`, 3000);
    await p.picture("compare");
    await p.tabTo(`#list [data-do="csv"]`); await p.key("Enter");
    const file = lines(await p.saved("comparison.csv")), names = file[0].split(",");
    same(file.length, 3, "rows of the comparison file"); ok(names.includes("port_drive_time_hours") && /BHOPAL|INDORE/.test(file[1]), "the file has the figures of both districts");
    await p.tabTo("#find"); await p.type("Mundra Port"); await pause(80); await p.key("ArrowDown"); await p.key("Enter"); await p.until(`document.activeElement.id === "detail-title"`, 3000);
    const facility = await p.text("#detail"); ok(/Operating status/.test(facility) && /Point/.test(facility), "a facility shows its status and how sure its point is");
    await p.key("Escape"); await pause(80); ok(await p.eval(`document.querySelector("#detail").hidden && document.activeElement !== document.body`), "Escape closes the details and the focus stays on the page");
    await p.open("show=estates"); await p.tabTo("#c-limit"); await p.tabTo(`#list-filter [data-do="csv"]`); await p.key("Enter"); same(lines(await p.saved("industrial_estates.csv")).length, 319, "rows of the estates file");
    note("find, compare two, inspect a port, export two files; every stop shows the focus");
  },

  async estates({ page, ok, same, note }) {
    const p = await (await page()).open("show=estates&to=freight_terminal&how=more&limit=25&result=match"), access = await (await fetch(BASE + "/atlas/data/estate_access.json")).json();
    const km = access.nearest.freight_terminal.km, far = km.filter(v => v !== null && v > 25).length, unknown = km.filter(v => v === null).length;
    same(await p.count("#list tbody tr"), far, "estates farther than 25 km"); same(await legend(p), km.length, "matches, others and unknown together");
    const words = await p.text("#list-note"); ok(words.includes(`${far} match, ${km.length - far - unknown} do not, ${unknown} unknown`), "the counts are in words: " + words); await p.picture("estates");
    await p.click(`#list-filter [data-do="csv"]`); const file = lines(await p.saved("industrial_estates.csv"));
    same(file.length, km.length + 1, "the file has all estates, also the others and the unknown"); ok(/limits_of_the_data/.test(file[0]) && /source/.test(file[0]), "the file names its limits and sources");
    await p.set("#c-measure", "PRT-015"); await p.set("#c-vehicle", "MAV_20T"); await p.set("#c-show", "all"); ok(/multi-axle/i.test(await p.text("#list-note")), "a drive time names its vehicle");
    note(`${far} of ${km.length} estates are more than 25 km from a listed cargo terminal`);
  },

  async links({ page, ok, same, note }) {
    const a = await (await page()).open("show=ports&state=Gujarat"), title = await a.text("#list-title");
    await a.eval(`document.querySelector("details:has(.cargo)").open = true`); await a.set("#g-0", "77.7"); await a.set("#within", "my private words"); await a.set("#c-beta", "2"); await a.eval(`document.querySelector('[data-do="share"]').click()`);
    const link = await a.eval("location.hash");
    ok(/beta=2/.test(link) && !/private|77\.7|cargo/i.test(decodeURIComponent(link)), "a link has the settings and nothing typed: " + link);
    const b = await (await page()).open(link.slice(1)); same([await b.value("#c-state"), await b.value("#c-beta"), await b.text("#list-title")], ["Gujarat", "2", title], "the link restores the page");
    await b.set("#c-state", "Kerala"); await b.click(`#modes [data-arg="districts"]`); await b.set("#c-metric", "icd_drive_time_hours"); await b.eval("history.back()"); await pause(150); same(await b.value("#c-metric"), "port_drive_time_hours", "one step back: the figure");
    await b.eval("history.back()"); await pause(150); ok(await b.eval(`document.body.classList.contains("mode-ports")`) && await b.value("#c-state") === "Kerala", "two steps back: the page"); await b.eval("history.back()"); await pause(150); same(await b.value("#c-state"), "Gujarat", "three steps back: the state");
    await b.eval("history.forward()"); await pause(150); same(await b.value("#c-state"), "Kerala", "one step forward");
    await b.open("state=Goa&run=linux-2026-01-01-run1"); ok(/linux-2026-01-01-run1/.test(await b.text("#troubles")) && await b.count("#list tbody tr") === 3, "a link of another run says so and still opens");
    await b.open("state=Atlantis&figure=nothing&compare=d:Goa~ATLANTIS"); ok(/left out/.test(await b.text("#troubles")) && await b.count("#list tbody tr") === 780, "unknown parts of a link are named and left out");
    note("restore, back and forward, another run, unknown parts");
  },

  async edges({ page, ok, same, note }) {
    // What went wrong once: odd links, odd numbers, and where the focus and the map are after a step.
    const p = await (await page()).open("state=Goa"), troubles = () => p.text("#troubles");
    await p.eval(`document.querySelector(".skip").focus()`); await p.key("Enter"); await pause(80); same([await p.eval("document.activeElement.id"), await p.value("#c-state"), /state=Goa/.test(await p.eval("location.hash"))], ["list-title", "Goa", true], "the skip link leads to the list and keeps what is chosen");
    same(await p.eval(`[...document.querySelectorAll("#modes [aria-current]")].map(e => e.getAttribute("aria-current"))`), ["page"], "the mark of the open page");
    const fills = `(() => { const box = document.querySelector("#map").getBoundingClientRect(), all = [...document.querySelectorAll(".layer-districts path:not(.off)")].map(e => e.getBoundingClientRect()), low = k => Math.min(...all.map(b => b[k])), high = k => Math.max(...all.map(b => b[k]));
      return low("left") >= box.left - 1 && high("right") <= box.right + 1 && low("top") >= box.top - 1 && high("bottom") <= box.bottom + 1 && Math.max((high("right") - low("left")) / box.width, (high("bottom") - low("top")) / box.height) > 0.25; })()`;
    ok(await p.eval(fills), "the map shows Goa"); await p.set("#c-state", "Kerala"); ok(await p.eval(fills), "the map shows Kerala"); await p.eval("history.back()"); await pause(200); same([await p.value("#c-state"), await p.eval(fills)], ["Goa", true], "one step back: the list and the map");
    for (const [button, moves] of [["right", false], ["middle", false], ["left", true]]) {
      const [x, y] = await p.eval(`(() => { const b = document.querySelector("#map").getBoundingClientRect(); return [b.x + b.width / 2, b.y + b.height / 2]; })()`), view = () => p.eval(`document.querySelector("#map").getAttribute("viewBox")`), before = await view();
      for (const [type, by] of [["mousePressed", 0], ["mouseMoved", 40], ["mouseMoved", 80], ["mouseReleased", 80]]) await p.send("Input.dispatchMouseEvent", { type, x: x + by, y, button, buttons: { left: 1, right: 2, middle: 4 }[button], clickCount: 1 });
      await pause(80); same(before !== await view(), moves, `the ${button} mouse button ${moves ? "moves" : "does not move"} the map`);
    }
    for (const mode of ["compare", "ports", "sites", "estates"]) for (const [place, name] of [["s:NGP", /Nagpur/i], ["h:PRT-015", /Hazira/i]]) { await p.open(`show=${mode}&place=${place}`); await p.until(`!/^Loading/.test(document.querySelector("#detail").innerText.trim())`, 8000); ok(name.test(await p.text("#detail")), `the details of ${place} on ${mode}: ${(await p.text("#detail")).slice(0, 80)}`); }
    await p.open("show=compare"); await p.eval(`document.querySelector("#find").focus()`); await p.type("Mundra Port"); await p.until(`/Mundra Port/.test(document.querySelector("#find-options").innerText)`, 8000);
    for (const [link, named] of [["show=constructor", "the page"], ["figure=toString", "the figure"], ["show=villages&nearest=valueOf", "the facility for the villages"], ["layers=ports,constructor", "a kind of facility"], ["show=estates&to=constructor", "the facility for the estates"],
      ["show=compare&compare=d:Goa~NORTH GOA|d:Goa~NORTH GOA", "a district to compare"], ["show=compare&compare=d:Goa~NORTH GOA&weights=port_drive_time_hours~0.5,rail~1", "a weight"]]) { await p.open(link); const words = await troubles(); ok(/left out/.test(words) && words.includes(named), `${link} names ${named}: ${words}`); }
    await p.open("show=reach&hub=PRT-999"); ok(/PRT-999 is not in this data/.test(await p.text("#list-note")), "a port that does not exist is named");
    await p.open("show=compare&compare=d:Goa~NORTH GOA|d:Goa~SOUTH GOA&weights=port_drive_time_hours~0"); const weight = "#w-port_drive_time_hours"; ok(/Every weight is 0/.test(await p.text("#list")), "weights that are all 0 are named"); await p.set(weight, "0.33"); same([/port_drive_time_hours~0\.33/.test(decodeURIComponent(await p.eval("location.hash"))), await p.count("table.compare")], [true, 1], "a weight between two steps counts");
    await p.set(weight, "150"); same([/from 0 to 100/.test(await p.text("#status")), await p.eval(`document.querySelector("${weight}").getAttribute("aria-invalid")`)], [true, "true"], "a weight that is too large is refused with a reason");
    note("skip link, one step back with the map, mouse buttons, a picked place on every page, unknown parts of links, weights");
  },

  async lists({ page, ok, same, note }) {
    // A list keeps its own order: that of the facilities means nothing to the districts.
    let p = await page(); await p.open("state=Goa&layers=ports&table=facilities"); await p.click("#list thead th:last-child [data-do=sort]"); await p.set("[data-layer=ports]", false); same(await p.count("#list tbody tr"), 3, "the districts of Goa after the facilities were sorted");
    // What is unfolded stays so, also when the last kind is taken back.
    await p.eval(`document.querySelector('[data-fold="layers"]').open = true`); await pause(60); await p.set("[data-layer=icds]", true); await p.set("[data-layer=icds]", false); same(await p.eval(`document.querySelector('[data-fold="layers"]').open`), true, "the kinds of facilities stay unfolded");
    // The text above a list narrows the list, its map, its legend and its file, and the heading says what is there without it.
    await p.open("show=estates&result=all"); const all = await p.count("#list tbody tr"); await p.set("#within", "midc"); const some = await p.count("#list tbody tr"); ok(some > 0 && some < all, `${some} of ${all} estates have the word`); same(await legend(p), some, "estates in the legend"); await p.click(`#list-filter [data-do="csv"]`); same(lines(await p.saved("industrial_estates.csv")).length, some + 1, "estates in the file");
    await p.open("state=Goa"); await p.click(`#modes [data-arg="reach"]`); await p.until(`document.querySelector("#c-hub option[value='PRT-001']")`); await p.set("#c-hub", "PRT-001"); const title = await p.text("#list-title"); await p.set("#within", "goa"); same(await p.text("#list-title"), title, "the heading counts the districts within reach"); await p.click(`[data-do="print"]`); ok(/Only rows with “goa”/.test(await p.text("#brief")), "the printed page names the text");
    await p.click(`#list-filter [data-do="csv"]`); await p.saved("reach_PRT-001.csv");      // without the state, which this page does not use
    await p.open("show=ports"); await p.set("#c-major", true); ok(/You changed the settings/.test(await p.text("#list-note")), "the 12 major ports alone are a setting of one's own"); await p.click(`#list-filter [data-do="csv"]`); ok(/the 12 major ports/.test(lines(await p.saved("port_choice.csv"))[1]), "and the file says so");
    await p.open("layers=ports,ports"); ok(/left out/.test(await troublesOf(p)), "a kind of facility that is named twice counts once");
    await p.open("show=compare&compare=d:Lakshadweep~Lakshadweep|d:Goa~NORTH GOA|d:Goa~SOUTH GOA&weights=port_drive_time_hours~1"); ok(/no figure is available/.test(await p.text("#list")), "a district without figures is not called average: " + (await p.text("#list")).slice(-400));
    await p.open("show=districts&place=d:Gujarat~BHARUCH");
    await p.until(`/New Bharuch is unconfirmed/.test(document.querySelector("#detail").innerText)`, 8000);
    ok(/Freight corridor/.test(await p.text("#detail")), "the unconfirmed station is flagged alongside the corridor price");
    await p.picture("dfc_warning");
    await p.open("figure=modal_shift_savings_pct");
    await p.set("#within", "Etawah");
    ok(/New Etawah is unconfirmed/.test(await p.text("#list")) && /unconfirmed DFC/.test(await p.text("#legend")), "the table and map flag the station");
    await p.click('#list-filter [data-do="csv"]');
    ok(/New Etawah is unconfirmed/.test(readFileSync(await p.saved("districts_modal_shift_savings_pct.csv"), "utf8")), "the district export names the station");
    await p.set("#c-strict", true);
    same(await p.count("#list tbody tr"), 0, "weak evidence filter removes this saving");
    await p.open("show=compare&compare=d:Uttar Pradesh~ETAWAH|d:Maharashtra~PUNE&weights=modal_shift_savings_pct~1");
    ok(/New Etawah is unconfirmed/.test(await p.text("table.compare")), "the comparison flags the station");
    await p.picture("dfc_compare");
    await p.click('#list [data-do="csv"]');
    ok(/New Etawah is unconfirmed/.test(readFileSync(await p.saved("comparison.csv"), "utf8")), "the comparison export names the station");
    // The details of a place need their own files, whatever page is open.
    await p.open("show=estates&place=d:Madhya Pradesh~INDORE"); await p.until(`/Likely ports/.test(document.querySelector("#detail").innerText)`, 8000);
    await p.open("show=sources"); await p.place("#find", "Kerala"); same([await p.value("#c-state"), await p.count("#list tbody tr")], ["Kerala", 14], "a state that is searched from the sources opens its districts");
    // Where the list is not on the screen, the focus goes to the search and not nowhere.
    await p.open("state=Goa"); await p.click(`#views [data-arg="map"]`); if (await p.eval(`document.querySelector("#list-title").offsetParent === null`)) { await p.place("#find", "North Goa"); await p.until(`document.activeElement.id === "detail-title"`, 3000); await p.key("Escape"); same(await p.eval("document.activeElement.id"), "find", "the focus after the details are closed on the map alone"); }
    // A search that is typed before the figures are there finds everything when they come.
    p = await page(); await p.hold("metrics.json", 1500); await p.open("show=compare", `document.querySelector("#modes button")`); await p.eval(`document.querySelector("#find").focus()`); await p.type("Mundra Port"); await p.until(`/Mundra Port/.test(document.querySelector("#find-options").innerText)`, 15000); await p.release();
    note(`order, text and file of a list; ${some} estates with “MIDC” in list, legend and file`);
  },

  async failures({ page, ok, same, note }) {
    const p = await page();
    await p.hold("districts.geojson", "fail"); await p.open(); ok(/outlines of the districts could not be loaded/.test(await p.text("#troubles")) && /list still works/.test(await p.text("#troubles")), "a missing layer is named");
    same(await p.count("#list tbody tr"), 780, "the list works without the map"); await p.set("#c-state", "Goa"); same(await p.count("#list tbody tr"), 3, "and so do its filters"); await p.picture("failed_map");
    await p.release(); await p.click(`#troubles [data-do="retry"]`); await p.until(`document.querySelectorAll(".layer-districts path").length === 780 && !document.querySelector("#troubles").textContent`);
    await p.hold("metrics.json", "broken"); await p.open("", `document.querySelector("#troubles button")`); same(await p.text("#list-title"), "The figures are not available", "without figures"); await p.release(); await p.click(`#troubles [data-do="retry"]`); await p.until(`document.querySelectorAll("#list tbody tr").length === 780`);
    await p.hold("districts.geojson", 2500); await p.open("", `document.querySelectorAll("#list tbody tr").length === 780 && /outlines of the districts/.test(document.querySelector("#status").innerText)`); same(await p.count(".layer-districts path"), 0, "outlines before the slow file is there");
    await p.until(`document.querySelectorAll(".layer-districts path").length === 780`); await p.release();
    await p.set("#within", "zzzz"); ok(/No row has/.test(await p.text("#list")), "no match is not the same as no data"); await p.click(`#list [data-do="all"]`); same(await p.count("#list tbody tr"), 780, "show all again");
    p.log.errors.length = 0; note("a missing, a broken and a slow file; retry works");
  },

  async narrow({ page, ok, same, note }) {
    const p = await page({ width: 360, height: 740, mobile: true });
    for (const mode of MODES) {
      await p.open("show=" + mode + (mode === "compare" ? "&compare=d:Madhya Pradesh~BHOPAL|d:Madhya Pradesh~INDORE" : mode === "villages" ? VILLAGES : ""), mode === "plan" ? `document.querySelector("#plan-form .actions, #page p")` : undefined); await pause(150);
      same(await p.eval(WIDE), [], `parts of ${mode} beyond the edge`); ok(await p.eval(`document.documentElement.scrollWidth`) <= 360, mode + " scrolls sideways");
      ok(await p.eval(`(() => { const b = document.querySelector("#modes [aria-current]").getBoundingClientRect(); return b.left >= 0 && b.right <= 361; })()`), "the tab of " + mode + " is in view");
      const small = await p.eval(`[...document.querySelectorAll("button, select, input:not([type=checkbox]):not([type=range])")].filter(e => { const b = e.getBoundingClientRect(); return b.width && b.height && getComputedStyle(e).visibility !== "hidden" && !e.closest("p, small, td, dd, .options") && (b.height < 24 || b.width < 24); }).map(e => e.outerHTML.slice(0, 80))`); same(small, [], "controls under 24 px on " + mode); await p.picture("narrow_" + mode);
    }
    await p.open("state=Goa"); await p.click(`#views [data-arg="list"]`); await p.click("#list tbody tr button.name");
    const seen = await p.eval(`(() => { const b = document.querySelector("#detail").getBoundingClientRect(); return b.width > 300 && b.top < innerHeight && b.bottom > 0; })()`); ok(seen, "the details can be reached"); await p.picture("narrow_details");
    await p.click("#detail .close"); ok(await p.eval(`document.querySelector("#detail").hidden && document.querySelector("#list").getBoundingClientRect().height > 0`), "closing them returns to the list");
    await p.click(`#views [data-arg="map"]`); ok(await p.eval(`document.querySelector("#map").getBoundingClientRect().height > 200`), "the map has a view of its own"); note("360 px: all pages, both views, details");
  },

  async contrast({ page, same, note }) {
    let pages = 0;
    for (const dark of [false, true]) {
      const p = await page({ dark });
      for (const mode of MODES) {
        await p.open("show=" + mode + "&place=d:Madhya Pradesh~BHOPAL" + (mode === "compare" ? "&compare=d:Madhya Pradesh~BHOPAL|d:Goa~NORTH GOA" : mode === "reach" ? "&hub=PRT-001" : mode === "villages" ? VILLAGES : ""), mode === "plan" ? `document.querySelector("#plan-form .actions, #page p")` : undefined);
        const hidden = await p.eval(`(() => { const [l, n] = ["#legend", "#map-box .boundary"].map(s => document.querySelector(s).getBoundingClientRect()); return l.height > 0 && n.height > 0 && l.top < n.bottom && n.top < l.bottom && l.left < n.right && n.left < l.right; })()`); same(hidden, false, "the note on boundaries covers the legend on " + mode);
        await p.eval(`document.querySelectorAll("details").forEach(d => { d.open = true; })`); same(await p.eval(CONTRAST("document")), [], `weak text on ${mode}, ${dark ? "dark" : "light"}`); pages++; if (dark) await p.picture("dark_" + mode);
      }
    }
    note(`${pages} pages, light and dark`);
  },

  async print({ page, ok, same, note }) {
    const sizes = [];
    for (const mode of MODES.filter(m => m !== "plan")) {
      const p = await page();                                 // a new one each time: a page does not always navigate after it was printed
      await p.open("show=" + mode + "&state=Madhya Pradesh" + (mode === "compare" ? "&compare=d:Madhya Pradesh~BHOPAL|d:Madhya Pradesh~INDORE" : mode === "reach" ? "&hub=PRT-015" : mode === "villages" ? VILLAGES : mode === "districts" ? "&place=d:Madhya Pradesh~BHOPAL" : ""));
      await p.eval("window.printed = 0"); await p.click(`[data-do="print"]`); same(await p.eval("window.printed"), 1, "print on " + mode);
      await p.send("Emulation.setEmulatedMedia", { media: "print" }); const text = await p.text("#brief"); sizes.push(await p.pdf("print_" + mode)); await p.send("Emulation.setEmulatedMedia", { media: "" });
      same(await p.count("#brief button, #brief input"), 0, "buttons and fields on the printed page of " + mode);
      if (mode === "sources") continue;
      ok(/Boundaries are indicative/.test(text) && /Survey of India/.test(text) && /Method/.test(text) && /Limits/.test(text) && /model run/.test(text), `the brief of ${mode} has boundaries note, method, limits, sources and run`); ok(await p.count("#brief svg path") > 780, "the brief has the map");
    }
    const p = await page(); await p.open("show=plan", `document.querySelector("#plan-form .actions, #page p") && !document.querySelector("#status").dataset.busy`); await pause(300); await p.click(`[data-do="print"]`); ok(/no result to print/.test(await p.text("#status")) || !(await p.eval(`!!document.querySelector("meta[name=gis4l-api]")`)), "no study, nothing to print");
    note(`${sizes.length} pages, ${Math.round(Math.min(...sizes) / 1000)} to ${Math.round(Math.max(...sizes) / 1000)} kB as PDF`);
  },

  // ---- with the local server ----

  async villages({ page, ok, same, note }) {
    const figures = await (await fetch(BASE + "/atlas/data/metrics.json")).json(), row = name => figures.districts.findIndex(d => d[1] === name), share = i => figures.metrics.concat(figures.more).find(m => m.key === "rail_village_share_10km").v[i];
    const p = await (await page()).open("place=d:Madhya Pradesh~BHOPAL"), all = figures.districts[row("BHOPAL")][6];
    await p.click(`[data-do="villages"]`); await p.until(DRAWN); same(await p.eval(DRAWN), all, "villages on the map"); same(await legend(p), all, "villages in the legend"); ok((await p.text("#list-title")).startsWith(all + " villages of Bhopal"), "the title counts them");
    const near = await p.eval(`[...document.querySelectorAll("#legend .count")].slice(0, 2).reduce((sum, e) => sum + Number(e.textContent), 0)`); ok(Math.abs(100 * near / all - share(row("BHOPAL"))) < 0.06, `${near} of ${all} within 10 km of a station, published ${share(row("BHOPAL"))} %`); await p.picture("villages");
    for (const key of await p.eval(`[...document.querySelectorAll("#c-near option")].map(o => o.value)`)) { await p.set("#c-near", key); same(await legend(p), all, "villages in the legend for " + key); }
    await p.set("#c-near", "rail_station"); await p.set("#c-beyond", "10"); same(await p.count(".layer-areas .village:not(.off)"), all - near, "villages farther than 10 km on the map"); ok((await p.text("#list-title")).startsWith(`${all - near} of ${all} villages`), "and in the title");
    await p.click(`#list-filter [data-do="csv"]`); const file = lines(await p.saved("villages_bhopal_rail_station.csv")); same(file.length, all - near + 1, "and in the file"); ok(/village_code/.test(file[0]) && /straight line/.test(file[1]), "the file names code and method");
    await p.eval(`document.querySelector("#list tbody button").focus()`); await p.key("Enter"); await p.until(`document.activeElement.id === "detail-title"`, 3000); same(await p.count("#detail tbody tr"), 12, "distances of one village"); same(await p.count(".layer-chosen path"), 1, "outline of the village"); await p.picture("village");
    ok(/villages=.*beyond=10/.test(await p.eval("location.hash")) && !/place=/.test(await p.eval("location.hash")), "the link has the district and the limit, not the village: " + await p.eval("location.hash")); await p.key("Escape");
    await p.click(".layer-areas .village:not(.off)"); ok(/Village in .*Bhopal/.test(await p.text("#detail")), "a village on the map opens its details");
    // The largest district, a slow server and one that fails.
    await p.open("show=villages&villages=d:West Bengal~PASCHIM MEDINIPUR", DRAWN); same(await p.eval(DRAWN), Math.max(...figures.districts.map(d => d[6])), "villages of the largest district"); await p.picture("villages_largest");
    await p.open("show=villages&villages=d:Ladakh~LEH", DRAWN); ok(/for which the Survey of India gives no villages/.test(await p.text("#list-note")) && !/Data (Partially|Not) Available/i.test(await p.text("#list")), "an area without villages is not shown as a village of that name"); await p.picture("villages_leh");
    // A file that arrives while somebody types draws the fields again. The text stays, and so does the list of places under it.
    await p.hold("data/districts.geojson", 1500); await p.open("show=villages", `document.querySelector("#c-of")`); await p.eval(`document.querySelector("#c-of").focus()`); await p.type("Pune"); const places = `[...document.querySelectorAll("#c-of-options li")].filter(e => e.offsetParent).length`, before = await p.eval(places), early = await p.eval(`!!document.querySelector("#status").dataset.busy`);
    await p.until(`!document.querySelector("#status").dataset.busy`); await pause(300); same([early, before > 0, await p.value("#c-of"), await p.eval(places), await p.eval("document.activeElement.id")], [true, true, "Pune", before, "c-of"], "typed while a file was loading, the text and the places found for it stay"); await p.release();
    await p.hold("/admin/villages/geojson", 1200); await p.open("show=villages", `document.querySelector("#c-of")`); await p.place("#c-of", "Pune"); await p.place("#c-of", "Sikar"); await p.until(DRAWN, 20000); await pause(1500); ok(/of Sikar/.test(await p.text("#list-title")), "a late answer does not replace a newer one"); await p.release();
    await p.hold("/admin/villages/geojson", "fail"); await p.place("#c-of", "Gangtok"); await p.until(`document.querySelector('[data-do="villages-again"]')`); ok(/could not be loaded/.test(await p.text("#list-title")) && await p.eval(DRAWN) === 0, "a failure is named and leaves no other villages on the map");
    await p.release(); await p.click(`[data-do="villages-again"]`); await p.until(DRAWN); ok(/of Gangtok/.test(await p.text("#list-title")), "and can be tried again"); p.log.errors.length = 0;
    await p.open("show=villages&villages=d:Gujarat~RAJKOT&nearest=toll_plaza", DRAWN); await p.set("#within", "041"); ok(await p.count("#list tbody tr") > 100 && !/NH 041/.test(await p.text("#list")), "a toll plaza with the name 041 is not a highway");
    await p.click(`#modes [data-arg="districts"]`); same(await p.eval(DRAWN), 0, "villages on another page"); await p.open("show=villages&villages=d:Atlantis~NOWHERE"); ok(/district of the villages/.test(await p.text("#troubles")), "an unknown district in a link is named");
    note(`Bhopal: ${near} of ${all} villages within 10 km of a station, as published; list, map, legend and file agree; a slow and a failing server`);
  },

  async route({ page, ok, same, note }) {
    const p = await (await page()).open("show=reach&from=d:Madhya Pradesh~BHOPAL&goal=h:PRT-015"); await p.click(`[data-do="route"]`); await p.until(`/By road/.test(document.querySelector("#route").innerText)`, 60000);
    const text = (await p.text("#route")).replace(/\s+/g, " "); ok(/km/.test(text) && /National Highways and selected links only/.test(text), "a route with distance and limits"); same(await p.count(".layer-lines path"), 1, "routes on the map"); await p.picture("route");
    await p.open("show=reach&from=d:Andaman and Nicobar Islands~NICOBARS&goal=h:PRT-015"); await p.click(`[data-do="route"]`); await p.until(`document.querySelector("#route .trouble")`, 30000); ok(/nearest ports/i.test(await p.text("#route")), "no road: the page names other ports");
    // A second question replaces the first, however late the first answer is.
    await p.open("show=reach&from=d:Madhya Pradesh~BHOPAL&goal=h:PRT-015"); await p.hold("/route/highway", 1200); await p.click(`[data-do="route"]`); await p.place("#c-to", "Jawaharlal Nehru Port"); await p.click(`[data-do="route"]`); await p.until(`/By road/.test(document.querySelector("#route").innerText)`, 30000); await pause(1500); ok(/Jawaharlal/.test(await p.text("#route")), "a late answer does not replace a newer one"); await p.release();
    // A route belongs to the vehicle and the ends it was asked for.
    await p.open("show=reach&from=d:Madhya Pradesh~BHOPAL&goal=h:PRT-015"); await p.hold("/route/highway", 1200); await p.click(`[data-do="route"]`); await p.set("#c-vehicle", "7_AXLE_OVERSIZED"); await pause(1800); ok(!/By road|Calculating/.test(await p.text("#route")), "a route for the vehicle before is not shown"); await p.release();
    await p.click(`[data-do="route"]`); await p.until(`/By road/.test(document.querySelector("#route").innerText)`, 30000); ok(/seven-axle, oversized load/i.test(await p.text("#route")), "a route names its vehicle");
    // A cargo terminal goes by the ID of the register. One whose point is not known can be looked up, but nothing leads to it.
    await p.open("show=reach&from=d:Madhya Pradesh~BHOPAL&goal=h:GCT-0054"); await p.click(`[data-do="route"]`); await p.until(`/By road|trouble/.test(document.querySelector("#route").innerHTML)`, 30000); ok(/Paradeep/.test(await p.text("#route")) && /By road/.test(await p.text("#route")), "a route to a cargo terminal");
    await p.open("show=reach&from=d:Madhya Pradesh~BHOPAL&goal=h:GCT-0085"); same([await p.eval(`document.querySelector('[data-do="route"]').disabled`), /point of Nakanadooddi is not known/.test(await p.text("#controls"))], [true, true], "a goal without a known point is refused with a reason");
    const offered = async box => { await p.eval(`(() => { const e = document.querySelector(${q(box)}); e.scrollIntoView({ block: "center" }); e.focus(); e.select(); })()`); await p.type("Nakanadooddi"); await pause(80); return p.eval(`[...document.querySelectorAll(${q(box + "-options li")})].filter(e => /^Nakanadooddi/.test(e.innerText)).map(e => e.innerText.includes("point not known"))`); };
    same([await offered("#c-to"), await offered("#find")], [[], [true]], "a terminal without a point is offered by the search only, which says so");
    await p.open("show=estates&state=Madhya Pradesh&result=all"); await p.click("#list tbody tr button.name"); await p.click(`[data-do="ask-estate"]`); ok(/starts in a district/.test(await p.text("#detail .trouble")), "an estate asks before its district is used"); await p.click(`#detail [data-do="study"]`); await p.until(`document.querySelector("#p-origin")?.value`); ok(/Madhya Pradesh/.test(await p.value("#p-origin")), "then the study starts there");
    await p.open("show=reach&from=d:Madhya Pradesh~BHOPAL&goal=h:PRT-015"); await p.eval(`document.querySelector('[data-do="route"]').focus()`); await p.key("Enter"); await p.until(`/By road/.test(document.querySelector("#route").innerText)`, 30000); ok(await p.eval("document.activeElement !== document.body"), "the focus stays on the page after a route");
    note(text.slice(0, 170));
  },

  async freight({ page, ok, same, note }) {
    const p = await planning(await page({ height: 1000 }), "freight"); await p.place("#p-origin", "Indore"); await p.set("#p-tonnes", "1200"); const text = await study(p);
    ok(/Indore/i.test(text) && /not a quote|not quotes|illustrative/i.test(text), "a comparison that says it is no quote: " + text.slice(0, 200)); same(await p.eval(CONTRAST(RESULT)), [], "weak text in the result"); same(await p.eval("document.activeElement.id"), "plan-title", "the focus goes to the result");
    ok(!/1200|indore/i.test(await p.eval("location.href")) && await p.eval(`!Object.keys(localStorage).some(k => k !== "atlas-theme") && !sessionStorage.length`), "nothing entered is in the address or the storage of the browser");
    await p.eval(`(() => { const w = document.querySelector("#plan-answer iframe").contentWindow; w.print = () => { window.studyPrinted = true; }; })()`); await p.click(`[data-do="print"]`); ok(await p.eval("window.studyPrinted"), "the button above prints the study"); await p.picture("study_freight");
    await p.set("#p-tonnes", "-5"); ok(!/₹/.test(await study(p, 5000)), "a negative amount is refused"); await p.set("#p-tonnes", "1200");
    // What if a port closes: starts from the study on this page.
    await study(p); await press(p, "whatif"); await p.until(`document.querySelector("#p-cases-0-facility option:nth-child(2)")`); const first = await p.eval(`document.querySelector("#p-cases-0-facility option:nth-child(2)").value`); await p.set("#p-cases-0-facility", first); const what = await study(p); ok(/What happens if .* closes/.test(what) && /Case 1/.test(what), "the study with a closed port: " + what.slice(0, 200)); note(text.slice(0, 160));
  },

  async carry({ page, ok, same, note }) {
    // Rows of a list become the sites and the demand of a study.
    let p = await page({ height: 1000 }); const take = as => p.click(`#list-take [data-arg="${as}"]`), rows = key => p.eval(`document.querySelectorAll("#plan-form [id^='p-${key}-rows-'][id$='-id']").length`);
    await p.open("show=estates&state=Goa&result=all"); const estates = await p.count("#list tbody tr"); same(await p.text("#list-take"), `Use these ${estates} as possible sites`, "the button for the estates of Goa");
    await take("sites"); await p.until(`document.querySelector("#plan-form .actions")`); same([await rows("sites"), /possible sites/.test(await p.text("#status"))], [estates, true], "the estates are in the form");
    await p.click(`#modes [data-arg="districts"]`); await p.set("#c-state", "Kerala"); same((await p.text("#list-take")).split("\n"), ["Use these 14 as possible sites", "Use these 14 as places of demand"], "both buttons for 14 districts"); await take("demand"); await p.until(`document.querySelector("#plan-form .actions")`);
    same([await rows("sites"), await rows("demand"), await p.value("#p-unit"), await p.value("#p-vintage")], [estates, 14, "residents_proxy", "Census 2011"], "the districts are the demand, with their residents");
    await p.click(`#modes [data-arg="districts"]`); await p.set("#c-state", ""); same(await p.count("#list-take button"), 0, "buttons for a list that is too long"); await p.set("#c-state", "Kerala"); await take("demand"); ok(/already/.test(await p.text("#status")), "the same districts are not added twice");
    await p.set("#c-state", "Goa"); await take("sites"); await p.until(`document.querySelector("#plan-form .actions")`); await p.set("#p-hours", "12"); const text = await study(p); ok(/residents/.test(text) && /33,406,061/.test(text), "the study counts the 33,406,061 residents of Kerala: " + text.slice(0, 200)); note(text.slice(0, 120));
    // The cargo terminals of Assam: five have a point, and the server must know them by the ID of the register. On a new page: the first one asks before its study is left.
    p = await page({ height: 1000 }); await p.open("show=districts&table=facilities&layers=freight_terminals&state=Assam"); await take("sites"); await p.until(`document.querySelector("#plan-form .actions")`); same([await rows("sites"), /6 left out: no point known/.test(await p.text("#status"))], [5, true], "terminals with a point become sites");
    await p.click(`#modes [data-arg="districts"]`); await p.click(`[data-do="table"][data-arg="districts"]`); const districts = await p.count("#list tbody tr"); await take("demand"); await p.until(`document.querySelector("#plan-form .actions")`); same(await rows("demand"), districts, "the districts of Assam are the demand");
    const more = await study(p); ok(/31,205,576/.test(more) && /Jogighopa|Kamalajari|Bihara|Baihata|Ramnagar/.test(more), "a study with cargo terminals as sites: " + more.slice(0, 300));
  },

  async sites({ page, ok, same, note }) {
    const p = await planning(await page({ height: 1000 }), "warehouses"); await p.place("#p-sites-rows-0-place", "Bhiwandi"); await p.place("#p-sites-rows-1-place", "Pithampur");
    await p.eval(`document.querySelector('[data-fold="demand-file"]').open = true`); const table = (rows, name) => p.eval(`(() => { const d = new DataTransfer(), e = document.querySelector("#p-demand-file"); d.items.add(new File([${q(rows)}], ${q(name)})); e.files = d.files; e.dispatchEvent(new Event("change", { bubbles: true })); })()`), usable = words => p.until(`document.querySelector("#plan-form").innerText.includes(${q(words + " rows can be used")})`, 60000);
    await table("customer,state,district,tons\nC1,Madhya Pradesh,Indore,500\nC2,Maharashtra,Pune,300\nC3,Gujarat,Surat,abc\n", "customers.csv"); await usable("0 of 0"); await p.set(`[data-column="demand demand_id"]`, "customer"); await p.until(`document.querySelector('[data-column="demand weight"]')`); await p.set(`[data-column="demand weight"]`, "tons"); await usable("2 of 3");
    const refused = await study(p, 8000); ok(/correct the rows below/.test(refused) && /C3|row 3|line 4/i.test(await p.text("#plan-form")), "a wrong amount in a file is named: " + refused.slice(0, 300)); await press(p, "drop-file", "demand"); await p.eval(`document.querySelector('[data-fold="demand-file"]').open = true`);
    await table("demand_id,state,district,weight\nC1,Madhya Pradesh,Indore,500\nC2,Maharashtra,Pune,300\nC3,Gujarat,Surat,410\n", "customers.csv"); await usable("3 of 3"); const text = await study(p); ok(/Bhiwandi|Pithampur|S1|S2/i.test(text), "sites and their customers: " + text.slice(0, 200));
    // The map has every customer once and the sites; its cases are those of the study.
    const best = await p.eval(DRAWN_CASE), inside = best.of["Inside the time limit"] || 0; same([best.on, best.counted, best.marks, best.lines], ["1 new site", 4, 4, inside], "the best plan on the map"); ok(/₹|t a month|h from/.test(await pointAt(p, inside ? "better" : "worse")), "a place says its figures"); await p.picture("study_sites");
    await press(p, "on-map", "0"); const today = await p.eval(DRAWN_CASE); same([today.on, today.counted, today.lines], ["Today", 3, 0], "no site is open today");
    // Save, open again, and a summary without what was entered.
    await press(p, "keep"); ok(/everything you entered/.test(await p.text("#plan-answer .trouble")), "the full file comes with a warning"); await press(p, "export", "private"); const full = await p.saved("private.zip"); await press(p, "export", "shared"); const shared = await p.saved("shared.zip");
    ok(readFileSync(full).includes("run.json") && !readFileSync(shared).includes("run.json"), "only the private file can be opened as a study"); await press(p, "turn", "saved"); await p.until(`document.querySelector("#p-study")`); await p.give("#p-study", full); await p.until(`${RESULT}?.querySelector("h1")`, 15000); ok(/still the same/.test(await p.text("#plan-answer")), "a saved study opens with the same data");
    await p.give("#p-study", shared); await p.until(`document.querySelector("#plan-problem")`, 8000); note(text.slice(0, 160)); same(await p.count("#plan-problem"), 1, "a shared summary is refused as a study");
  },

  async network({ page, ok, same, note }) {
    const p = await planning(await page({ height: 1000 }), "network"); await p.until(`document.querySelector("#p-files")`); ok(!/₹/.test(await study(p, 5000)), "no files, no study");
    // Settings that the server refuses must not be changed on the way: amounts in dollars, and "false" as a text.
    const give = change => p.eval(`(async () => { const files = (await (await fetch("/api/v1/planning/templates")).json()).network_example, d = new DataTransfer(), e = document.querySelector("#p-files"); for (const [name, text] of Object.entries(files)) d.items.add(new File([name === "study.json" ? JSON.stringify({ ...JSON.parse(text), ...${q(change)} }) : text], name)); e.files = d.files; e.dispatchEvent(new Event("change", { bubbles: true })); })()`);
    for (const [change, reason] of [[{ currency: "USD" }, /currency/i], [{ allow_split: "false" }, /true or false/]]) { await give(change); await p.until(`document.querySelector("#plan-problem") || /cannot be used yet/.test(document.querySelector("#plan-form").innerText)`, 20000); const words = (await p.text("#plan-problem") || "") + (await p.text("#plan-form")); ok(reason.test(words) && !/files are complete/.test(words), `${q(change)} is refused`); }
    await press(p, "example"); await p.until(`document.querySelector("#plan-form").innerText.includes("files are complete")`); await press(p, "case");
    await p.set("#p-cases-0-name", "Lane closed"); await p.set("#p-cases-0-changes-0-what", "close lanes"); same(await p.eval(`[...document.querySelectorAll("datalist option")].map(o => o.value)`), ["SC", "SW", "WC"], "the lanes that can be chosen"); await p.set("#p-cases-0-changes-0-id", "SC"); const text = await study(p); ok(/Lane closed/.test(text), "a plan with a closed lane: " + text.slice(0, 200)); ok(/What limits the plan.*Tonnes by mode and port/.test(text) && /What each change touches/.test(text), "limits, flows and exposure are on the page");
    const plan = await p.eval(DRAWN_CASE); same([plan.on, plan.marks, plan.counted, plan.lines], ["Best plan", 3, 3, 3], "the plan on the map"); same(await pointAt(p, "better"), "W\nNew warehouse\nWarehouse: Dewas\n60 t of 60 t possible", "what the new warehouse says"); await press(p, "on-map", "1"); const closed = await p.eval(DRAWN_CASE); same([closed.on, closed.of["Not fully served"], closed.lines], ["Lane closed", 1, 2], "without the direct lane 40 t are left, and two lanes carry the rest"); same((await pointAt(p, "worse")).split("\n").at(-1), "40 t not served", "what the customer says"); same(await p.eval(CONTRAST(RESULT)), [], "weak text in the result"); await p.picture("study_network"); note(text.slice(0, 160));
    // The same result in the dark and on a phone.
    await p.click(`[data-do="theme"]`); same(await p.eval(CONTRAST("document")), [], "weak text around the result, dark"); await pointAt(p, "worse"); await p.picture("dark_result"); await p.send("Emulation.setDeviceMetricsOverride", { width: 360, height: 740, deviceScaleFactor: 1, mobile: true }); await pause(400);
    same(await p.eval(WIDE), [], "parts of a result beyond the edge"); ok(await p.eval(`document.documentElement.scrollWidth`) <= 360, "a page with a result scrolls sideways"); same((await pointAt(p, "worse")).split("\n")[0], "C", "a place on the map of a phone"); await p.picture("narrow_result");
  },

  async stop({ page, ok, same, note }) {
    const p = await planning(await page({ height: 1000 }), "resilience"); await p.set("#p-from", "districts"); await p.place("#p-facilities-rows-0-place", "Jawaharlal Nehru Port"); await p.place("#p-facilities-rows-1-place", "Mundra Port"); await p.set("#p-cases-0-type", "facility_closed"); const id = await p.value("#p-facilities-rows-0-id"); await p.set("#p-cases-0-facility", id);
    await p.set("#p-facilities-rows-0-id", "OTHER"); ok(/^OTHER/m.test(await p.text("#p-cases-0-facility")), "the list of the case has the new name"); await press(p, "run"); await p.until(`document.querySelector("#plan-problem")`, 8000); ok(/no longer one of the facilities/.test(await p.text("#plan-problem")), "a closed facility that has another name now is named"); await p.set("#p-facilities-rows-0-id", id); await p.set("#p-cases-0-facility", id);
    await press(p, "run"); await p.until(`document.querySelector("#plan-progress progress")`, 3000); await press(p, "stop"); await p.until(`!document.querySelector("#plan-progress .progress")`, 8000); ok(/Stopped/.test(await p.text("#plan-problem")), "a study can be stopped"); same([await p.value("#p-from"), await p.value("#p-cases-0-facility")], ["districts", id], "the form is kept");
    const text = await study(p, 90000); ok(/780/.test(text), "all districts: " + text.slice(0, 200)); note(text.slice(0, 160));
    // The four island districts have no road to a port today either, so they do not lose one.
    const map = await p.eval(DRAWN_CASE); same([map.counted, map.of["No road link before or after"], map.of["Loses service"], map.of["Closed facility"]], [782, 4, undefined, 1], "every district is on the map, in the class of the table"); ok(await p.eval(`(() => { const [land, frame] = [".layer-states", ".atlas-map"].map(s => document.querySelector("#plan-map " + s).getBoundingClientRect()); return land.top >= frame.top && land.bottom <= frame.bottom && land.left >= frame.left && land.right <= frame.right; })()`), "a map of all districts shows all of India"); ok(map.of["Slower than today"] > 0 && text.includes(`Slower than today ${map.of["Slower than today"]}`), "the legend counts what the table counts"); await pointAt(p, "worse"); await p.picture("study_districts");
  },

  async tabs({ page, ok, same, note }) {
    // Somebody goes to another study while one is calculated.
    const p = await planning(await page({ height: 1000 }), "freight"), resting = () => p.eval(`document.querySelector('[data-plan="run"]').disabled`), said = words => p.until(`document.querySelector("#status").innerText.includes(${q(words)})`, 30000);
    await p.place("#p-origin", "Indore"); await p.set("#p-tonnes", "1200"); await p.hold("/planning/freight", 1200); await p.eval(`document.querySelector('[data-plan="run"]').focus()`); await p.key("Enter"); ok(await p.eval(`document.querySelector("#plan-progress").contains(document.activeElement)`), "the focus goes to the progress, not nowhere");
    await press(p, "turn", "warehouses"); same(await resting(), true, "one study at a time"); await said("the result is ready"); same([await resting(), await p.count("#plan-problem")], [false, 0], "the other form can be sent afterwards"); await press(p, "turn", "freight"); await p.until(`${RESULT}?.querySelector("h1")`, 15000);
    // The form of a study is drawn again when the study ends. Who types a place in it by then keeps the text and the list under it.
    await press(p, "run"); await p.eval(`(() => { const e = document.querySelector("#p-origin"); e.focus(); e.select(); })()`); await p.type("Jaipur"); const places = `[...document.querySelectorAll("#p-origin-options li")].filter(e => e.offsetParent).length`, before = await p.eval(places), early = await resting();
    await said("The result is ready"); await pause(300); same([early, before > 0, await p.value("#p-origin"), await p.eval(places), await p.eval("document.activeElement.id")], [true, true, "Jaipur", before, "p-origin"], "a study that ends takes no list of places away"); await p.place("#p-origin", "Indore");
    await p.release(); await p.hold("/planning/freight", "fail 900"); await press(p, "run"); await press(p, "turn", "warehouses"); await said("was not finished"); same([await resting(), await p.count("#plan-problem")], [false, 0], "a failure is not shown on the form of another study"); await press(p, "turn", "freight"); same(await p.count("#plan-problem"), 1, "but on its own"); await p.release();
    // The files of a network are checked first. The study goes to its own address, whatever tab is open by then.
    await press(p, "turn", "network"); await press(p, "example"); await p.until(`document.querySelector("#plan-form").innerText.includes("files are complete")`); await p.hold("/planning/network/preview", 1200); p.log.requests.length = 0; await press(p, "run"); await press(p, "turn", "freight"); await said("the result is ready"); const sent = p.log.requests.map(u => u.split("/planning/")[1]).filter(Boolean); ok(sent.includes("network") && !sent.includes("freight"), "a network study goes to the network: " + sent.join()); await p.release();
    // A saved study that is chosen meanwhile is refused with a reason.
    await press(p, "turn", "freight"); await press(p, "keep"); await press(p, "export", "private"); const full = await p.saved("private.zip"); await p.hold("/planning/freight", 1500); await press(p, "run"); await press(p, "turn", "saved"); await p.give("#p-study", full); await p.until(`/Another study is running/.test(document.querySelector("#plan-problem")?.innerText)`, 5000); await said("the result is ready"); await p.release();
    await p.give("#p-study", full); await p.until(`${RESULT}?.querySelector("h1")`, 15000); await press(p, "again"); await p.until(`!document.querySelector("#plan-answer").innerText.includes("still the same")`, 30000); same(await p.count(`[data-plan="lock"]`), 0, "buttons of another study on a saved one"); p.log.errors.length = 0;
    note("another study, a failure and a file while one is calculated");
  },

  async rows({ page, ok, same, note }) {
    const p = await planning(await page({ height: 1000 }), "warehouses"), ids = key => p.eval(`[...document.querySelectorAll("#plan-form [id^='p-${key}-rows-'][id$='-id']")].map(e => e.value)`), focus = () => p.eval(`[document.activeElement.dataset.plan, document.activeElement.dataset.arg].filter(Boolean).join(" ")`), enter = async selector => { await p.eval(`document.querySelector(${q(selector)}).focus()`); await p.key("Enter"); await pause(80); };
    // Rows and cases: names that are free, and a focus that stays on the page.
    await press(p, "row", "sites"); await press(p, "drop-row", "sites 0"); await press(p, "row", "sites"); same(await ids("sites"), ["S2", "S3", "S4"], "new rows have names that are free"); await enter(`[data-plan="drop-row"][data-arg="sites 2"]`); same(await focus(), "row sites", "the focus after the last row is removed");
    // Places of a list are not mixed with amounts of another kind, and never take the place of a file.
    await p.place("#p-demand-rows-0-place", "Indore"); await p.set("#p-demand-rows-0-weight", "500"); await p.eval(`(() => { const d = new DataTransfer(), e = document.querySelector("#p-sites-file"); d.items.add(new File([${q("site_id,state,district,role\nA,Madhya Pradesh,Indore,candidate\n")}], "my sites.csv")); e.files = d.files; e.dispatchEvent(new Event("change", { bubbles: true })); })()`); await p.until(`document.querySelector("#plan-form").innerText.includes("1 of 1 rows can be used")`, 30000);
    await p.click(`#modes [data-arg="districts"]`); await p.set("#c-state", "Goa"); for (const [as, why] of [["demand", /tonnes a month.*Nothing was added/], ["sites", /my sites\.csv.*Nothing was added/]]) { await p.click(`#list-take [data-arg="${as}"]`); ok(why.test(await p.text("#status")), `${as}: ${await p.text("#status")}`); }
    await p.click(`#modes [data-arg="plan"]`); await p.until(`document.querySelector("#plan-form .actions")`); ok(/my sites\.csv/.test(await p.text("#plan-form")) && /^Indore/.test(await p.value("#p-demand-rows-0-place")), "what was typed and loaded is still there");
    // Freight: a case can only leave out what the study has.
    await press(p, "turn", "freight"); await p.place("#p-origin", "Indore"); await p.set("#p-tonnes", "1200"); await press(p, "case"); await press(p, "case"); await press(p, "drop-case", "0"); await press(p, "case"); same([await p.value("#p-cases-0-name"), await p.value("#p-cases-1-name")], ["Case 2", "Case 3"], "new cases have names that are free"); await press(p, "drop-case", "1"); await enter(`[data-plan="drop-case"]`); same(await focus(), "case", "the focus after the last case is removed"); await press(p, "case");
    await p.eval(`document.querySelectorAll("#plan-form .case details").forEach(d => { d.open = true; })`); const ports = () => p.eval(`[...document.querySelectorAll('[data-f="cases.0.noPorts"]')].map(e => e.dataset.in)`), [first] = await ports(); await p.set(`[data-f="cases.0.noPorts"][data-in="${first}"]`, true); await p.set("#p-only", true); const two = (await p.eval(`[...document.querySelectorAll('[data-f="ports"]')].map(e => e.dataset.in)`)).filter(c => c !== first).slice(0, 2);
    for (const code of two) await p.set(`[data-f="ports"][data-in="${code}"]`, true); same(await ports(), two, "the case lists the ports of the study"); const text = await study(p); ok(/Case/.test(text), "a port that is no longer there is not sent: " + text.slice(0, 200));
    // Network: a value belongs to the field it was typed for.
    await press(p, "turn", "network"); await press(p, "example"); await p.until(`document.querySelector("#plan-form").innerText.includes("files are complete")`); await press(p, "case"); await p.set("#p-cases-0-changes-0-what", "set study"); await p.set("#p-cases-0-changes-0-value", "2"); await p.set("#p-cases-0-changes-0-field", "allow_split"); ok(/new value is missing/i.test(await study(p, 8000)), "a value that was never chosen is asked for");
    // What if: a file that is not a whole study is refused, and the tab still works.
    await press(p, "turn", "resilience"); await p.set("#p-from", "file"); for (const broken of [{}, { result: { operation: "freight" } }, { saved_at: "2027-01-02", request: {}, result: { operation: "freight", inputs: {}, cases: [{}] } }]) { await p.eval(`(() => { const d = new DataTransfer(), e = document.querySelector("#p-run"); d.items.add(new File([JSON.stringify({ format: "gisindia4logistics.planning-run", ...${q(broken)} })], "run.json")); e.files = d.files; e.dispatchEvent(new Event("change", { bubbles: true })); })()`); await p.until(`/not a saved study/.test(document.querySelector("#plan-problem")?.innerText)`, 5000); await p.set("#p-from", ""); await p.set("#p-from", "file"); }
    note("names of rows, the focus, lists and files side by side, values and their fields, broken files");
  },
};

// ---- run ----

const NEED_SERVER = new Set(["villages", "route", "freight", "carry", "sites", "network", "stop", "tabs", "rows"]);

async function main() {
  const answer = await fetch(BASE + "/atlas/").catch(() => null);
  if (!answer?.ok) { console.error(`No atlas at ${BASE}/atlas/. Start it with: gisindia4logistics serve --port 8000`); return 2; }
  const served = (await answer.text()).includes('name="gis4l-api"');
  if (OUT) mkdirSync(OUT, { recursive: true });
  const browser = await start(), results = [], from = Date.now(), wanted = Object.keys(CHECKS).filter(n => (!ONLY || ONLY.includes(n)) && (served || !NEED_SERVER.has(n)));
  async function run(name) {
    const pages = [], wrong = [], notes = [], t0 = Date.now();
    const tools = { page: async size => { const p = await newPage(browser, size); pages.push(p); return p; }, ok: (yes, what) => { if (!yes) wrong.push(what); }, note: text => notes.push(text),
      same: (is, should, what) => { if (q(is) !== q(should)) wrong.push(`${what}: ${q(is)?.slice(0, 600)} instead of ${q(should)?.slice(0, 200)}`); } };
    try { await CHECKS[name](tools); } catch (error) { wrong.push(error.message.split("\n")[0]); await pages.at(-1)?.picture("problem_" + name).catch(() => {}); }
    for (const p of pages) {
      const outside = p.log.requests.filter(u => !u.startsWith(BASE) && !/^(data|about|blob):/.test(u));
      if (outside.length) wrong.push("requests to other computers: " + outside.slice(0, 3)); if (p.log.errors.length) wrong.push("script errors: " + p.log.errors.slice(0, 2).join(" / ").slice(0, 400));
      await p.close();
    }
    results.push({ check: name, passed: !wrong.length, seconds: Math.round((Date.now() - t0) / 100) / 10, notes: notes.join("; "), wrong });
    console.log(`${wrong.length ? "FAIL" : "PASS"}  ${name.padEnd(9)} ${String(results.at(-1).seconds).padStart(5)} s  ${notes.join("; ")}${wrong.map(w => "\n        " + w).join("")}`);
  }
  /** Some at a time: the speed alone, and at most two studies, as the server runs two. */
  async function pool(names, at) { const left = [...names]; await Promise.all(Array.from({ length: at }, async () => { while (left.length) await run(left.shift()); })); }
  try {
    await pool(wanted.filter(n => n === "speed"), 1);
    await Promise.all([pool(wanted.filter(n => n !== "speed" && !NEED_SERVER.has(n)), 3), pool(wanted.filter(n => NEED_SERVER.has(n)), 2)]);
  } finally { await browser.close(); }
  const failed = results.filter(r => !r.passed).length;
  console.log(`${results.length - failed} of ${results.length} checks passed in ${Math.round((Date.now() - from) / 1000)} s${served ? "" : ". Checks that need the local server were left out."}`);
  if (OUT) writeFileSync(path.join(OUT, "results.json"), JSON.stringify({ address: BASE, results }, null, 1) + "\n");
  return failed ? 1 : 0;
}

process.exitCode = await main();
