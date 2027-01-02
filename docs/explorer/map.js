/* The map: districts and states as SVG, points that keep their size, lines and areas on top. It knows nothing about the figures. */
(function () {
  "use strict";

  const NS = "http://www.w3.org/2000/svg", COS = Math.cos((22 * Math.PI) / 180), UNITS = 26;      // map units for each degree
  const project = (lon, lat) => [lon * COS * UNITS, -lat * UNITS];
  const make = (tag, attributes = {}, parent = null) => {
    const el = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attributes)) if (v !== null && v !== undefined) el.setAttribute(k, v);
    if (parent) parent.appendChild(el);
    return el;
  };

  /** Every ring or line of a GeoJSON geometry. */
  function parts(geometry) {
    const depth = { LineString: 0, Polygon: 1, MultiLineString: 1, MultiPolygon: 2 }[geometry.type];
    return depth === 0 ? [geometry.coordinates] : depth === 1 ? geometry.coordinates : geometry.coordinates.flat();
  }

  /** ``digits`` of a map unit: 1 is 400 m on the ground, enough for districts; 3 is 4 m, for villages. */
  function pathOf(geometry, digits = 1) {
    const closed = geometry.type.endsWith("Polygon") ? "Z" : "";
    return parts(geometry).map(line => "M" + line.map(([lon, lat]) => { const [x, y] = project(lon, lat); return x.toFixed(digits) + " " + y.toFixed(digits); }).join("L") + closed).join("");
  }

  function boxOf(geometries) {
    let [x0, y0, x1, y1] = [Infinity, Infinity, -Infinity, -Infinity];
    for (const g of geometries) for (const line of parts(g)) for (const [lon, lat] of line) {
      const [x, y] = project(lon, lat);
      x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y);
    }
    return { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
  }

  /** The marks, each about 16 pixels wide around its point. */
  const MARKS = {
    round: "M-8 0a8 8 0 1 0 16 0a8 8 0 1 0-16 0Z", square: "M-7.5-7.5h15v15h-15Z", dot: "M-4.5 0a4.5 4.5 0 1 0 9 0a4.5 4.5 0 1 0-9 0Z", cross: "M-4-4L4 4M-4 4L4-4",
    up: "M0-8L8 6H-8Z", down: "M0 8L8-6H-8Z", diamond: "M0-9L9 0L0 9L-9 0Z", star: "M0-11L2.7-3.7L10.5-3.4L4.4 1.4L6.5 8.9L0 4.6L-6.5 8.9L-4.4 1.4L-10.5-3.4L-2.7-3.7Z",
    plus: "M-3-8.5H3V-3H8.5V3H3V8.5H-3V3H-8.5V-3H-3Z", ex: "M3.9-8.1L8.1-3.9L4.2 0L8.1 3.9L3.9 8.1L0 4.2L-3.9 8.1L-8.1 3.9L-4.2 0L-8.1-3.9L-3.9-8.1L0-4.2Z",
  };

  const grown = (box, by, least = 0) => {
    const w = Math.max(box.w * (1 + 2 * by), least), h = Math.max(box.h * (1 + 2 * by), least);
    return { x: box.x + box.w / 2 - w / 2, y: box.y + box.h / 2 - h / 2, w, h };
  };

  /** ``on``: {district(i), point(data), area(data), tip(target, event), inset(), calm}. ``tip`` gets {district}, {point} or {area}, or null when the
   *  pointer leaves; ``inset`` gives the pixels at the left that something covers. A ``calm`` map stands in a page that scrolls, so the wheel
   *  zooms it only together with Ctrl. */
  function create(svg, on) {
    const layers = {};
    for (const name of ["districts", "states", "areas", "lines", "chosen", "points", "labels"]) layers[name] = make("g", { class: "layer-" + name }, svg);
    let home = { x: 1700, y: -970, w: 850, h: 840 }, view = { ...home }, paths = [], boxes = [], points = [], labels = [], options = {}, waiting = false, drawn = [], shapes = [], wanted = home;

    // ---- view ----

    let size = null;                                       // remembered until it changes: asking for it makes the browser lay out the whole page
    const room = () => size ||= svg.getBoundingClientRect();
    const unit = () => { const r = room(); return r.width ? Math.max(view.w / r.width, view.h / r.height) : 1; };      // map units in a pixel
    function look(box) {
      view = box;
      svg.setAttribute("viewBox", [box.x, box.y, box.w, box.h].map(v => v.toFixed(4)).join(" "));
      if (!waiting) { waiting = true; requestAnimationFrame(() => { waiting = false; drawPoints(); }); }
    }
    /** The view that shows a box in the free part of the map. */
    function fit(box) {
      const r = room(), left = Math.min(on.inset(), r.width * 0.6);
      if (!r.width || !r.height) return box;
      const u = Math.max(box.w / (r.width - left), box.h / r.height);
      return { x: box.x + box.w / 2 - (r.width + left) / 2 * u, y: box.y + box.h / 2 - r.height / 2 * u, w: r.width * u, h: r.height * u };
    }
    /** A box with more than 60% of India's width or height becomes all of India: such a map must not leave out the north or the north-east. */
    const part = box => Math.max(box.w / home.w, box.h / home.h) > 0.6 ? home : box;
    /** Shows a box, and keeps showing it when the size of the map changes, until someone moves the map. */
    const frame = box => { wanted = box; look(fit(box)); };
    function zoom(factor, clientX, clientY) {
      wanted = null;
      const full = fit(home).w, r = svg.getBoundingClientRect(), u = unit(), w = Math.min(full * 1.2, Math.max(full * (shapes.some(s => s.tip) ? 0.002 : 0.02), view.w * factor)), f = w / view.w;
      const [px, py] = clientX === undefined ? [0, 0] : [(clientX - r.left - r.width / 2) * u, (clientY - r.top - r.height / 2) * u];
      const [cx, cy] = [view.x + view.w / 2 + px, view.y + view.h / 2 + py];
      look({ x: cx - (cx - view.x) * f, y: cy - (cy - view.y) * f, w: view.w * f, h: view.h * f });
    }

    const fingers = new Map();
    let moved = 0;
    svg.addEventListener("wheel", e => { if (on.calm && !e.ctrlKey && !e.metaKey) return; e.preventDefault(); zoom(e.deltaY > 0 ? 1.2 : 0.83, e.clientX, e.clientY); }, { passive: false });
    svg.addEventListener("pointerdown", e => { if (e.button) return; fingers.set(e.pointerId, [e.clientX, e.clientY]); if (fingers.size === 1) moved = 0; });
    window.addEventListener("pointermove", e => {
      const last = fingers.get(e.pointerId);
      if (!last) return;
      const [dx, dy] = [e.clientX - last[0], e.clientY - last[1]], other = [...fingers].find(([id]) => id !== e.pointerId);
      moved += Math.hypot(dx, dy);
      if (moved > 4) svg.classList.add("dragging");
      if (other) {
        const [ox, oy] = other[1], before = Math.hypot(last[0] - ox, last[1] - oy), after = Math.hypot(e.clientX - ox, e.clientY - oy);
        if (before > 10 && after > 10) zoom(before / after, (e.clientX + ox) / 2, (e.clientY + oy) / 2);
      } else if (moved > 4) { const u = unit(); wanted = null; look({ ...view, x: view.x - dx * u, y: view.y - dy * u }); }
      fingers.set(e.pointerId, [e.clientX, e.clientY]);
    });
    for (const end of ["pointerup", "pointercancel"]) window.addEventListener(end, e => { fingers.delete(e.pointerId); if (!fingers.size) svg.classList.remove("dragging"); });

    // ---- pointing and choosing ----

    const target = e => {
      const [point, area, district] = ["p", "a", "i"].map(name => e.target.closest?.(`[data-${name}]`)?.dataset[name]);
      return point ? { point: drawn[+point] } : area ? { area: shapes[+area] } : district ? { district: +district } : null;
    };
    svg.addEventListener("mousemove", e => on.tip(fingers.size && moved > 4 ? null : target(e), e));
    svg.addEventListener("mouseleave", e => on.tip(null, e));
    svg.addEventListener("click", e => {
      if (moved > 4) return;
      const t = target(e);
      if (t?.point?.items) {                                           // several points in one place: look closer
        const box = t.point.items.reduce((b, p) => [Math.min(b[0], p.x), Math.min(b[1], p.y), Math.max(b[2], p.x), Math.max(b[3], p.y)], [Infinity, Infinity, -Infinity, -Infinity]);
        frame(grown({ x: box[0], y: box[1], w: box[2] - box[0], h: box[3] - box[1] }, 0.3, Math.min(view.w * 0.45, home.w * 0.3)));
      } else if (t?.point) on.point(t.point);
      else if (t?.area) on.area(t.area);
      else if (t) on.district(t.district);
    });

    // ---- points and names ----

    function drawPoints() {
      const u = unit(), seen = points.filter(p => p.x > view.x - view.w * .1 && p.x < view.x + view.w * 1.1 && p.y > view.y - view.h * .1 && p.y < view.y + view.h * 1.1);
      const groups = options.cluster && seen.length > 60 ? window.AtlasCore.cluster(seen, 30 * u) : seen.map(p => ({ x: p.x, y: p.y, items: [p] }));
      const fragment = document.createDocumentFragment();
      drawn = groups.map(g => g.items.length > 1 ? { x: g.x, y: g.y, items: g.items } : g.items[0]);
      drawn.forEach((p, n) => {
        const el = make("g", { class: "point " + (p.items ? "many" : p.look || ""), "data-p": n, transform: `translate(${p.x.toFixed(4)} ${p.y.toFixed(4)}) scale(${(u * (p.size || 1)).toFixed(6)})` }, fragment);
        make("path", { d: MARKS[p.items ? "round" : p.shape || "round"] }, el);
        const text = p.items ? String(p.items.length) : p.letter;
        if (text) make("text", { y: 4, "text-anchor": "middle" }, el).textContent = text;
      });
      layers.points.replaceChildren(fragment);
      drawLabels(u);
    }

    /** Names beside points, the first ones first; a name that has no free place is left out. */
    function drawLabels(u) {
      const taken = [], fragment = document.createDocumentFragment();
      for (const label of labels) {
        const w = label.text.length * 7 + 6, sides = label.left ? [[-w - 10, 4], [10, 4], [-w / 2, -13], [-w / 2, 22]] : [[10, 4], [-w - 10, 4], [-w / 2, -13], [-w / 2, 22]];
        const [px, py] = [label.x / u, label.y / u];
        const free = sides.map(([dx, dy]) => [px + dx, py + dy - 12, w, 16, dx, dy]).find(b => taken.every(t => b[0] > t[0] + t[2] || t[0] > b[0] + b[2] || b[1] > t[1] + t[3] || t[1] > b[1] + b[3]));
        if (!free) continue;
        taken.push(free);
        make("text", { class: "name " + (label.look || ""), transform: `translate(${label.x.toFixed(4)} ${label.y.toFixed(4)}) scale(${u.toFixed(6)})`, x: free[4], y: free[5] }, fragment).textContent = label.text;
      }
      layers.labels.replaceChildren(fragment);
    }
    const refit = () => { size = null; if (wanted) look(fit(wanted)); else drawPoints(); };
    new ResizeObserver(refit).observe(svg);

    const paint = (layer, items) => layers[layer].replaceChildren(...items.map((i, n) => make("path", { d: i.d || pathOf(i.geometry), class: i.look, style: i.width ? `stroke-width: ${i.width.toFixed(1)}px` : null, "data-a": i.tip ? n : null })));

    return {
      project,
      ready: () => paths.length > 0,
      outlines(states, districts) {
        paths = districts.features.map((f, i) => make("path", { d: pathOf(f.geometry), "data-i": i }));
        boxes = districts.features.map(f => boxOf([f.geometry]));
        layers.districts.replaceChildren(...paths);
        paint("states", states.features.map(f => ({ geometry: f.geometry })));
        home = grown(boxOf(states.features.map(f => f.geometry)), 0.03);
        frame(home);
      },
      refit,
      /** One class name for each district. */
      colour(look) { paths.forEach((p, i) => p.setAttribute("class", look(i))); },
      /** Thick outlines: districts by number, and other shapes as path text. */
      choose(rows, others = []) { paint("chosen", [...rows.filter(i => paths[i]).map(i => paths[i].getAttribute("d")), ...others].map(d => ({ d }))); },
      /** ``items``: {geometry or d, look, tip(), id}. Areas with a ``tip`` can be pointed at and chosen, and can be seen from closer. */
      areas(items) {
        const same = items.length > 0 && items.length === shapes.length && items.every((s, n) => s.d && s.d === shapes[n].d);      // then only colours have changed
        if (same) [...layers.areas.children].forEach((el, n) => { if (items[n].look !== shapes[n].look) el.setAttribute("class", items[n].look); }); else paint("areas", items);
        shapes = items;
      },
      lines(items) { paint("lines", items); },
      /** ``list``: {x, y, look, shape, letter, size, …}, where ``size`` is a part of the usual one; ``names``: {x, y, text, left}. */
      points(list, names = [], how = {}) { points = list; labels = names; options = how; drawPoints(); },
      /** Shows districts. ``least``: the smallest width of the view, as a part of India. */
      at(rows, least = 0.12) {
        const all = rows.map(i => boxes[i]).filter(Boolean);
        if (!all.length) return;
        const x = Math.min(...all.map(b => b.x)), y = Math.min(...all.map(b => b.y));
        frame(part(grown({ x, y, w: Math.max(...all.map(b => b.x + b.w)) - x, h: Math.max(...all.map(b => b.y + b.h)) - y }, 0.08, home.w * least)));
      },
      to(lon, lat) { const [x, y] = project(lon, lat), w = Math.min(view.w, home.w * 0.25); frame({ x: x - w / 2, y: y - w / 2, w, h: w }); },
      /** Shows lines or areas that are given as GeoJSON geometries. */
      around(geometries) { if (geometries.length) frame(part(grown(boxOf(geometries), 0.15, home.w * 0.03))); },
      home() { frame(home); },
      zoom,
      /** A copy for paper: only the wanted box, with larger marks because the sheet is smaller than the screen. */
      picture() {
        const copy = svg.cloneNode(true), box = wanted || view;
        copy.removeAttribute("id");
        copy.setAttribute("viewBox", [box.x, box.y, box.w, box.h].join(" "));
        for (const el of copy.querySelectorAll("[transform*=scale]")) el.setAttribute("transform", el.getAttribute("transform").replace(/scale\(([\d.]+)\)/, (_, s) => `scale(${(s * 1.5).toFixed(6)})`));
        return copy;
      },
    };
  }

  window.AtlasMap = { create, project, pathOf, MARKS };
})();
