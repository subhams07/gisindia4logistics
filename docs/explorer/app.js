/* GISIndia4Logistics — Zero-Dependency Interactive Web Map Explorer
 * Pure vanilla ES2020 rendering Survey of India vector polygons in SVG.
 * No external libraries, CDNs, fonts, or third-party map tiles.
 */
(() => {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";
  const LAT0_RAD = (22.0 * Math.PI) / 180;
  const COS_LAT0 = Math.cos(LAT0_RAD);
  const SCALE = 26; // px per projected degree before viewBox fitting

  // Koraput × Ganjam cartographic ramps & categorical palettes
  const PALETTE_TEAL_MAROON = ["#1e5468", "#3e5c45", "#8ea06d", "#d99b38", "#c15b47", "#7d2434"];
  const PALETTE_GOOD_HIGH = ["#7d2434", "#c15b47", "#d99b38", "#8ea06d", "#3e5c45", "#1e5468"];
  const PALETTE_POP = ["#efe8d8", "#d6c49d", "#d99b38", "#c15b47", "#9a3b38", "#7d2434"];
  const PALETTE_CONTEST = ["#1e5468", "#4d7c8a", "#9db3a5", "#d99b38", "#c15b47", "#7d2434"];

  const PORT_COLORS = [
    "#1e5468", "#c15b47", "#3e5c45", "#d99b38", "#7d2434",
    "#2f7a8f", "#a36b2c", "#5b7c54", "#8c3d59", "#4f6d9a",
    "#b57b4a", "#2b6b5d", "#9c4b36", "#5e507a", "#7f8f3b",
    "#3a6073", "#c98448", "#4e8074", "#8f5460", "#6c7a3d",
    "#2c4c6b", "#a85242"
  ];

  const OPT_COLORS = ["#1e5468", "#c15b47", "#3e5c45", "#d99b38", "#7d2434"];

  const MODE_COLORS = {
    "Dedicated Freight Corridor (DFC)": "#1e5468",
    "Conventional Rail": "#3e5c45",
    "Road Trucking": "#c15b47",
    "N/A (Island / Isolated)": "#b5ad9c"
  };

  const HUB_LAYERS = [
    { key: "ports", label: "Commercial Ports", color: "#1e5468", shape: "circle", r: 5.5, defaultOn: true },
    { key: "mmlps", label: "MMLPs (NHLML)", color: "#7d2434", shape: "square", r: 4.8, defaultOn: true },
    { key: "icds", label: "ICDs / Dry Ports", color: "#d99b38", shape: "circle", r: 3.6, defaultOn: false },
    { key: "air_cargo", label: "Air Cargo Terminals", color: "#2f7a8f", shape: "circle", r: 3.6, defaultOn: false },
    { key: "icps", label: "ICPs (Land Ports)", color: "#3e5c45", shape: "square", r: 3.5, defaultOn: false },
    { key: "industrial_nodes", label: "Industrial Nodes", color: "#a36b2c", shape: "circle", r: 3.4, defaultOn: false },
    { key: "pm_mitra_parks", label: "PM MITRA Parks", color: "#8c3d59", shape: "square", r: 4.0, defaultOn: false },
    { key: "industrial_estates", label: "Industrial Estates", color: "#5b7c54", shape: "circle", r: 2.0, defaultOn: false },
    { key: "dfc", label: "DFC Corridors", color: "#7d2434", shape: "line", r: 2.2, defaultOn: true }
  ];

  const METRICS = {
    port_h: {
      label: "Nearest Commercial Port (h)", unit: "h", type: "num",
      ramp: PALETTE_TEAL_MAROON, domain: [0, 2, 5, 10, 16, 28], fmt: v => v.toFixed(1) + " h"
    },
    gct_h: {
      label: "Nearest Freight Terminal / GCT (h)", unit: "h", type: "num",
      ramp: PALETTE_TEAL_MAROON, domain: [0, 1.5, 3, 5, 8, 16], fmt: v => v.toFixed(1) + " h"
    },
    icd_h: {
      label: "Nearest ICD / Dry Port (h)", unit: "h", type: "num",
      ramp: PALETTE_TEAL_MAROON, domain: [0, 2, 4, 7, 11, 20], fmt: v => v.toFixed(1) + " h"
    },
    mmlp_h: {
      label: "Nearest MMLP (h)", unit: "h", type: "num",
      ramp: PALETTE_TEAL_MAROON, domain: [0, 2, 4, 7, 11, 20], fmt: v => v.toFixed(1) + " h"
    },
    rail_10pct: {
      label: "Villages within 10 km of Rail (%)", unit: "%", type: "num",
      ramp: PALETTE_GOOD_HIGH, domain: [0, 15, 35, 55, 75, 100], fmt: v => v.toFixed(1) + "%"
    },
    nh_10pct: {
      label: "Villages within 10 km of NH (%)", unit: "%", type: "num",
      ramp: PALETTE_GOOD_HIGH, domain: [0, 20, 40, 60, 80, 100], fmt: v => v.toFixed(1) + "%"
    },
    cost_save_pct: {
      label: "Modal Shift Cost Savings (%)", unit: "%", type: "num",
      ramp: PALETTE_GOOD_HIGH, domain: [0, 10, 22, 34, 46, 60], fmt: v => v.toFixed(1) + "%"
    },
    co2_save_pct: {
      label: "Modal Shift CO₂ Savings (%)", unit: "%", type: "num",
      ramp: PALETTE_GOOD_HIGH, domain: [0, 20, 45, 70, 82, 92], fmt: v => v.toFixed(1) + "%"
    },
    opt_mode: {
      label: "Optimal Freight Mode", type: "mode",
      fmt: v => v || "N/A"
    },
    prim_port: {
      label: "Primary Port Hinterland", type: "port",
      fmt: v => shortPort(v)
    },
    contest: {
      label: "Hinterland Contestability Index", unit: "", type: "num",
      ramp: PALETTE_CONTEST, domain: [0, 0.25, 0.5, 0.7, 0.85, 1.0], fmt: v => v.toFixed(3)
    },
    pop26: {
      label: "Projected 2026 Population", unit: "", type: "num",
      ramp: PALETTE_POP, domain: [50000, 750000, 1500000, 2500000, 4000000, 9000000], fmt: fmtPop
    }
  };

  const KEY_PORT_SHORTS = new Set([
    "Mundra", "Paradip", "Kandla", "JNPT", "Vizhinjam",
    "Visakhapatnam", "Chennai", "Kolkata/Haldia", "Krishnapatnam", "Dhamra"
  ]);

  const ISO_BANDS = {
    24: { fill: "#c15b47", stroke: "#8f3828", opacity: 0.22 },
    12: { fill: "#d99b38", stroke: "#9e6d1c", opacity: 0.26 },
    8:  { fill: "#3e5c45", stroke: "#29402f", opacity: 0.30 },
    4:  { fill: "#1e5468", stroke: "#133a49", opacity: 0.36 }
  };

  // Global state
  const S = {
    data: null,
    mode: "scorecard",
    metric: "port_h",
    selectedDist: null,
    hoveredEl: null,
    // Gravity
    gravityScope: "commercial",
    gravityDisplay: "primary",
    alpha: 0.85,
    beta: 1.65,
    caps: [],
    lastGravity: null,
    // Isochrones & hubs
    isoType: "port",
    isoHub: "",
    isoAll4h: false,
    layerOn: Object.fromEntries(HUB_LAYERS.map(l => [l.key, l.defaultOn])),
    // Optimizer
    optK: 3,
    optObj: "p-median",
    optThresh: 8,
    optWeight: "pop26",
    optState: "",
    lastOpt: null,
    // SVG refs & viewport
    distPaths: [],
    distCentroids: [],
    portColorByName: {},
    portShortByName: {},
    baseBox: { x: 0, y: 0, w: 1000, h: 900 },
    viewBox: { x: 0, y: 0, w: 1000, h: 900 },
    isPanning: false,
    panStart: null,
    didDrag: false
  };

  const $ = id => document.getElementById(id);
  const svgEl = (tag, attrs = {}) => {
    const el = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v !== null && v !== undefined) el.setAttribute(k, String(v));
    }
    return el;
  };

  function proj(lon, lat) {
    return [lon * COS_LAT0 * SCALE, -lat * SCALE];
  }

  function geomToPath(geom) {
    if (!geom) return "";
    const ringToD = ring => {
      let d = "";
      for (let i = 0; i < ring.length; i++) {
        const [x, y] = proj(ring[i][0], ring[i][1]);
        d += (i === 0 ? "M" : "L") + x.toFixed(1) + "," + y.toFixed(1);
      }
      return d + "Z";
    };
    const lineToD = line => {
      let d = "";
      for (let i = 0; i < line.length; i++) {
        const [x, y] = proj(line[i][0], line[i][1]);
        d += (i === 0 ? "M" : "L") + x.toFixed(1) + "," + y.toFixed(1);
      }
      return d;
    };
    if (geom.type === "Polygon") {
      return geom.coordinates.map(ringToD).join("");
    }
    if (geom.type === "MultiPolygon") {
      return geom.coordinates.map(p => p.map(ringToD).join("")).join("");
    }
    if (geom.type === "LineString") {
      return lineToD(geom.coordinates);
    }
    if (geom.type === "MultiLineString") {
      return geom.coordinates.map(lineToD).join("");
    }
    return "";
  }

  function geomCentroid(geom) {
    // Fast bbox-weighted largest-ring centroid in projected SVG coords
    let bestRing = null;
    let bestSpan = -1;
    const inspect = poly => {
      const r = poly[0];
      if (!r || !r.length) return;
      let minx = Infinity, maxx = -Infinity, miny = Infinity, maxy = -Infinity;
      for (let i = 0; i < r.length; i++) {
        const x = r[i][0], y = r[i][1];
        if (x < minx) minx = x;
        if (x > maxx) maxx = x;
        if (y < miny) miny = y;
        if (y > maxy) maxy = y;
      }
      const span = (maxx - minx) * (maxy - miny);
      if (span > bestSpan) {
        bestSpan = span;
        bestRing = r;
      }
    };
    if (geom.type === "Polygon") inspect(geom.coordinates);
    else if (geom.type === "MultiPolygon") geom.coordinates.forEach(inspect);
    if (!bestRing) return [0, 0];
    let sx = 0, sy = 0;
    const n = bestRing.length > 1 ? bestRing.length - 1 : bestRing.length;
    for (let i = 0; i < n; i++) {
      sx += bestRing[i][0];
      sy += bestRing[i][1];
    }
    return proj(sx / n, sy / n);
  }

  function fmtPop(v) {
    if (v === null || v === undefined || !Number.isFinite(v)) return "—";
    if (v >= 1e7) return (v / 1e7).toFixed(2) + " Cr";
    if (v >= 1e5) return (v / 1e5).toFixed(1) + " L";
    if (v >= 1e3) return (v / 1e3).toFixed(0) + "k";
    return String(Math.round(v));
  }

  function fmtInt(v) {
    if (v === null || v === undefined || !Number.isFinite(v)) return "—";
    return Math.round(v).toLocaleString("en-IN");
  }

  function shortPort(name) {
    if (!name) return "N/A";
    return S.portShortByName[name] || name;
  }

  function escapeHtml(s) {
    return String(s ?? "").replace(/[&<>"']/g, ch => (
      { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]
    ));
  }

  function hexToRgb(hex) {
    const h = hex.replace("#", "");
    return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)];
  }

  function interpColor(val, domain, ramp) {
    if (val === null || val === undefined || !Number.isFinite(val)) return getIslandFill();
    if (val <= domain[0]) return ramp[0];
    const last = domain.length - 1;
    if (val >= domain[last]) return ramp[last];
    for (let i = 0; i < last; i++) {
      if (val >= domain[i] && val <= domain[i + 1]) {
        const t = (val - domain[i]) / (domain[i + 1] - domain[i] || 1);
        const a = hexToRgb(ramp[i]);
        const b = hexToRgb(ramp[i + 1]);
        const r = Math.round(a[0] + (b[0] - a[0]) * t);
        const g = Math.round(a[1] + (b[1] - a[1]) * t);
        const bl = Math.round(a[2] + (b[2] - a[2]) * t);
        return `rgb(${r},${g},${bl})`;
      }
    }
    return ramp[last];
  }

  function getIslandFill() {
    return document.documentElement.getAttribute("data-theme") === "dark" ? "#2c383d" : "#e2dac9";
  }

  // ---- Data Loading ----
  async function loadAllData() {
    const files = [
      "meta.json",
      "states.geojson",
      "districts.geojson",
      "hubs.json",
      "dfc.geojson",
      "isochrones_ports.geojson",
      "isochrones_mmlps.geojson",
      "port_matrix_compact.json",
      "mmlp_matrix_compact.json"
    ];
    const results = await Promise.all(
      files.map(f => fetch("data/" + f).then(r => {
        if (!r.ok) throw new Error(`Failed to load data/${f}: HTTP ${r.status}`);
        return r.json();
      }))
    );
    const [meta, states, districts, hubs, dfc, isoPorts, isoMmlps, portMatrix, mmlpMatrix] = results;
    S.data = { meta, states, districts, hubs, dfc, isoPorts, isoMmlps, portMatrix, mmlpMatrix };
    S.alpha = meta.gravity_defaults.alpha;
    S.beta = meta.gravity_defaults.beta;
    S.caps = portMatrix.ports.map(p => p.cap_mt);
    portMatrix.ports.forEach((p, idx) => {
      S.portColorByName[p.name] = PORT_COLORS[idx % PORT_COLORS.length];
      S.portShortByName[p.name] = p.short;
    });
  }

  // ---- Map Rendering ----
  function initMapLayers() {
    const { states, districts, dfc } = S.data;

    // Compute projected bounds of Survey of India states
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    const expand = coords => {
      if (!coords || !coords.length) return;
      if (typeof coords[0] === "number") {
        const [x, y] = proj(coords[0], coords[1]);
        if (x < minX) minX = x;
        if (x > maxX) maxX = x;
        if (y < minY) minY = y;
        if (y > maxY) maxY = y;
      } else {
        for (let i = 0; i < coords.length; i++) expand(coords[i]);
      }
    };
    states.features.forEach(f => expand(f.geometry.coordinates));

    const padX = (maxX - minX) * 0.06;
    const padY = (maxY - minY) * 0.05;
    S.baseBox = { x: minX - padX, y: minY - padY, w: (maxX - minX) + padX * 2, h: (maxY - minY) + padY * 2 };
    S.viewBox = { ...S.baseBox };
    applyViewBox();

    // Graticule (every 5° inside India box)
    const gGrat = $("layer-graticule");
    for (let lon = 65; lon <= 100; lon += 5) {
      const [x1, y1] = proj(lon, 4);
      const [, y2] = proj(lon, 40);
      gGrat.appendChild(svgEl("line", { x1, y1, x2: x1, y2, class: "graticule-line" }));
    }
    for (let lat = 5; lat <= 40; lat += 5) {
      const [x1, y1] = proj(65, lat);
      const [x2] = proj(100, lat);
      gGrat.appendChild(svgEl("line", { x1, y1, x2, y2: y1, class: "graticule-line" }));
    }

    // Districts (780)
    const gDist = $("layer-districts");
    const fragD = document.createDocumentFragment();
    S.distPaths = [];
    S.distCentroids = [];
    districts.features.forEach((feat, idx) => {
      const path = svgEl("path", {
        d: geomToPath(feat.geometry),
        class: "district-path",
        "data-idx": idx
      });
      path.addEventListener("mousemove", e => onDistrictHover(e, idx));
      path.addEventListener("mouseleave", hideTooltip);
      path.addEventListener("click", () => {
        if (!S.didDrag) selectDistrict(idx);
      });
      S.distPaths.push(path);
      S.distCentroids.push(geomCentroid(feat.geometry));
      fragD.appendChild(path);
    });
    gDist.appendChild(fragD);

    // States (36)
    const gStates = $("layer-states");
    const fragS = document.createDocumentFragment();
    states.features.forEach(feat => {
      fragS.appendChild(svgEl("path", { d: geomToPath(feat.geometry), class: "state-path" }));
    });
    gStates.appendChild(fragS);

    // DFC lines (3)
    const gDfc = $("layer-dfc");
    dfc.features.forEach(feat => {
      const p = feat.properties;
      const stroke = p.corridor === "WDFC" ? "#7d2434" : p.corridor === "EDFC" ? "#1e5468" : "#d99b38";
      const path = svgEl("path", { d: geomToPath(feat.geometry), class: "dfc-path", stroke });
      path.addEventListener("mousemove", e => {
        showTooltip(e, p.name, p.corridor + " · " + (p.status || ""), `${p.length_km} km mapped (official ${p.official_km} km)`);
      });
      path.addEventListener("mouseleave", hideTooltip);
      gDfc.appendChild(path);
    });

    bindPanZoom();
  }

  function applyViewBox() {
    const vb = S.viewBox;
    $("india-map").setAttribute("viewBox", `${vb.x.toFixed(1)} ${vb.y.toFixed(1)} ${vb.w.toFixed(1)} ${vb.h.toFixed(1)}`);
  }

  function zoomBy(factor, clientX, clientY) {
    const svg = $("india-map");
    const rect = svg.getBoundingClientRect();
    const rx = clientX !== undefined ? (clientX - rect.left) / rect.width : 0.5;
    const ry = clientY !== undefined ? (clientY - rect.top) / rect.height : 0.5;
    const vb = S.viewBox;
    const newW = Math.max(S.baseBox.w * 0.08, Math.min(S.baseBox.w * 1.8, vb.w * factor));
    const newH = Math.max(S.baseBox.h * 0.08, Math.min(S.baseBox.h * 1.8, vb.h * factor));
    const anchorX = vb.x + vb.w * rx;
    const anchorY = vb.y + vb.h * ry;
    S.viewBox = { x: anchorX - newW * rx, y: anchorY - newH * ry, w: newW, h: newH };
    applyViewBox();
  }

  function resetView() {
    S.viewBox = { ...S.baseBox };
    applyViewBox();
  }

  function bindPanZoom() {
    const svg = $("india-map");
    svg.addEventListener("wheel", e => {
      e.preventDefault();
      zoomBy(e.deltaY > 0 ? 1.18 : 0.84, e.clientX, e.clientY);
    }, { passive: false });

    const startPan = (x, y) => {
      S.isPanning = true;
      S.didDrag = false;
      S.panStart = { x, y, vb: { ...S.viewBox } };
      svg.classList.add("panning");
    };
    const movePan = (x, y) => {
      if (!S.isPanning) return;
      const dx = x - S.panStart.x;
      const dy = y - S.panStart.y;
      if (Math.hypot(dx, dy) > 4) S.didDrag = true;
      const rect = svg.getBoundingClientRect();
      // Preserve aspect ratio mapping (meet)
      const scale = Math.max(S.panStart.vb.w / rect.width, S.panStart.vb.h / rect.height);
      S.viewBox.x = S.panStart.vb.x - dx * scale;
      S.viewBox.y = S.panStart.vb.y - dy * scale;
      applyViewBox();
    };
    const endPan = () => {
      S.isPanning = false;
      svg.classList.remove("panning");
    };

    svg.addEventListener("mousedown", e => {
      if (e.button === 0) startPan(e.clientX, e.clientY);
    });
    window.addEventListener("mousemove", e => movePan(e.clientX, e.clientY));
    window.addEventListener("mouseup", endPan);

    svg.addEventListener("touchstart", e => {
      if (e.touches.length === 1) startPan(e.touches[0].clientX, e.touches[0].clientY);
    }, { passive: true });
    svg.addEventListener("touchmove", e => {
      if (e.touches.length === 1 && S.isPanning) movePan(e.touches[0].clientX, e.touches[0].clientY);
    }, { passive: true });
    svg.addEventListener("touchend", endPan);

    $("zoom-in").addEventListener("click", () => zoomBy(0.76));
    $("zoom-out").addEventListener("click", () => zoomBy(1.32));
    $("zoom-reset").addEventListener("click", resetView);
  }

  // ---- Tooltip ----
  function showTooltip(e, title, sub, val) {
    const tt = $("map-tooltip");
    tt.innerHTML = `<div class="tt-title">${escapeHtml(title)}</div>` +
      (sub ? `<div class="tt-sub">${escapeHtml(sub)}</div>` : "") +
      (val ? `<div class="tt-val">${escapeHtml(val)}</div>` : "");
    tt.classList.remove("hidden");
    const pad = 14;
    let x = e.clientX + pad;
    let y = e.clientY + pad;
    const w = tt.offsetWidth || 220;
    const h = tt.offsetHeight || 64;
    if (x + w > window.innerWidth - 10) x = e.clientX - w - pad;
    if (y + h > window.innerHeight - 10) y = e.clientY - h - pad;
    tt.style.left = x + "px";
    tt.style.top = y + "px";
  }

  function hideTooltip() {
    $("map-tooltip").classList.add("hidden");
  }

  function onDistrictHover(e, idx) {
    const p = S.data.districts.features[idx].properties;
    let val = "";
    if (S.mode === "scorecard") {
      const m = METRICS[S.metric];
      const raw = p[S.metric];
      val = raw === null || raw === undefined ? "Island / N/A" : m.fmt(raw);
    } else if (S.mode === "gravity" && S.lastGravity) {
      const r = S.lastGravity.rows[idx];
      if (!r) val = "Island / Unreachable";
      else val = `${shortPort(r.p1)} (${r.prob1.toFixed(1)}%) · ${r.t1.toFixed(1)} h · CI ${r.ci.toFixed(2)}`;
    } else if (S.mode === "optimizer" && S.lastOpt) {
      const a = S.lastOpt.assign[idx];
      if (a < 0) val = p.is_island ? "Island / Isolated" : "Outside filter";
      else {
        const hub = S.data.mmlpMatrix.mmlps[S.lastOpt.chosen[a]];
        val = `Assigned: ${hub.short} (${S.lastOpt.dist[idx].toFixed(1)} h)`;
      }
    } else {
      val = p.port_h !== null ? `Port: ${p.port_h.toFixed(1)} h · MMLP: ${p.mmlp_h !== null ? p.mmlp_h.toFixed(1) + " h" : "—"}` : "Island / N/A";
    }
    showTooltip(e, p.district, p.state, val);
  }

  // ---- Mode 1: Districts & Scorecard ----
  function renderScorecard() {
    const m = METRICS[S.metric];
    const feats = S.data.districts.features;
    const islandFill = getIslandFill();
    const numVals = [];

    for (let i = 0; i < feats.length; i++) {
      const p = feats[i].properties;
      let fill = islandFill;
      if (m.type === "num") {
        const v = p[S.metric];
        if (!p.is_island && v !== null && v !== undefined && Number.isFinite(v)) {
          fill = interpColor(v, m.domain, m.ramp);
          numVals.push(v);
        } else if (S.metric === "pop26" && v !== null && Number.isFinite(v)) {
          fill = interpColor(v, m.domain, m.ramp);
          numVals.push(v);
        }
      } else if (m.type === "mode") {
        fill = MODE_COLORS[p.opt_mode] || islandFill;
      } else if (m.type === "port") {
        fill = (!p.is_island && p.prim_port && S.portColorByName[p.prim_port]) ? S.portColorByName[p.prim_port] : islandFill;
      }
      S.distPaths[i].setAttribute("fill", fill);
    }

    // KPIs & Legend
    const kpiBox = $("scorecard-kpis");
    const legBox = $("scorecard-legend");
    if (m.type === "num" && numVals.length) {
      numVals.sort((a, b) => a - b);
      const med = numVals[Math.floor(numVals.length / 2)];
      const minV = numVals[0];
      const maxV = numVals[numVals.length - 1];
      kpiBox.innerHTML =
        `<div class="kpi-box"><div class="k-label">Min</div><div class="k-val">${m.fmt(minV)}</div></div>` +
        `<div class="kpi-box"><div class="k-label">Median</div><div class="k-val">${m.fmt(med)}</div></div>` +
        `<div class="kpi-box"><div class="k-label">Max</div><div class="k-val">${m.fmt(maxV)}</div></div>`;
      const grad = `linear-gradient(90deg, ${m.ramp.join(", ")})`;
      const ticks = [m.domain[0], m.domain[2], m.domain[4], m.domain[5]].map(t => `<span>${m.fmt(t)}</span>`).join("");
      legBox.innerHTML =
        `<div class="legend-title">${escapeHtml(m.label)}</div>` +
        `<div class="legend-ramp" style="background:${grad}"></div>` +
        `<div class="legend-ticks">${ticks}</div>`;
    } else if (m.type === "mode") {
      const counts = {};
      feats.forEach(f => {
        const k = f.properties.opt_mode || "N/A";
        counts[k] = (counts[k] || 0) + 1;
      });
      kpiBox.innerHTML =
        `<div class="kpi-box"><div class="k-label">DFC</div><div class="k-val">${counts["Dedicated Freight Corridor (DFC)"] || 0}</div></div>` +
        `<div class="kpi-box"><div class="k-label">Rail</div><div class="k-val">${counts["Conventional Rail"] || 0}</div></div>` +
        `<div class="kpi-box"><div class="k-label">Road</div><div class="k-val">${counts["Road Trucking"] || 0}</div></div>`;
      legBox.innerHTML =
        `<div class="legend-title">Optimal Mode (Districts)</div><div class="legend-cats">` +
        Object.entries(MODE_COLORS).map(([lbl, c]) =>
          `<div class="cat-item" title="${escapeHtml(lbl)}"><span class="cat-dot" style="background:${c}"></span>${escapeHtml(lbl.replace("Dedicated Freight Corridor (DFC)", "DFC").replace("Conventional Rail", "Rail").replace("Road Trucking", "Road").replace("N/A (Island / Isolated)", "Island"))}</div>`
        ).join("") + `</div>`;
    } else if (m.type === "port") {
      const counts = {};
      feats.forEach(f => {
        const k = f.properties.prim_port;
        if (!f.properties.is_island && k && S.portColorByName[k]) counts[k] = (counts[k] || 0) + 1;
      });
      const top = Object.entries(counts).sort((a, b) => b[1] - a[1]);
      kpiBox.innerHTML =
        `<div class="kpi-box"><div class="k-label">Ports</div><div class="k-val">${top.length}</div></div>` +
        `<div class="kpi-box"><div class="k-label">Top</div><div class="k-val" style="font-size:12px">${escapeHtml(shortPort(top[0]?.[0]))}</div></div>` +
        `<div class="kpi-box"><div class="k-label">Share</div><div class="k-val">${top[0]?.[1] || 0} dist.</div></div>`;
      legBox.innerHTML =
        `<div class="legend-title">Primary Port (Top 10 by Districts)</div><div class="legend-cats">` +
        top.slice(0, 10).map(([nm, cnt]) =>
          `<div class="cat-item" title="${escapeHtml(nm)}"><span class="cat-dot" style="background:${S.portColorByName[nm]}"></span>${escapeHtml(shortPort(nm))} (${cnt})</div>`
        ).join("") + `</div>`;
    }

    setCaption(m.label, "780 LGD districts · Survey of India vector polygons");
    clearOverlays();
  }

  // ---- District Search (alias-aware) ----
  function initSearch() {
    const input = $("district-search");
    const box = $("search-results");
    const feats = S.data.districts.features;
    const aliases = S.data.meta.aliases || [];

    const aliasMap = new Map();
    aliases.forEach(al => {
      const key = al.s.trim().toLowerCase() + "|" + al.d.trim().toLowerCase();
      if (!aliasMap.has(key)) aliasMap.set(key, []);
      aliasMap.get(key).push(al.a);
    });

    const index = feats.map((f, idx) => {
      const p = f.properties;
      const key = p.state.trim().toLowerCase() + "|" + p.district.trim().toLowerCase();
      const als = aliasMap.get(key) || [];
      return {
        idx,
        district: p.district,
        state: p.state,
        code: p.code !== null ? String(p.code) : "",
        aliases: als,
        hay: (p.district + " " + p.state + " " + als.join(" ") + " " + (p.code || "")).toLowerCase()
      };
    });

    const run = () => {
      const q = input.value.trim().toLowerCase();
      if (!q) {
        box.classList.add("hidden");
        box.innerHTML = "";
        return;
      }
      const matches = [];
      for (const item of index) {
        if (item.hay.includes(q)) {
          let score = 3;
          if (item.district.toLowerCase() === q || item.aliases.some(a => a.toLowerCase() === q)) score = 0;
          else if (item.district.toLowerCase().startsWith(q) || item.aliases.some(a => a.toLowerCase().startsWith(q))) score = 1;
          else if (item.district.toLowerCase().includes(q)) score = 2;
          matches.push({ item, score });
        }
      }
      matches.sort((a, b) => a.score - b.score || a.item.district.localeCompare(b.item.district));
      if (!matches.length) {
        box.innerHTML = `<div class="search-item"><span class="s-state">No matching district found</span></div>`;
        box.classList.remove("hidden");
        return;
      }
      box.innerHTML = matches.slice(0, 12).map(({ item }) => {
        const matchedAlias = item.aliases.find(a => a.toLowerCase().includes(q));
        return `<button class="search-item" type="button" data-idx="${item.idx}">` +
          `<div><div class="s-name">${escapeHtml(item.district)}</div><div class="s-state">${escapeHtml(item.state)}</div></div>` +
          (matchedAlias ? `<span class="s-alias">${escapeHtml(matchedAlias)}</span>` : "") +
          `</button>`;
      }).join("");
      box.classList.remove("hidden");
      box.querySelectorAll(".search-item[data-idx]").forEach(btn => {
        btn.addEventListener("click", () => {
          const idx = Number(btn.getAttribute("data-idx"));
          box.classList.add("hidden");
          input.value = feats[idx].properties.district;
          selectDistrict(idx, true);
        });
      });
    };

    input.addEventListener("input", run);
    input.addEventListener("focus", run);
    document.addEventListener("click", e => {
      if (!e.target.closest(".search-wrap")) box.classList.add("hidden");
    });
  }

  // ---- District Detail Drawer ----
  function computeDistrictTopPorts(idx) {
    const pm = S.data.portMatrix;
    const tRow = pm.t[idx];
    const items = [];
    let total = 0;
    const scope = S.mode === "gravity" ? S.gravityScope : "commercial";
    const alpha = S.mode === "gravity" ? S.alpha : S.data.meta.gravity_defaults.alpha;
    const beta = S.mode === "gravity" ? S.beta : S.data.meta.gravity_defaults.beta;
    const caps = S.mode === "gravity" ? S.caps : pm.ports.map(p => p.cap_mt);
    for (let j = 0; j < pm.ports.length; j++) {
      const p = pm.ports[j];
      if (scope === "major" && !p.major) continue;
      const hrs = tRow[j];
      if (hrs === null || hrs === undefined || hrs <= 0) continue;
      const u = Math.pow(caps[j], alpha) / Math.pow(hrs / 5.0, beta);
      if (Number.isFinite(u) && u > 0) {
        items.push({ name: p.name, short: p.short, hrs, u, color: S.portColorByName[p.name] });
        total += u;
      }
    }
    if (!total) return [];
    items.sort((a, b) => b.u - a.u);
    return items.slice(0, 4).map(it => ({ ...it, prob: (it.u / total) * 100 }));
  }

  function selectDistrict(idx, panTo = false) {
    S.selectedDist = idx;
    const feat = S.data.districts.features[idx];
    const p = feat.properties;

    // Highlight outline
    const gSel = $("layer-selected");
    gSel.innerHTML = "";
    gSel.appendChild(svgEl("path", { d: geomToPath(feat.geometry), class: "selected-path" }));

    if (panTo) {
      const [cx, cy] = S.distCentroids[idx];
      const targetW = Math.min(S.viewBox.w, S.baseBox.w * 0.42);
      const targetH = targetW * (S.baseBox.h / S.baseBox.w);
      S.viewBox = { x: cx - targetW / 2, y: cy - targetH / 2, w: targetW, h: targetH };
      applyViewBox();
    }

    $("drawer-kicker").textContent = p.code !== null ? `District · LGD ${p.code}` : "District (no LGD code)";
    $("drawer-title").innerHTML = escapeHtml(p.district) + (p.is_island ? `<span class="island-badge">Island</span>` : "");
    $("drawer-sub").textContent = `${p.state} · Pop 2026 est.: ${fmtPop(p.pop26)} (2011: ${fmtPop(p.pop11)})`;

    const fmtH = v => (v === null || v === undefined ? "—" : v.toFixed(1) + " h");
    const fmtPct = v => (v === null || v === undefined ? "—" : v.toFixed(1) + "%");
    const fmtRs = v => (v === null || v === undefined ? "—" : "₹" + fmtInt(v));

    const maxCost = Math.max(p.road_cost || 0, p.rail_cost || 0, p.dfc_cost || 0, 1);
    const maxCo2 = Math.max(p.road_co2 || 0, p.rail_co2 || 0, p.dfc_co2 || 0, 1);
    const topPorts = p.is_island ? [] : computeDistrictTopPorts(idx);

    const makeBar = (lbl, val, max, color, text) =>
      `<div class="bar-row"><span class="bar-label">${escapeHtml(lbl)}</span>` +
      `<div class="bar-track"><div class="bar-fill" style="width:${val ? Math.max(3, (val / max) * 100) : 0}%;background:${color}"></div></div>` +
      `<span class="bar-num">${escapeHtml(text)}</span></div>`;

    let html = `<div class="metric-grid">` +
      `<div class="metric-tile"><div class="m-k">Nearest Port</div><div class="m-v">${fmtH(p.port_h)}</div><div class="m-sub">${escapeHtml(shortPort(p.port_name))}${p.port_km ? " · " + p.port_km + " km" : ""}</div></div>` +
      `<div class="metric-tile"><div class="m-k">Nearest MMLP</div><div class="m-v">${fmtH(p.mmlp_h)}</div><div class="m-sub">NH access: ${p.nh_km !== null ? p.nh_km + " km" : "—"}</div></div>` +
      `<div class="metric-tile"><div class="m-k">Freight Terminal</div><div class="m-v">${fmtH(p.gct_h)}</div><div class="m-sub">ICD: ${fmtH(p.icd_h)}</div></div>` +
      `<div class="metric-tile"><div class="m-k">Village &lt;10 km</div><div class="m-v">${fmtPct(p.rail_10pct)}</div><div class="m-sub">Rail · NH: ${fmtPct(p.nh_10pct)}</div></div>` +
      `</div>`;

    if (!p.is_island && p.opt_mode) {
      html += `<div class="drawer-section">` +
        `<h4>Modelled Freight Cost (₹ / tonne)</h4>` +
        `<span class="mode-badge">Optimal: ${escapeHtml(p.opt_mode)}${p.cost_save_pct !== null ? " · Save " + p.cost_save_pct.toFixed(1) + "%" : ""}</span>` +
        `<div class="bar-list">` +
        makeBar("Road", p.road_cost, maxCost, "#c15b47", fmtRs(p.road_cost)) +
        makeBar("Conv. Rail", p.rail_cost, maxCost, "#3e5c45", fmtRs(p.rail_cost)) +
        (p.dfc_cost !== null ? makeBar("DFC", p.dfc_cost, maxCost, "#1e5468", fmtRs(p.dfc_cost)) : "") +
        `</div></div>`;

      html += `<div class="drawer-section">` +
        `<h4>Emissions (kg CO₂ / tonne)${p.co2_save_pct !== null ? " · −" + p.co2_save_pct.toFixed(1) + "%" : ""}</h4>` +
        `<div class="bar-list">` +
        makeBar("Road", p.road_co2, maxCo2, "#c15b47", p.road_co2 !== null ? p.road_co2.toFixed(0) + " kg" : "—") +
        makeBar("Conv. Rail", p.rail_co2, maxCo2, "#3e5c45", p.rail_co2 !== null ? p.rail_co2.toFixed(0) + " kg" : "—") +
        (p.dfc_co2 !== null ? makeBar("DFC", p.dfc_co2, maxCo2, "#1e5468", p.dfc_co2.toFixed(0) + " kg") : "") +
        `</div>` +
        (p.co2_save_kg !== null ? `<p class="micro-note mt-xs">Potential savings vs road: <strong>${p.co2_save_kg.toFixed(1)} kg CO₂/tonne</strong></p>` : "") +
        `</div>`;
    }

    if (topPorts.length) {
      html += `<div class="drawer-section">` +
        `<h4>Huff Port Probabilities (${S.mode === "gravity" ? "Live " + (S.gravityScope === "major" ? "12" : "22") + "-port" : "Stage 4 22-port"})</h4>` +
        `<div class="bar-list">` +
        topPorts.map(tp => makeBar(tp.short, tp.prob, 100, tp.color, `${tp.prob.toFixed(1)}%`)).join("") +
        `</div>` +
        `<p class="micro-note mt-xs">Contestability index: <strong>${p.contest !== null ? p.contest.toFixed(3) : "—"}</strong> · ${escapeHtml(p.hinterland || "")}</p>` +
        `</div>`;
    }

    $("drawer-body").innerHTML = html;
    $("detail-drawer").classList.remove("hidden");
  }

  // ---- Mode 2: Live Port Gravity ----
  function buildPortSliders() {
    const pm = S.data.portMatrix;
    const keyWrap = $("key-port-sliders");
    const otherWrap = $("other-port-sliders");
    keyWrap.innerHTML = "";
    otherWrap.innerHTML = "";

    pm.ports.forEach((p, idx) => {
      const row = document.createElement("div");
      row.className = "port-slider-row";
      row.dataset.portIdx = String(idx);
      const maxCap = Math.max(100, Math.ceil(p.cap_mt * 2.5 / 10) * 10);
      row.innerHTML =
        `<div class="port-slider-head">` +
        `<span class="port-slider-name"><span class="cat-dot" style="background:${S.portColorByName[p.name]}"></span>${escapeHtml(p.short)}${p.major ? "" : " <span class='micro-note'>(NM)</span>"}</span>` +
        `<span class="port-slider-val" id="cap-val-${idx}">${p.cap_mt.toFixed(1)} MMT</span>` +
        `</div>` +
        `<input type="range" id="cap-sl-${idx}" min="1" max="${maxCap}" step="0.5" value="${p.cap_mt}">`;
      const input = row.querySelector("input");
      input.addEventListener("input", () => {
        const v = Number(input.value);
        S.caps[idx] = v;
        $(`cap-val-${idx}`).textContent = v.toFixed(1) + " MMT";
        if (S.mode === "gravity") runGravity();
      });
      if (KEY_PORT_SHORTS.has(p.short)) keyWrap.appendChild(row);
      else otherWrap.appendChild(row);
    });
  }

  function syncPortSliderVisibility() {
    const pm = S.data.portMatrix;
    document.querySelectorAll(".port-slider-row[data-port-idx]").forEach(row => {
      const idx = Number(row.dataset.portIdx);
      const hide = S.gravityScope === "major" && !pm.ports[idx].major;
      row.classList.toggle("hidden", hide);
    });
  }

  function runGravity() {
    const t0 = performance.now();
    const pm = S.data.portMatrix;
    const feats = S.data.districts.features;
    const nDist = feats.length;
    const nPort = pm.ports.length;
    const alpha = S.alpha;
    const beta = S.beta;
    const majorOnly = S.gravityScope === "major";

    // Precompute active port indices and cap^alpha
    const activeIdx = [];
    const capPow = new Float64Array(nPort);
    for (let j = 0; j < nPort; j++) {
      if (majorOnly && !pm.ports[j].major) continue;
      activeIdx.push(j);
      capPow[j] = Math.pow(S.caps[j], alpha);
    }

    const popCaptured = new Float64Array(nPort);
    const distCaptured = new Int32Array(nPort);
    let totalPop = 0;
    const rows = new Array(nDist);
    const islandFill = getIslandFill();

    for (let i = 0; i < nDist; i++) {
      const props = feats[i].properties;
      if (props.is_island) {
        rows[i] = null;
        S.distPaths[i].setAttribute("fill", islandFill);
        continue;
      }
      const tRow = pm.t[i];
      let sumU = 0;
      let u1 = -1, u2 = -1, j1 = -1, t1 = 0;
      for (let k = 0; k < activeIdx.length; k++) {
        const j = activeIdx[k];
        const hrs = tRow[j];
        if (hrs === null || hrs === undefined || hrs <= 0) continue;
        const u = capPow[j] / Math.pow(hrs / 5.0, beta);
        if (!Number.isFinite(u) || u <= 0) continue;
        sumU += u;
        if (u > u1) {
          u2 = u1;
          u1 = u;
          j1 = j;
          t1 = hrs;
        } else if (u > u2) {
          u2 = u;
        }
      }
      if (j1 < 0 || sumU <= 0) {
        rows[i] = null;
        S.distPaths[i].setAttribute("fill", islandFill);
        continue;
      }
      const prob1 = (u1 / sumU) * 100;
      const prob2 = u2 > 0 ? (u2 / sumU) * 100 : 0;
      const ci = Math.max(0, Math.min(1, 1 - (prob1 - prob2) / 100));
      const pop = props.pop26 || props.pop11 || 0;
      rows[i] = { j1, p1: pm.ports[j1].name, prob1, t1, ci };
      popCaptured[j1] += pop;
      distCaptured[j1] += 1;
      totalPop += pop;

      let fill = islandFill;
      if (S.gravityDisplay === "primary") {
        fill = PORT_COLORS[j1 % PORT_COLORS.length];
      } else if (S.gravityDisplay === "contest") {
        fill = interpColor(ci, [0, 0.25, 0.5, 0.7, 0.85, 1.0], PALETTE_CONTEST);
      } else {
        fill = interpColor(prob1, [15, 30, 45, 60, 75, 95], PALETTE_TEAL_MAROON);
      }
      S.distPaths[i].setAttribute("fill", fill);
    }

    const ms = performance.now() - t0;
    S.lastGravity = { rows, popCaptured, distCaptured, totalPop };
    $("gravity-perf").textContent = `${ms.toFixed(1)} ms`;
    $("gravity-total-label").textContent = fmtPop(totalPop);

    const ranked = activeIdx
      .map(j => ({ j, port: pm.ports[j], pop: popCaptured[j], dists: distCaptured[j] }))
      .sort((a, b) => b.pop - a.pop);
    const maxP = ranked[0]?.pop || 1;
    $("gravity-bars").innerHTML = ranked.slice(0, 12).map(it =>
      `<div class="bar-row" title="${escapeHtml(it.port.name)}: ${it.dists} districts">` +
      `<span class="bar-label">${escapeHtml(it.port.short)}</span>` +
      `<div class="bar-track"><div class="bar-fill" style="width:${Math.max(1, (it.pop / maxP) * 100)}%;background:${PORT_COLORS[it.j % PORT_COLORS.length]}"></div></div>` +
      `<span class="bar-num">${totalPop ? ((it.pop / totalPop) * 100).toFixed(1) : "0.0"}%</span>` +
      `</div>`
    ).join("");

    syncPortSliderVisibility();
    clearOverlays();
    renderHubMarkers(true); // show active ports
    setCaption(
      `Live Huff Gravity · ${majorOnly ? "12 Major Ports" : "22 Commercial Ports"}`,
      `α = ${alpha.toFixed(2)}, β = ${beta.toFixed(2)} · computed in ${ms.toFixed(1)} ms`
    );
    if (S.selectedDist !== null && !$("detail-drawer").classList.contains("hidden")) {
      selectDistrict(S.selectedDist);
    }
  }

  function resetGravity() {
    S.alpha = S.data.meta.gravity_defaults.alpha;
    S.beta = S.data.meta.gravity_defaults.beta;
    $("slider-alpha").value = String(S.alpha);
    $("slider-beta").value = String(S.beta);
    $("val-alpha").textContent = S.alpha.toFixed(2);
    $("val-beta").textContent = S.beta.toFixed(2);
    S.data.portMatrix.ports.forEach((p, idx) => {
      S.caps[idx] = p.cap_mt;
      const sl = $(`cap-sl-${idx}`);
      if (sl) sl.value = String(p.cap_mt);
      const val = $(`cap-val-${idx}`);
      if (val) val.textContent = p.cap_mt.toFixed(1) + " MMT";
    });
    runGravity();
  }

  // ---- Mode 3: Isochrones & Hubs ----
  function buildHubLayerToggles() {
    const wrap = $("hub-layer-toggles");
    wrap.innerHTML = "";
    HUB_LAYERS.forEach(def => {
      const count = def.key === "dfc" ? S.data.dfc.features.length : (S.data.hubs[def.key]?.length || 0);
      const row = document.createElement("div");
      row.className = "layer-row";
      row.innerHTML =
        `<label class="layer-left">` +
        `<input type="checkbox" id="chk-layer-${def.key}" ${S.layerOn[def.key] ? "checked" : ""}>` +
        `<span class="layer-sym ${def.shape}" style="background:${def.color}"></span>` +
        `<span>${escapeHtml(def.label)}</span>` +
        `</label>` +
        `<span class="layer-count">${count}</span>`;
      row.querySelector("input").addEventListener("change", e => {
        S.layerOn[def.key] = e.target.checked;
        if (S.mode === "isochrones") renderIsochronesMode();
      });
      wrap.appendChild(row);
    });
  }

  function populateIsoHubSelect() {
    const sel = $("iso-hub-select");
    const src = S.isoType === "port" ? S.data.isoPorts : S.data.isoMmlps;
    const hubs = [...new Set(src.features.map(f => f.properties.hub))].sort((a, b) => a.localeCompare(b));
    sel.innerHTML = `<option value="">— Select ${S.isoType === "port" ? "port" : "MMLP"} —</option>` +
      hubs.map(h => `<option value="${escapeHtml(h)}">${escapeHtml(h)}</option>`).join("");
    if (!hubs.includes(S.isoHub)) {
      S.isoHub = hubs[0] || "";
    }
    sel.value = S.isoHub;
    $("iso-24-swatch").classList.toggle("hidden", S.isoType === "mmlp");
  }

  function renderIsochronesMode() {
    // Muted neutral base map so catchments & hubs pop clearly
    const baseFill = document.documentElement.getAttribute("data-theme") === "dark" ? "#202b30" : "#e9e2d2";
    for (let i = 0; i < S.distPaths.length; i++) {
      S.distPaths[i].setAttribute("fill", baseFill);
    }
    clearOverlays();

    const gIso = $("layer-isochrones");
    const src = S.isoType === "port" ? S.data.isoPorts : S.data.isoMmlps;
    let feats;
    if (S.isoAll4h) {
      feats = src.features.filter(f => Number(f.properties.h) === 4);
    } else if (S.isoHub) {
      feats = src.features.filter(f => f.properties.hub === S.isoHub)
        .sort((a, b) => Number(b.properties.h) - Number(a.properties.h)); // outer to inner
    } else {
      feats = [];
    }
    const frag = document.createDocumentFragment();
    feats.forEach(f => {
      const band = ISO_BANDS[Number(f.properties.h)] || ISO_BANDS[4];
      frag.appendChild(svgEl("path", {
        d: geomToPath(f.geometry),
        class: "iso-path",
        fill: band.fill,
        "fill-opacity": band.opacity,
        stroke: band.stroke
      }));
    });
    gIso.appendChild(frag);

    $("layer-dfc").style.display = S.layerOn.dfc ? "" : "none";
    renderHubMarkers(false);
    setCaption(
      S.isoAll4h ? `All 4 h ${S.isoType === "port" ? "Port" : "MMLP"} Catchments` : (S.isoHub || "Hub Overlay View"),
      "Approximate highway catchments · click any hub marker for details"
    );
  }

  function renderHubMarkers(gravityOnlyPorts = false) {
    const gHubs = $("layer-hubs");
    gHubs.innerHTML = "";
    const frag = document.createDocumentFragment();

    const drawList = gravityOnlyPorts ? [HUB_LAYERS[0]] : HUB_LAYERS.filter(l => l.key !== "dfc" && S.layerOn[l.key]);
    // Draw estates first (underneath), ports/mmlps on top
    const ordered = [...drawList].reverse();
    ordered.forEach(def => {
      const list = S.data.hubs[def.key] || [];
      list.forEach((h, idx) => {
        if (gravityOnlyPorts && S.gravityScope === "major" && !h.major) return;
        const [x, y] = proj(h.lon, h.lat);
        const fill = gravityOnlyPorts ? (S.portColorByName[h.name] || def.color) : def.color;
        let el;
        if (def.shape === "square") {
          const s = def.r * 1.7;
          el = svgEl("rect", {
            x: (x - s / 2).toFixed(1), y: (y - s / 2).toFixed(1),
            width: s.toFixed(1), height: s.toFixed(1), rx: "1.2",
            fill, class: "hub-marker"
          });
        } else {
          el = svgEl("circle", {
            cx: x.toFixed(1), cy: y.toFixed(1), r: def.r,
            fill, class: "hub-marker"
          });
        }
        el.addEventListener("mousemove", e => {
          const sub = [h.state, h.unlocode || h.code || h.corridor].filter(Boolean).join(" · ");
          const val = h.cap_mt ? `${h.cap_mt} MMT baseline (${h.major ? "Major" : "Non-major"})` :
            h.area_sqkm ? `${h.area_sqkm} km²` : (h.city || h.estate_type || "");
          showTooltip(e, h.name, sub, val);
        });
        el.addEventListener("mouseleave", hideTooltip);
        el.addEventListener("click", e => {
          e.stopPropagation();
          showHubDrawer(def, h);
        });
        frag.appendChild(el);
      });
    });
    gHubs.appendChild(frag);
  }

  function showHubDrawer(def, h) {
    $("drawer-kicker").textContent = def.label;
    $("drawer-title").textContent = h.name;
    $("drawer-sub").textContent = [h.city, h.state].filter(Boolean).join(", ");
    const tiles = [];
    if (h.code) tiles.push(["Hub Code", h.code]);
    if (h.unlocode) tiles.push(["UN/LOCODE", h.unlocode]);
    if (h.cap_mt) tiles.push(["Baseline Cap.", h.cap_mt + " MMT"]);
    if (h.hub_type) tiles.push(["Type", h.hub_type === "major_port" ? "Major (IPA)" : "Non-major"]);
    if (h.precision) tiles.push(["Coord. Precision", h.precision]);
    if (h.estate_type) tiles.push(["Estate Type", h.estate_type]);
    if (h.area_sqkm) tiles.push(["Area", h.area_sqkm + " km²"]);
    if (h.area_acres) tiles.push(["Area", fmtInt(h.area_acres) + " acres"]);
    if (h.corridor) tiles.push(["Corridor", h.corridor]);
    if (h.status) tiles.push(["Status", h.status]);
    tiles.push(["Coords (4326)", `${h.lat.toFixed(4)}, ${h.lon.toFixed(4)}`]);

    let html = `<div class="metric-grid">` +
      tiles.map(([k, v]) => `<div class="metric-tile"><div class="m-k">${escapeHtml(k)}</div><div class="m-v" style="font-size:12px">${escapeHtml(v)}</div></div>`).join("") +
      `</div>`;

    if (def.key === "ports" || def.key === "mmlps") {
      html += `<button class="primary-btn" id="btn-view-hub-iso" type="button">Show Drive-Time Isochrone</button>`;
    }
    $("drawer-body").innerHTML = html;
    $("detail-drawer").classList.remove("hidden");

    const isoBtn = $("btn-view-hub-iso");
    if (isoBtn) {
      isoBtn.addEventListener("click", () => {
        S.isoType = def.key === "ports" ? "port" : "mmlp";
        S.isoHub = h.name;
        S.isoAll4h = false;
        $("chk-all-4h").checked = false;
        document.querySelectorAll("[data-isotype]").forEach(b => b.classList.toggle("active", b.dataset.isotype === S.isoType));
        populateIsoHubSelect();
        switchMode("isochrones");
      });
    }
  }

  // ---- Mode 4: Hub Site Optimizer (Greedy + Teitz-Bart 1-swap) ----
  function populateOptStates() {
    const states = [...new Set(S.data.districts.features
      .filter(f => !f.properties.is_island)
      .map(f => f.properties.state))].sort((a, b) => a.localeCompare(b));
    $("opt-state").innerHTML = `<option value="">All India (mainland)</option>` +
      states.map(s => `<option value="${escapeHtml(s)}">${escapeHtml(s)}</option>`).join("");
  }

  function solveFacilityLocation(k, demandIdx, weights, mat, obj, thresh) {
    const nMmlp = mat[0].length;
    const nD = demandIdx.length;
    if (!nD || k <= 0) return { chosen: [], score: Infinity };

    const scoreSet = chosen => {
      let total = 0;
      for (let i = 0; i < nD; i++) {
        const dRow = mat[demandIdx[i]];
        let best = Infinity;
        for (let c = 0; c < chosen.length; c++) {
          const v = dRow[chosen[c]];
          if (v !== null && v < best) best = v;
        }
        if (obj === "p-median") {
          total += weights[i] * (Number.isFinite(best) ? best : 999);
        } else {
          // maximize coverage => minimize negative covered demand
          total -= (best <= thresh) ? weights[i] : 0;
        }
      }
      return total;
    };

    // Deterministic Greedy initialization (smallest index breaks ties)
    const chosen = [];
    const inSet = new Uint8Array(nMmlp);
    for (let step = 0; step < Math.min(k, nMmlp); step++) {
      let bestH = -1;
      let bestScore = Infinity;
      for (let h = 0; h < nMmlp; h++) {
        if (inSet[h]) continue;
        chosen.push(h);
        const sc = scoreSet(chosen);
        chosen.pop();
        if (sc < bestScore - 1e-12) {
          bestScore = sc;
          bestH = h;
        }
      }
      if (bestH < 0) break;
      chosen.push(bestH);
      inSet[bestH] = 1;
    }

    // Teitz-Bart 1-swap local search
    let curScore = scoreSet(chosen);
    let improved = true;
    let iters = 0;
    while (improved && iters < 25) {
      improved = false;
      iters++;
      for (let slot = 0; slot < chosen.length; slot++) {
        const oldH = chosen[slot];
        for (let cand = 0; cand < nMmlp; cand++) {
          if (inSet[cand]) continue;
          chosen[slot] = cand;
          const sc = scoreSet(chosen);
          if (sc < curScore - 1e-9) {
            inSet[oldH] = 0;
            inSet[cand] = 1;
            curScore = sc;
            improved = true;
            break;
          }
          chosen[slot] = oldH;
        }
        if (improved) break;
      }
    }
    return { chosen, score: curScore };
  }

  function runOptimizer() {
    const mm = S.data.mmlpMatrix;
    const feats = S.data.districts.features;
    const demandIdx = [];
    const weights = [];

    for (let i = 0; i < feats.length; i++) {
      const p = feats[i].properties;
      if (p.is_island) continue;
      if (S.optState && p.state !== S.optState) continue;
      const w = S.optWeight === "pop26" ? (mm.pop26[i] || 0) :
        S.optWeight === "pop11" ? (mm.pop11[i] || 0) : 1;
      if (w <= 0) continue;
      // Ensure reachable from at least one MMLP
      if (mm.t[i].every(v => v === null)) continue;
      demandIdx.push(i);
      weights.push(w);
    }

    const totalW = weights.reduce((a, b) => a + b, 0) || 1;
    // Compute elbow curve k = 1..5
    const elbow = [];
    let activeSol = null;
    for (let k = 1; k <= 5; k++) {
      const sol = solveFacilityLocation(k, demandIdx, weights, mm.t, S.optObj, S.optThresh);
      const val = S.optObj === "p-median" ? (sol.score / totalW) : (-sol.score / totalW) * 100;
      elbow.push({ k, val, sol });
      if (k === S.optK) activeSol = sol;
    }

    const chosen = activeSol.chosen;
    const assign = new Int16Array(feats.length).fill(-1);
    const dist = new Float64Array(feats.length).fill(NaN);
    const hubDistCount = new Int32Array(chosen.length);
    const hubWeight = new Float64Array(chosen.length);
    const hubWeightedHrs = new Float64Array(chosen.length);
    const cov = { 4: 0, 8: 0, 12: 0, 24: 0 };
    const samples = [];

    let wSumHrs = 0;
    for (let i = 0; i < demandIdx.length; i++) {
      const dIdx = demandIdx[i];
      const w = weights[i];
      const dRow = mm.t[dIdx];
      let best = Infinity, bestSlot = -1;
      for (let s = 0; s < chosen.length; s++) {
        const v = dRow[chosen[s]];
        if (v !== null && v < best) {
          best = v;
          bestSlot = s;
        }
      }
      if (bestSlot < 0) continue;
      assign[dIdx] = bestSlot;
      dist[dIdx] = best;
      hubDistCount[bestSlot]++;
      hubWeight[bestSlot] += w;
      hubWeightedHrs[bestSlot] += w * best;
      wSumHrs += w * best;
      samples.push({ h: best, w });
      if (best <= 4) cov[4] += w;
      if (best <= 8) cov[8] += w;
      if (best <= 12) cov[12] += w;
      if (best <= 24) cov[24] += w;
    }

    samples.sort((a, b) => a.h - b.h);
    let cum = 0, wMedian = 0;
    for (const sp of samples) {
      cum += sp.w;
      if (cum >= totalW / 2) {
        wMedian = sp.h;
        break;
      }
    }
    const wMean = wSumHrs / totalW;

    S.lastOpt = { chosen, assign, dist, elbow, wMean, wMedian, cov };

    // Paint map
    const muted = document.documentElement.getAttribute("data-theme") === "dark" ? "#1e292e" : "#ebe5d8";
    for (let i = 0; i < feats.length; i++) {
      S.distPaths[i].setAttribute("fill", assign[i] >= 0 ? OPT_COLORS[assign[i] % OPT_COLORS.length] : muted);
    }

    clearOverlays();
    $("layer-dfc").style.display = "none";

    // Spider lines
    const gSpiders = $("layer-spiders");
    const fragL = document.createDocumentFragment();
    for (let i = 0; i < demandIdx.length; i++) {
      const dIdx = demandIdx[i];
      const slot = assign[dIdx];
      if (slot < 0) continue;
      const hub = mm.mmlps[chosen[slot]];
      const [hx, hy] = proj(hub.lon, hub.lat);
      const [dx, dy] = S.distCentroids[dIdx];
      fragL.appendChild(svgEl("line", {
        x1: dx.toFixed(1), y1: dy.toFixed(1), x2: hx.toFixed(1), y2: hy.toFixed(1),
        stroke: OPT_COLORS[slot % OPT_COLORS.length], class: "spider-line"
      }));
    }
    gSpiders.appendChild(fragL);

    // Numbered hub stars
    const gStars = $("layer-opt-stars");
    chosen.forEach((hIdx, slot) => {
      const hub = mm.mmlps[hIdx];
      const [hx, hy] = proj(hub.lon, hub.lat);
      const col = OPT_COLORS[slot % OPT_COLORS.length];
      const grp = svgEl("g", { class: "opt-star-group", transform: `translate(${hx.toFixed(1)},${hy.toFixed(1)})`, filter: "url(#star-shadow)" });
      grp.appendChild(svgEl("circle", { cx: 0, cy: 0, r: 9.5, fill: col, stroke: "#fff", "stroke-width": 2 }));
      const txt = svgEl("text", { x: 0, y: 3.6, "text-anchor": "middle", fill: "#fff", "font-size": 10.5, "font-weight": 700 });
      txt.textContent = String(slot + 1);
      grp.appendChild(txt);
      grp.addEventListener("mousemove", e => {
        showTooltip(e, `#${slot + 1} ${hub.name}`, `${hub.city}, ${hub.state}`,
          `${hubDistCount[slot]} districts · ${((hubWeight[slot] / totalW) * 100).toFixed(1)}% demand`);
      });
      grp.addEventListener("mouseleave", hideTooltip);
      gStars.appendChild(grp);
    });

    // KPIs
    $("opt-kpis").innerHTML =
      `<div class="kpi-box"><div class="k-label">Mean h</div><div class="k-val">${wMean.toFixed(1)}</div></div>` +
      `<div class="kpi-box"><div class="k-label">Median h</div><div class="k-val">${wMedian.toFixed(1)}</div></div>` +
      `<div class="kpi-box"><div class="k-label">&le;8 h Cov</div><div class="k-val">${((cov[8] / totalW) * 100).toFixed(0)}%</div></div>`;

    // Coverage bars
    $("opt-cov-bars").innerHTML = [4, 8, 12, 24].map(h => {
      const pct = (cov[h] / totalW) * 100;
      const col = h <= 4 ? "#1e5468" : h <= 8 ? "#3e5c45" : h <= 12 ? "#d99b38" : "#c15b47";
      return `<div class="bar-row"><span class="bar-label">Within ${h} h</span>` +
        `<div class="bar-track"><div class="bar-fill" style="width:${pct.toFixed(1)}%;background:${col}"></div></div>` +
        `<span class="bar-num">${pct.toFixed(1)}%</span></div>`;
    }).join("");

    // Elbow curve SVG
    renderElbowSvg(elbow);

    // Table
    $("opt-hubs-table").querySelector("tbody").innerHTML = chosen.map((hIdx, slot) => {
      const hub = mm.mmlps[hIdx];
      const share = ((hubWeight[slot] / totalW) * 100).toFixed(1) + "%";
      const meanH = hubWeight[slot] ? (hubWeightedHrs[slot] / hubWeight[slot]).toFixed(1) : "—";
      return `<tr>` +
        `<td><span class="rank-chip" style="background:${OPT_COLORS[slot % OPT_COLORS.length]}">${slot + 1}</span></td>` +
        `<td>${escapeHtml(hub.short)}</td>` +
        `<td>${hubDistCount[slot]}</td>` +
        `<td>${share}</td>` +
        `<td>${meanH}</td></tr>`;
    }).join("");

    setCaption(
      `Optimized ${chosen.length} MMLP Site${chosen.length === 1 ? "" : "s"} · ${S.optState || "All India"}`,
      `${S.optObj === "p-median" ? "p-median" : "Max-coverage ≤" + S.optThresh + "h"} · Mean ${wMean.toFixed(1)} h · ${S.optWeight}`
    );
  }

  function renderElbowSvg(elbow) {
    const w = 280, h = 112, padL = 34, padR = 12, padT = 10, padB = 22;
    const vals = elbow.map(e => e.val);
    const minV = Math.min(...vals);
    const maxV = Math.max(...vals);
    const span = maxV - minV || 1;
    const xOf = k => padL + ((k - 1) / 4) * (w - padL - padR);
    const yOf = v => padT + (1 - (v - minV) / span) * (h - padT - padB);
    const pts = elbow.map(e => `${xOf(e.k).toFixed(1)},${yOf(e.val).toFixed(1)}`).join(" ");
    const unit = S.optObj === "p-median" ? "h" : "%";
    $("opt-elbow-label").textContent = S.optObj === "p-median" ? "Mean drive h (lower better)" : `≤${S.optThresh}h cov % (higher better)`;
    let svg = `<svg viewBox="0 0 ${w} ${h}" width="100%" style="display:block">`;
    svg += `<line x1="${padL}" y1="${h - padB}" x2="${w - padR}" y2="${h - padB}" stroke="var(--border-strong)" stroke-width="1"/>`;
    svg += `<line x1="${padL}" y1="${padT}" x2="${padL}" y2="${h - padB}" stroke="var(--border-strong)" stroke-width="1"/>`;
    svg += `<text x="${padL - 4}" y="${padT + 4}" text-anchor="end" font-size="9" fill="var(--ink-muted)">${maxV.toFixed(1)}${unit}</text>`;
    svg += `<text x="${padL - 4}" y="${h - padB}" text-anchor="end" font-size="9" fill="var(--ink-muted)">${minV.toFixed(1)}${unit}</text>`;
    svg += `<polyline points="${pts}" fill="none" stroke="var(--teal)" stroke-width="2"/>`;
    elbow.forEach(e => {
      const active = e.k === S.optK;
      svg += `<circle cx="${xOf(e.k).toFixed(1)}" cy="${yOf(e.val).toFixed(1)}" r="${active ? 5 : 3.2}" fill="${active ? "var(--maroon)" : "var(--teal)"}" stroke="#fff" stroke-width="1"/>`;
      svg += `<text x="${xOf(e.k).toFixed(1)}" y="${h - 6}" text-anchor="middle" font-size="9.5" fill="var(--ink-muted)">k=${e.k}</text>`;
    });
    svg += `</svg>`;
    $("opt-elbow-svg").innerHTML = svg;
  }

  // ---- Provenance Modal ----
  function renderProvenanceModal() {
    const m = S.data.meta;
    $("provenance-body").innerHTML =
      `<div class="kv-grid">` +
      `<div class="kpi-box"><div class="k-label">Data Version</div><div class="k-val">${escapeHtml(m.data_version)}</div></div>` +
      `<div class="kpi-box"><div class="k-label">Stage 4 Run ID</div><div class="k-val" style="font-size:12px">${escapeHtml(m.stage4_run_id)}</div></div>` +
      `<div class="kpi-box"><div class="k-label">NH Graph</div><div class="k-val" style="font-size:12px">${fmtInt(m.graph_nodes)} nodes</div></div>` +
      `<div class="kpi-box"><div class="k-label">Edges</div><div class="k-val" style="font-size:12px">${fmtInt(m.graph_edges)}</div></div>` +
      `</div>` +
      `<h3>Survey of India Indicative Boundaries</h3>` +
      `<p>All state (${m.state_count}) and district (${m.district_count}) polygons are exported from Survey of India LGD boundaries in EPSG:4326 and simplified with topology preservation, precision rounding (<code>1e-4</code> deg), and post-write geometry validation. Aksai Chin and Gilgit-Baltistan are shown within Ladakh; Mirpur and Muzaffarabad within Jammu and Kashmir; Arunachal Pradesh in full. Boundaries are indicative representations for logistics analytics, not authoritative boundary certifications. No external basemap tiles or third-party CDNs are loaded.</p>` +
      `<h3>Model Parameters &amp; Emission Factors</h3>` +
      `<ul>` +
      `<li><strong>Uncalibrated Huff Port Gravity:</strong> Defaults <code>α = ${m.gravity_defaults.alpha}</code>, <code>β = ${m.gravity_defaults.beta}</code> over ${m.port_count} commercial ports (${m.major_port_count} IPA major + 10 non-major) using FY24/FY25 MMT baselines. Utility = <code>cap^α / (hours/5)^β</code>.</li>` +
      `<li><strong>CO₂ Emission Factors:</strong> Road trucking <strong>${m.co2_factors.road.toFixed(1)} g/tkm</strong>, Conventional rail <strong>${m.co2_factors.rail.toFixed(1)} g/tkm</strong>, DFC <strong>${m.co2_factors.dfc.toFixed(1)} g/tkm</strong>.</li>` +
      `<li><strong>Highway Routing:</strong> Multi-candidate snapping (up to 4 nodes/component within 150 km), feeder speed 35 km/h, LMV speed classes (motorway 90, trunk 70, primary 55, secondary 45, tertiary 35 km/h).</li>` +
      `<li><strong>Hub Site Optimizer:</strong> Deterministic Greedy + Teitz-Bart 1-swap executed locally over the exact ${m.district_count} × ${m.mmlp_count} MMLP highway drive-time matrix (0.000 h max difference vs Stage 4 summary).</li>` +
      `</ul>` +
      `<h3>Licences &amp; Attribution</h3>` +
      `<ul>` +
      `<li><strong>Administrative boundaries:</strong> Survey of India (ABDB), indicative representation.</li>` +
      `<li><strong>National Highways, DFC alignments, industrial estates &amp; OSM hubs:</strong> © OpenStreetMap contributors (ODbL).</li>` +
      `<li><strong>Population estimates:</strong> Census 2011 allocated to current LGD districts; 2026 projections scaled to MoHFW Technical Group projections (GODL-India).</li>` +
      `<li><strong>Policy reference:</strong> DST Geospatial Guidelines 2021 (no defence features, no fine DEM/gravity data).</li>` +
      `</ul>` +
      `<h3>Known Limitations</h3>` +
      `<ul>` +
      `<li>Village access metrics (<code>&lt;10 km</code> rail/NH) are straight-line distances, not road distances.</li>` +
      `<li>Routing covers National Highways plus selected routing links (<code>gap_fill</code>), not most state roads, one-way rules, or traffic congestion.</li>` +
      `<li>ICD, ICP, and some freight terminal points are city-level; freight costs and tolls are modelled analytical estimates.</li>` +
      `<li>Generated: <code>${escapeHtml(m.generated_at)}</code>.</li>` +
      `</ul>`;
  }

  // ---- Shared Helpers ----
  function clearOverlays() {
    $("layer-isochrones").innerHTML = "";
    $("layer-hubs").innerHTML = "";
    $("layer-spiders").innerHTML = "";
    $("layer-opt-stars").innerHTML = "";
    $("layer-dfc").style.display = "none";
  }

  function setCaption(title, sub) {
    $("caption-title").textContent = title;
    $("caption-sub").textContent = sub;
  }

  function switchMode(mode) {
    if (mode === "provenance") {
      renderProvenanceModal();
      $("provenance-modal").classList.remove("hidden");
      return;
    }
    S.mode = mode;
    document.querySelectorAll(".tab-btn[data-mode]").forEach(btn => {
      const active = btn.dataset.mode === mode;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    document.querySelectorAll(".mode-pane").forEach(pane => {
      pane.classList.toggle("active", pane.id === `pane-${mode}`);
    });
    const titles = {
      scorecard: "Districts & Scorecard",
      gravity: "Live Port Gravity",
      isochrones: "Isochrones & Hubs",
      optimizer: "Hub Site Optimizer"
    };
    $("panel-title").textContent = titles[mode] || mode;

    if (mode === "scorecard") renderScorecard();
    else if (mode === "gravity") runGravity();
    else if (mode === "isochrones") renderIsochronesMode();
    else if (mode === "optimizer") runOptimizer();
  }

  function bindUI() {
    // Tabs
    document.querySelectorAll(".tab-btn[data-mode]").forEach(btn => {
      btn.addEventListener("click", () => switchMode(btn.dataset.mode));
    });

    // Theme toggle
    $("btn-theme").addEventListener("click", () => {
      const root = document.documentElement;
      const next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
      root.setAttribute("data-theme", next);
      $("btn-theme").querySelector(".theme-label").textContent = next === "dark" ? "Light" : "Dark";
      switchMode(S.mode); // refresh dynamic SVG fills
    });

    // Collapse / expand panel
    const collapse = hide => {
      $("control-panel").classList.toggle("collapsed", hide);
      $("btn-expand-panel").classList.toggle("hidden", !hide);
    };
    $("btn-collapse-panel").addEventListener("click", () => collapse(true));
    $("btn-expand-panel").addEventListener("click", () => collapse(false));
    $("btn-panel-toggle").addEventListener("click", () => {
      collapse(!$("control-panel").classList.contains("collapsed"));
    });

    // Drawer / Modal close
    $("btn-close-drawer").addEventListener("click", () => {
      $("detail-drawer").classList.add("hidden");
      $("layer-selected").innerHTML = "";
      S.selectedDist = null;
    });
    $("btn-close-prov").addEventListener("click", () => $("provenance-modal").classList.add("hidden"));
    $("provenance-modal").addEventListener("click", e => {
      if (e.target === $("provenance-modal")) $("provenance-modal").classList.add("hidden");
    });

    // Mode 1 controls
    $("metric-select").addEventListener("change", e => {
      S.metric = e.target.value;
      renderScorecard();
    });

    // Mode 2 controls
    document.querySelectorAll("[data-scope]").forEach(btn => {
      btn.addEventListener("click", () => {
        S.gravityScope = btn.dataset.scope;
        document.querySelectorAll("[data-scope]").forEach(b => b.classList.toggle("active", b === btn));
        runGravity();
      });
    });
    $("gravity-display").addEventListener("change", e => {
      S.gravityDisplay = e.target.value;
      runGravity();
    });
    $("slider-alpha").addEventListener("input", e => {
      S.alpha = Number(e.target.value);
      $("val-alpha").textContent = S.alpha.toFixed(2);
      runGravity();
    });
    $("slider-beta").addEventListener("input", e => {
      S.beta = Number(e.target.value);
      $("val-beta").textContent = S.beta.toFixed(2);
      runGravity();
    });
    $("btn-gravity-reset").addEventListener("click", resetGravity);

    // Mode 3 controls
    document.querySelectorAll("[data-isotype]").forEach(btn => {
      btn.addEventListener("click", () => {
        S.isoType = btn.dataset.isotype;
        document.querySelectorAll("[data-isotype]").forEach(b => b.classList.toggle("active", b === btn));
        populateIsoHubSelect();
        renderIsochronesMode();
      });
    });
    $("iso-hub-select").addEventListener("change", e => {
      S.isoHub = e.target.value;
      S.isoAll4h = false;
      $("chk-all-4h").checked = false;
      renderIsochronesMode();
    });
    $("chk-all-4h").addEventListener("change", e => {
      S.isoAll4h = e.target.checked;
      renderIsochronesMode();
    });

    // Mode 4 controls
    $("opt-k").addEventListener("input", e => {
      S.optK = Number(e.target.value);
      $("val-opt-k").textContent = String(S.optK);
      runOptimizer();
    });
    $("opt-obj").addEventListener("change", e => {
      S.optObj = e.target.value;
      $("opt-thresh-group").classList.toggle("hidden", S.optObj !== "max-coverage");
      runOptimizer();
    });
    $("opt-thresh").addEventListener("change", e => {
      S.optThresh = Number(e.target.value);
      runOptimizer();
    });
    $("opt-weight").addEventListener("change", e => {
      S.optWeight = e.target.value;
      runOptimizer();
    });
    $("opt-state").addEventListener("change", e => {
      S.optState = e.target.value;
      runOptimizer();
    });
    $("btn-run-opt").addEventListener("click", runOptimizer);

    // Keyboard shortcuts
    window.addEventListener("keydown", e => {
      if (e.key === "Escape") {
        $("provenance-modal").classList.add("hidden");
        $("detail-drawer").classList.add("hidden");
        $("layer-selected").innerHTML = "";
        S.selectedDist = null;
      }
    });
  }

  // ---- Boot ----
  async function boot() {
    try {
      await loadAllData();
      $("run-badge").textContent = S.data.meta.stage4_run_id;
      initMapLayers();
      initSearch();
      buildPortSliders();
      buildHubLayerToggles();
      populateIsoHubSelect();
      populateOptStates();
      bindUI();
      $("map-loading").classList.add("hidden");
      switchMode("scorecard");
    } catch (err) {
      $("map-loading").innerHTML =
        `<p style="color:var(--maroon);font-weight:700;text-align:center;padding:16px">Failed to load explorer data.</p>` +
        `<p class="micro-note" style="max-width:360px;text-align:center">${escapeHtml(err.message)}<br>Serve <code>docs/explorer/</code> over HTTP (e.g. <code>python -m http.server</code>).</p>`;
    }
  }

  boot();
})();
