/* EVCN-Simulator, example results. Plain JavaScript, no build step.
 *
 * Charts and maps show the results of the simulator paper (average of 10 simulations, band = range of the 10
 * simulations), computed with the paper's own figure code over the whole simulated period (data/paper.js). The section
 * "More results" (data/more.js) shows further outputs of the same 10 simulations. Nothing on the page comes from a
 * single simulation. Outage views end on Thursday 24:00 of the first week.
 */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const LOCALE = "en-GB";

  // ------------------------------------------------------------------ data files (gzip + base64 inside .js)
  const DATA_BASE = new URL("../data/", document.currentScript.src).href;
  const raw = {}, waiting = {}, decoded = {};
  window.EVCN_RECORDED = { put(name, b64) { raw[name] = b64; (waiting[name] || []).forEach((f) => f[0]()); delete waiting[name]; } };
  function loadScript(name) {
    if (raw[name] !== undefined) return Promise.resolve();
    return new Promise((resolve, reject) => {
      const first = !waiting[name];
      (waiting[name] = waiting[name] || []).push([resolve, reject]);
      if (!first) return;
      const s = document.createElement("script");
      s.src = DATA_BASE + name + ".js";
      s.onerror = () => { (waiting[name] || []).forEach((f) => f[1](new Error("Missing data file " + name))); delete waiting[name]; };
      document.head.appendChild(s);
    });
  }
  function data(name) {
    if (!decoded[name]) {
      decoded[name] = (async () => {
        await loadScript(name);
        const bin = atob(raw[name]); delete raw[name];
        const bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
        const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"));
        return JSON.parse(await new Response(stream).text());
      })();
    }
    return decoded[name];
  }

  // ------------------------------------------------------------------ constants (colours of the paper's figures)
  const RESP = ["none", "het", "uniform"];
  const RNAME = { none: "Routine response", het: "Mixed response", uniform: "Precautionary response" };
  const RCOL = { none: "#000000", het: "#0072B2", uniform: "#D55E00" };
  const BANDCOL = { none: "#555555", het: "#0072B2", uniform: "#D55E00" };
  const NORMAL_C = "#7F7F7F", OUTAGE_BG = "#EDEDED", OURS = "#0072B2";
  const LCOL = { home: "#008a7a", work: "#5C7CC9", public: "#9a4a00" };
  const LLAB = { home: "Home", work: "Work", public: "Public stations" };
  const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const MON = Date.UTC(2024, 0, 1);  // a Monday; only the weekday and the clock time are shown
  const AVG = "Average of 10 simulations", RANGE = "Range of 10 simulations", WITHOUT = "Without outage";

  const S = { caseId: "six", sc: "none", ind: "uf", sel: 0, T: 0, playing: false, timer: null, paper: null, more: null,
              maps: {}, veh: {}, view: null, req: 0, plots: [], morePlots: [] };

  // ------------------------------------------------------------------ helpers
  const fmt = (v, d = 0) => Number.isFinite(v) ? v.toLocaleString(LOCALE, { minimumFractionDigits: d, maximumFractionDigits: d }) : "–";
  const sgn = (v, d = 0) => !Number.isFinite(v) ? "–" : (v > 0 ? "+" : v < 0 ? "−" : "") + fmt(Math.abs(v), d);
  const iso = (h) => new Date(MON + Math.round(h * 3600000)).toISOString().slice(0, 19);
  const clockOf = (h, end) => { const m0 = Math.round(h * 60); let d = Math.floor(m0 / 1440), m = m0 - d * 1440;
    if (end && m === 0) { d -= 1; m = 1440; }   // the end of the simulated period reads "Day 12, ... 24:00"
    return `Day ${d + 1}, ${DAYS[((d % 7) + 7) % 7]} ${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`; };
  const isOutage = () => S.sc !== "normal";
  // the outage area is hatched only while it has no power (to the end-of-outage step), as in EVCAR
  const noPower = () => isOutage() && S.T < frame().dur + 0.5 - 1e-9;
  const nn = (a) => a.map((v) => (v === null ? NaN : v));
  const hexA = (h, a) => { const n = parseInt(h.slice(1), 16); return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`; };

  // view frame: T in hours of the view; clock hours since Monday 00:00 of simulated day 1 = base + T
  function frame() {
    const P = S.paper;
    if (S.caseId === "six") {
      if (isOutage()) { const o = P.six_outage; return { lo: 0, hi: o.xl[1], base: o.onset_clock, dur: o.dur, simBase: o.onset_sim_h }; }
      return { lo: 0, hi: P.six_normal.span, base: 0, dur: null, simBase: 48 };
    }
    if (isOutage()) { const o = P.ber_outage; return { lo: 0, hi: o.x1, base: o.onset_clock, dur: o.dur, simBase: o.onset_sim_h }; }
    return { lo: 0, hi: P.ber_normal.span, base: 0, dur: null, simBase: 48 };
  }
  const clockH = (T) => frame().base + T;
  const sixName = (d) => S.paper.names.six[d] || `District ${d}`;
  const berName = (a) => { const n = S.paper.names.berlin[a]; return n ? `${n.bezirk} · planning area ${n.code}` : `Planning area ${a}`; };
  const areaName = (id) => (S.caseId === "six" ? sixName(id) : berName(id));
  const across = (m) => `${fmt(m.m, 2)} (${fmt(m.lo, 2)} to ${fmt(m.hi, 2)} across 10 simulations)`;

  // ------------------------------------------------------------------ map
  let map = null, svgA = null, svgR = null, canR = null;
  const L_ = {};
  function newMap(geo) {
    if (map) { map.remove(); map = null; }
    $("map").innerHTML = "";
    const opt = { zoomControl: true, attributionControl: true, zoomAnimation: false, fadeAnimation: false, markerZoomAnimation: false, zoomSnap: 0.25 };
    map = geo ? L.map("map", opt) : L.map("map", { ...opt, crs: L.CRS.Simple, minZoom: -5, maxZoom: 6 });
    map.attributionControl.setPrefix(false); map.attributionControl.setPosition("topright");   // source credit at the top right, clear of the legend
    map.createPane("areaPane").style.zIndex = 350;
    svgA = L.svg({ padding: 0.5, pane: "areaPane" }); svgR = L.svg({ padding: 0.5 }); canR = L.canvas({ padding: 0.5 });
    for (const k of ["areas", "roads", "places", "outline", "stations", "arrows", "labels"]) L_[k] = L.layerGroup().addTo(map);
    map.on("zoomend", () => { drawArrows(); berlinLabels(); });
    map.on("moveend resize", () => { if (S.caseId === "six" && S.paper) { S.layoutGen = (S.layoutGen || 0) + 1; sixLabels(S.lastVals); } });
    return map;
  }
  const xy6 = (x, y) => [y * 100, x * 100];

  // six district map: the district outlines (data/maps_six.js) and, once `evcn dashboard-map` has built it (with the roads from the user's
  // own copy of the Sioux Falls files), the roads, charging stations, homes, workplaces and shops (data/maps_six_local.js)
  async function sixMap() {
    const M = await data("maps_six");
    try { Object.assign(M, await data("maps_six_local")); S.sixLayer = true; } catch (e) { S.sixLayer = false; }
    return M;
  }
  async function drawSix() {
    const M = S.maps.six || (S.maps.six = await sixMap());
    newMap(false);
    map.attributionControl.addAttribution('Six district road layout adapted from the Sioux Falls test network (LeBlanc et al., 1975; <a href="https://github.com/bstabler/TransportationNetworks" target="_blank" rel="noopener">Transportation Networks for Research</a>, academic research use). It is not included in the software; the map draws it from your own copy of the Sioux Falls files after you run evcn dashboard-map' + (S.sixLayer ? '.' : ', and shows the district outlines until then.') + ' Power grid: Roy Billinton Test System (<a href="https://doi.org/10.1109/59.32623" target="_blank" rel="noopener">Billinton et al., 1989</a>; <a href="https://doi.org/10.1109/59.76730" target="_blank" rel="noopener">Allan et al., 1991</a>; <a href="https://publications.lib.chalmers.se/records/fulltext/152475.pdf" target="_blank" rel="noopener">Bangalore, 2011</a>) · <a href="#" id="srcLink">How this example is built</a>');
    const node = new Map(M.nodes.map((n) => [n[0], n]));
    S.areaLayers = new Map();
    for (const [d, pts] of Object.entries(M.areas)) {
      const p = L.polygon(pts.map(([x, y]) => xy6(x, y)), { renderer: svgA, weight: 1.2, color: "#3d4a4d", fillOpacity: 0.92 });
      p.areaId = +d; p.on("click", () => select(+d)); p.addTo(L_.areas); S.areaLayers.set(+d, p);
    }
    for (const e of M.edges) {
      const A = node.get(e[0]), B = node.get(e[1]); if (!A || !B) continue;
      L.polyline([xy6(A[1], A[2]), xy6(B[1], B[2])], { renderer: canR, color: "#6f7d80", weight: 1, opacity: 0.55, interactive: false }).addTo(L_.roads);
    }
    const PK = { home: "#3f6fa3", work: "#a34848", shop: "#7d5ba6" };
    for (const k of ["home", "work", "shop"]) {
      const peak = Math.max(1, M.places_max[k] || 1);
      for (const [nid, c] of Object.entries(M.places[k] || {})) {
        const n = node.get(+nid); if (!n) continue;
        L.circleMarker(xy6(n[1], n[2]), { renderer: canR, radius: 2.5 + 8 * Math.sqrt(c / peak), color: PK[k], weight: 0.8, opacity: 0.6,
          fillColor: PK[k], fillOpacity: 0.16, interactive: false }).addTo(L_.places);
      }
    }
    for (const s of M.stations) {
      L.circleMarker(xy6(s[1], s[2]), { renderer: canR, radius: 2.6, color: "#333", weight: 1, fillColor: "#fff", fillOpacity: 1, interactive: false }).addTo(L_.stations);
    }
    S.sixBounds = L.latLngBounds(Object.values(M.areas).flat().map(([x, y]) => xy6(x, y)));
    fitSix();
  }
  // six district fit: room around the districts for the labels, clear of the zoom buttons, the time banner and the legend
  function fitSix() {
    if (S.caseId !== "six" || !map || !S.sixBounds) return;
    const lh = ($("legend") && $("legend").offsetHeight) || 90;
    map.setMinZoom(-5);
    map.fitBounds(S.sixBounds, { paddingTopLeft: [125, 105], paddingBottomRight: [125, lh + 55] });
    map.setMinZoom(map.getZoom() - 1);
    S.initZoom = map.getZoom();
  }
  // six district labels "D3 · industrial"; in normal operation with the utilisation factor shown on the map
  // Each label sits outside its district, next to the district's outer edge, with a thin leader line into the district;
  // positions are computed on the screen and avoid the other labels, all districts, the zoom buttons, the time banner,
  // the sky arc and the legend. The layout is recomputed after every zoom, pan or resize (not every frame).
  const labHtml = (d, v) => `<span class="district-tag">${sixName(d).replace("District ", "D")}${v}</span>`;
  function sixLabels(vals) {
    if (S.caseId !== "six" || !L_.labels || !S.maps.six || !map) return;
    S.lastVals = vals;
    const withVal = !!vals, key = (withVal ? "v" : "n") + "|" + S.layoutGen;
    if (!S.lab || S.lab.key !== key) S.lab = { key, pos: layoutSixLabels(withVal) };
    L_.labels.clearLayers();
    for (const [d, q] of Object.entries(S.lab.pos)) {
      if (q.issue) continue;   // zoomed in so far that there is no free place outside the districts: the name stays in the hover text
      const v = withVal ? `<br><span class="uf">${Number.isFinite(vals[d]) ? fmt(vals[d], 2) : "–"}</span>` : "";
      L.polyline([map.containerPointToLatLng(q.a), map.containerPointToLatLng(q.b)], { renderer: svgR, className: "leader", color: "#2f3d40", weight: 1, opacity: 0.9, interactive: false }).addTo(L_.labels);
      L.marker(map.containerPointToLatLng(q.c), { interactive: false, icon: L.divIcon({ className: "", html: labHtml(d, v), iconSize: null }) }).addTo(L_.labels);
    }
    const bad = Object.values(S.lab.pos).filter((q) => q.issue).length;
    $("map").dataset.labelIssues = String(bad);
  }
  function layoutSixLabels(withVal) {
    const M = S.maps.six, ids = Object.keys(M.areas), sz = map.getSize();
    const poly = {}; for (const d of ids) poly[d] = M.areas[d].map(([x, y]) => map.latLngToContainerPoint(xy6(x, y)));
    const inPoly = (pt, P) => { let k = false; for (let i = 0, j = P.length - 1; i < P.length; j = i++) {
      if ((P[i].y > pt.y) !== (P[j].y > pt.y) && pt.x < ((P[j].x - P[i].x) * (pt.y - P[i].y)) / (P[j].y - P[i].y) + P[i].x) k = !k; } return k; };
    const box = (q) => ({ x0: q.c.x - q.w / 2, x1: q.c.x + q.w / 2, y0: q.c.y - q.h / 2, y1: q.c.y + q.h / 2 });
    const ov = (A, B, m = 4) => A.x0 < B.x1 + m && B.x0 < A.x1 + m && A.y0 < B.y1 + m && B.y0 < A.y1 + m;
    const hitsShapes = (R) => { for (let i = 0; i <= 6; i++) for (let j = 0; j <= 3; j++) { const pt = { x: R.x0 - 3 + (R.x1 - R.x0 + 6) * i / 6, y: R.y0 - 3 + (R.y1 - R.y0 + 6) * j / 3 };
        for (const d of ids) if (inPoly(pt, poly[d])) return true; }
      for (const d of ids) for (const p of poly[d]) if (p.x > R.x0 - 3 && p.x < R.x1 + 3 && p.y > R.y0 - 3 && p.y < R.y1 + 3) return true; return false; };
    const mr = $("map").getBoundingClientRect(), forb = [];
    for (const el of [document.querySelector("#map .leaflet-control-zoom"), $("timeBanner"), $("sky"), $("legend"), document.querySelector("#map .leaflet-control-attribution")]) {
      if (!el) continue; const r = el.getBoundingClientRect(); if (!r.width) continue;
      forb.push({ x0: r.left - mr.left, x1: r.right - mr.left, y0: r.top - mr.top, y1: r.bottom - mr.top });
    }
    // label sizes from the page's own style
    const probe = document.createElement("div"); probe.style.cssText = "position:absolute;left:-9999px;top:0;visibility:hidden"; document.body.appendChild(probe);
    const all = ids.flatMap((d) => poly[d]), G = { x: all.reduce((a, p) => a + p.x, 0) / all.length, y: all.reduce((a, p) => a + p.y, 0) / all.length };
    const L0 = {};
    for (const d of ids) {
      probe.innerHTML = labHtml(d, withVal ? '<br><span class="uf">0.00</span>' : ""); const t = probe.firstChild;
      const w = t.offsetWidth + 2, h = t.offsetHeight + 2;
      const c = { x: poly[d].reduce((a, p) => a + p.x, 0) / poly[d].length, y: poly[d].reduce((a, p) => a + p.y, 0) / poly[d].length };
      let dx = c.x - G.x, dy = c.y - G.y; const n = Math.hypot(dx, dy) || 1; dx /= n; dy /= n;
      let O = poly[d][0], best = -Infinity; for (const p of poly[d]) { const v = (p.x - G.x) * dx + (p.y - G.y) * dy; if (v > best) { best = v; O = p; } }
      const ext = Math.abs(dx) * w / 2 + Math.abs(dy) * h / 2;
      L0[d] = { w, h, dir: { x: dx, y: dy }, O, cen: c, c: { x: O.x + dx * (ext + 22), y: O.y + dy * (ext + 22) } };
    }
    probe.remove();
    // resolve: push out of the districts along the outward direction; push labels apart; keep clear of the page controls
    for (let it = 0; it < 400; it++) {
      let moved = false;
      for (const d of ids) {
        const q = L0[d], R = box(q);
        if (hitsShapes(R)) { q.c.x += q.dir.x * 3; q.c.y += q.dir.y * 3; moved = true; continue; }
        for (const F of forb) if (ov(R, F, 6)) {
          const fx = (F.x0 + F.x1) / 2, fy = (F.y0 + F.y1) / 2, vx = q.c.x - fx, vy = q.c.y - fy;
          // slide along the district edge (perpendicular to the outward direction), away from the control
          const px = -q.dir.y, py = q.dir.x, sgn = vx * px + vy * py >= 0 ? 1 : -1;
          q.c.x += px * sgn * 3; q.c.y += py * sgn * 3; moved = true;
        }
        for (const e of ids) if (e !== d && ov(R, box(L0[e]), 6)) {
          const o = L0[e], vx = q.c.x - o.c.x, vy = q.c.y - o.c.y, n = Math.hypot(vx, vy) || 1;
          q.c.x += (vx / n) * 2; q.c.y += (vy / n) * 2; moved = true;
        }
        q.c.x = Math.max(q.w / 2 + 4, Math.min(sz.x - q.w / 2 - 4, q.c.x)); q.c.y = Math.max(q.h / 2 + 4, Math.min(sz.y - q.h / 2 - 4, q.c.y));
      }
      if (!moved) break;
    }
    const out = {};
    for (const d of ids) {
      const q = L0[d], R = box(q);
      const issue = hitsShapes(R) || forb.some((F) => ov(R, F, 2)) || ids.some((e) => e !== d && ov(R, box(L0[e]), 2));
      // leader line: from the label edge to a point 7 px inside the district's outer edge
      const a = { x: Math.max(R.x0, Math.min(R.x1, q.O.x)), y: Math.max(R.y0, Math.min(R.y1, q.O.y)) };
      const ix = q.cen.x - q.O.x, iy = q.cen.y - q.O.y, ni = Math.hypot(ix, iy) || 1;
      out[d] = { c: q.c, a, b: { x: q.O.x + ix / ni * 7, y: q.O.y + iy / ni * 7 }, issue };
    }
    return out;
  }

  async function drawBerlin() {
    const M = S.maps.berlin || (S.maps.berlin = await data("maps_berlin"));
    newMap(true);
    map.attributionControl.addAttribution('Roads: © <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap contributors</a> (ODbL) via <a href="https://github.com/matsim-scenarios/matsim-berlin" target="_blank" rel="noopener">MATSim Open Berlin v7.0</a> (CC BY 4.0) · Planning areas: Amt für Statistik Berlin-Brandenburg, <a href="https://www.berlin.de/sen/sbw/stadtdaten/stadtwissen/sozialraumorientierte-planungsgrundlagen/lebensweltlich-orientierte-raeume/" target="_blank" rel="noopener">LOR</a> (CC BY 3.0 DE) · <a href="#" id="srcLink">How this example is built</a>');
    S.areaLayers = new Map();
    L.geoJSON(M.geojson, {
      renderer: svgA, style: () => ({ weight: 0.9, color: "#5e6e73", fillOpacity: 1 }),
      onEachFeature: (f, layer) => { const id = +f.properties.district_id; layer.areaId = id; layer.on("click", () => select(id)); S.areaLayers.set(id, layer); },
    }).addTo(L_.areas);
    if (!M._streets) M._streets = M.streets.map((f) => { const pts = []; let a = f[0], b = f[1]; pts.push([a / 1e5, b / 1e5]);
      for (let i = 2; i < f.length; i += 2) { a += f[i]; b += f[i + 1]; pts.push([a / 1e5, b / 1e5]); } return pts; });
    L.polyline(M._streets, { renderer: canR, weight: 0.5, color: "#5d6b72", opacity: 0.28, interactive: false, smoothFactor: 0.6 }).addTo(L_.roads);
    L.polyline(M.city_outline, { renderer: svgR, color: "#3d4a4d", weight: 1, fill: false, interactive: false }).addTo(L_.outline);
    S.ringLine = L.polyline(M.ring_outline, { renderer: svgR, color: "#000", weight: 2.4, fill: false, interactive: false });
    S.darkLine = L.polyline(M.dark_outline, { renderer: svgR, color: "#222", weight: 1.2, fill: false, interactive: false });
    const b = L.geoJSON(M.geojson).getBounds();
    map.fitBounds(b, { padding: [16, 16] });
    map.setMinZoom(map.getZoom() - 1);
    S.initZoom = map.getZoom();
    berlinLabels();
  }
  // planning-area labels: the code at closer zoom levels, with the district name one level closer
  function berlinLabels() {
    if (!L_.labels || S.caseId !== "berlin" || !map) return;
    L_.labels.clearLayers();
    const z = map.getZoom() - (S.initZoom ?? map.getZoom());
    if (z < 0.75) return;
    for (const n of Object.values(S.paper.names.berlin)) {
      const txt = z >= 1.75 ? `${n.code}<br><span>${n.bezirk}</span>` : n.code;
      L.marker(n.label, { interactive: false, icon: L.divIcon({ className: "", html: `<span class="pa-tag">${txt}</span>`, iconSize: null }) }).addTo(L_.labels);
    }
  }

  // ------------------------------------------------------------------ map state over time
  // Outage views: the paper's map built up from the outage start (completed 30-minute steps); at the end of the outage
  // it is the map of the paper, and it keeps building up afterwards. Normal operation: Berlin always the weekday average
  // (the paper's map); six district: while playing the utilisation factor of the current 30 minutes (average of 10
  // simulations), paused or at the end the weekday average.
  function mapState() {
    if (!isOutage()) {
      const f = frame();
      if (S.caseId === "six" && (S.playing || S.forceNow) && S.T < f.hi - 1e-6) { const k = Math.min(Math.floor(S.T / 0.5 + 1e-9), 575); return { kind: "now", k, key: "n" + k }; }
      return { kind: "static", key: "static" };
    }
    const O = S.caseId === "six" ? S.paper.six_outage : S.paper.ber_outage, E = O.cum_ends, T = S.T;
    if (T < 0) return { kind: "pre", key: "pre" };
    let lo = 0, hi = E.length - 1, idx = -1;
    while (lo <= hi) { const m = (lo + hi) >> 1; if (E[m] <= T + 1e-9) { idx = m; lo = m + 1; } else hi = m - 1; }
    if (idx < 0) return { kind: "zero", key: "zero" };
    return { kind: "step", idx, end: E[idx], paper: Math.abs(E[idx] - O.dur) < 1e-6, key: "s" + idx };
  }
  function sixVals(st) {
    const C = S.paper.six_outage.resp[S.sc].cum;
    if (st.kind !== "step") return { perport: {}, arrows: {}, colour: {} };
    return { perport: C.perport[st.idx], arrows: C.arrows[st.idx], colour: C.colour[st.idx] };
  }
  function berVals(st, kind) {
    const O = S.paper.ber_outage, C = O.resp[S.sc].cum[kind];
    if (st.kind !== "step") return { values: {}, colour: null };
    const ci = C.colour_index[st.idx], col = {};
    for (const a in ci) col[a] = O.palette[kind][ci[a]];
    return { values: C.values[st.idx], colour: col };
  }
  // six district normal map: one colour ramp over 0 to 1 for the weekday average and for the playing map
  function sixColour(v) {
    if (!Number.isFinite(v)) return "#D9D9D9";
    const A = S.paper.six_normal.fill.anchors, x = Math.min(1, Math.max(0, v));
    let i = 0; while (i < A.length - 2 && x > A[i + 1][0]) i++;
    const [x0, c0] = A[i], [x1, c1] = A[i + 1], f = x1 > x0 ? (x - x0) / (x1 - x0) : 0;
    const p = (h) => [1, 3, 5].map((j) => parseInt(h.slice(j, j + 2), 16));
    const a = p(c0), b = p(c1);
    return "#" + a.map((q, k) => Math.round(q + (b[k] - q) * f).toString(16).padStart(2, "0")).join("");
  }
  function sixNow(d, st) { return (S.paper.six_normal.area.mean[d] || [])[st.k]; }
  function paintAreas(force) {
    const P = S.paper, st = mapState(), key = [S.caseId, S.sc, S.ind, S.sel, st.key, noPower()].join("|");
    if (!force && key === S.mapKey) return;
    S.mapKey = key; S.mapSt = st;
    let col = {}, dark = new Set(), tipVal = () => "";
    if (isOutage()) {
      if (S.caseId === "six") {
        const V = sixVals(st);
        if (st.kind === "step") col = { ...V.colour };
        for (const d of [1, 2, 3, 4, 5, 6]) if (!col[d]) col[d] = "#FFFFFF";
        if (st.kind !== "pre" && noPower()) dark = new Set([4]);
        tipVal = (d) => st.kind === "pre" ? "Before the outage" : d === 4 ? (noPower() ? "No power" : "Power back after the outage")
          : `Since the outage began: ${fmt(V.perport[d] ?? 0, 1)} extra public charging sessions per charging point; ${fmt(V.arrows[d] ?? 0)} extra sessions of District 4 residents`;
        sixLabels(null);
      } else {
        const O = P.ber_outage, V = berVals(st, S.ind);
        if (st.kind !== "pre" && noPower()) dark = new Set(O.dark);
        if (V.colour) col = V.colour; else for (const [id] of S.areaLayers) col[id] = "#F2F2F2";
        tipVal = (a) => st.kind === "pre" ? "Before the outage" : O.dark.includes(a) ? (noPower() ? "No power" : "Power back after the outage") : berTip(a, st);
      }
    } else if (S.caseId === "six") {
      const N = P.six_normal.map, vals = {};
      for (const id of S.areaLayers.keys()) { const d = String(id); vals[d] = st.kind === "now" ? sixNow(d, st) : N[d].m; col[id] = st.kind === "now" ? sixColour(vals[d]) : N[d].colour; }
      tipVal = (id) => (st.kind === "now" ? `Utilisation factor at this time: ${fmt(vals[String(id)], 2)}<br>` : "") + `Utilisation factor, weekday average: ${across(N[String(id)])}`;
      sixLabels(vals);
    } else {
      const N = P.ber_normal.map;
      for (const id of S.areaLayers.keys()) col[id] = N[String(id)] ? N[String(id)].colour : "#D9D9D9";
      tipVal = (id) => N[String(id)] ? `Utilisation factor, weekday average: ${across(N[String(id)])}` : "No public charging point";
    }
    const six = S.caseId === "six";
    for (const [id, layer] of S.areaLayers) {
      const st2 = { fillColor: dark.has(id) ? "url(#hatch)" : (col[id] || "#D9D9D9"), fillOpacity: six && !(S.caseId === "six" && !isOutage() && st.kind !== "now") ? 0.92 : 1,
        color: six ? "#3d4a4d" : "#5e6e73", weight: six ? 1.2 : 0.9 };
      if (id === S.sel) Object.assign(st2, { color: "#17323d", weight: 3.4 });
      layer.setStyle(st2);
      if (layer._path) layer._path.setAttribute("fill", st2.fillColor);
      const tip = `<b>${areaName(id)}</b><br>${tipVal(id)}`;
      if (layer.getTooltip()) layer.setTooltipContent(tip); else layer.bindTooltip(tip, { sticky: true, className: "area-tip" });
      if (id === S.sel) layer.bringToFront();
    }
    if (S.caseId === "berlin") {
      for (const l of [S.ringLine, S.darkLine]) if (l && map.hasLayer(l)) map.removeLayer(l);
      if (isOutage()) { if (st.kind !== "pre") S.darkLine.addTo(L_.outline); S.ringLine.addTo(L_.outline); }
    }
    drawArrows();
    selectionBox();
    $("map").dataset.mapStep = st.key;
  }
  function berTip(a, st) {
    const g = (k) => berVals(st, k).values[a];
    return `Since the outage began: utilisation factor increase ${sgn(g("uf"))} %, connection reliability change ${sgn(g("rel"), 2)}, waiting time increase ${sgn(g("wait"), 1)} min`;
  }
  // Arrows of Figure 9: additional public charging sessions of District 4 residents per receiving district since the
  // outage began (drawn from 100 sessions). Width keeps the paper's rule w = k (0.35 + v / 950),
  // here with k = 1 px; the arrow bends slightly (always to the same side) so that arrows from District 4 do not lie on
  // top of each other or along a road; colour = the response colour of the curves.
  function drawArrows() {
    if (!L_.arrows) return;
    L_.arrows.clearLayers();
    if (S.caseId !== "six" || !isOutage() || !map || !S.maps.six || !S.paper) return;
    const M = S.maps.six, V = sixVals(mapState()), src = M.poles["4"];
    for (const d of ["1", "2", "3", "5", "6"]) {
      const v = V.arrows[d] || 0; if (v < 100) continue;
      const a = map.latLngToContainerPoint(xy6(src[0], src[1])), b = map.latLngToContainerPoint(xy6(M.poles[d][0], M.poles[d][1]));
      const dx = b.x - a.x, dy = b.y - a.y, len = Math.hypot(dx, dy), ux = dx / len, uy = dy / len, px = -uy, py = ux;
      const w = 1.0 * (0.35 + v / 950), hl = Math.max(6, w + 5), hw = w + 5;
      const A = { x: a.x + ux * 12, y: a.y + uy * 12 }, B = { x: b.x - ux * 16, y: b.y - uy * 16 };
      const bend = 0.16 * Math.hypot(B.x - A.x, B.y - A.y), C = { x: (A.x + B.x) / 2 + px * bend, y: (A.y + B.y) / 2 + py * bend };
      const Q = (t) => ({ x: (1 - t) * (1 - t) * A.x + 2 * (1 - t) * t * C.x + t * t * B.x, y: (1 - t) * (1 - t) * A.y + 2 * (1 - t) * t * C.y + t * t * B.y });
      const D = (t) => { const x = 2 * (1 - t) * (C.x - A.x) + 2 * t * (B.x - C.x), y = 2 * (1 - t) * (C.y - A.y) + 2 * t * (B.y - C.y), n = Math.hypot(x, y) || 1; return { x: x / n, y: y / n }; };
      // shaft up to the start of the head (arc length approximated by the chord), then the head along the end tangent
      const total = Math.hypot(B.x - A.x, B.y - A.y) * 1.03, tH = Math.max(0.05, 1 - hl / total), N = 24, left = [], right = [];
      for (let i = 0; i <= N; i++) { const t = (tH * i) / N, q = Q(t), g = D(t); left.push([q.x - g.y * w / 2, q.y + g.x * w / 2]); right.push([q.x + g.y * w / 2, q.y - g.x * w / 2]); }
      const H = Q(tH), gE = D(1);
      const pts = [...left, [H.x - gE.y * hw / 2, H.y + gE.x * hw / 2], [B.x, B.y], [H.x + gE.y * hw / 2, H.y - gE.x * hw / 2], ...right.reverse()];
      L.polygon(pts.map((p) => map.containerPointToLatLng(p)), { renderer: svgR, color: "#ffffff", weight: 0.3, fillColor: RCOL[S.sc], fillOpacity: 0.9 })
        .bindTooltip(`${fmt(v)} extra public charging sessions of District 4 residents in D${d} since the outage began`, { sticky: true, className: "area-tip" }).addTo(L_.arrows);
    }
  }


  // ------------------------------------------------------------------ legend
  function gradBar(fill, label) {
    const ticks = fill.ticks.map((t) => `<span style="left:${(100 * t) / fill.max}%">${t}</span>`).join("");
    const bar = fill.grad.map(([, c]) => `<span style="background:${c}"></span>`).join("");
    return `<div class="blk"><span class="ttl">${label}</span><div class="bar">${bar}</div><div class="ticks">${ticks}</div></div>`;
  }
  function classBar(cl, label, fmtv) {
    const n = cl.length, w = 34 * n, open = cl[n - 1].hi === null || cl[n - 1].hi === undefined;
    const bounds = cl.map((c) => c.lo).concat(open ? [] : [cl[n - 1].hi]);
    const cells = cl.map((c) => `<span style="background:${c.colour}"></span>`).join("");
    const ticks = bounds.map((b, i) => `<span style="left:${(100 * i) / n}%">${fmtv(b)}</span>`).join("");
    return `<div class="blk"><span class="ttl">${label}</span><div class="bar" style="width:${w}px">${cells}</div><div class="ticks" style="width:${w}px">${ticks}</div></div>`;
  }
  function legend() {
    const P = S.paper; let h = "";
    if (S.caseId === "six") {
      if (isOutage()) {
        h += gradBar(P.six_outage.fill, "Extra public charging sessions per charging point since the outage began");
        h += `<div class="blk"><span class="ttl">Extra sessions of District 4 residents</span><span class="row"><i class="sw arrow" style="background:${RCOL[S.sc]}"></i>1,000 <i class="sw arrow big" style="background:${RCOL[S.sc]}"></i>5,000</span>${noPower() ? `<span class="row"><i class="sw hatch"></i>District 4: no power</span>` : ""}</div>`;
      } else {
        const now = mapState().kind === "now";
        h += now ? gradBar(P.six_normal.fill, "Utilisation factor at this time") : gradBar(P.six_normal.fill_paper, "Utilisation factor, weekday average");
      }
      if (S.sixLayer) {
        h += `<div class="blk"><span class="row"><i class="sw road"></i>Road</span><span class="row"><i class="sw station"></i>Charging station</span></div>`;
        h += `<div class="blk"><span class="row"><i class="sw home"></i>Homes of EV owners</span><span class="row"><i class="sw work"></i>Workplaces</span><span class="row"><i class="sw shop"></i>Shops and other destinations</span></div>`;
      }
    } else {
      if (isOutage()) {
        const O = P.ber_outage, cl = O.classes[S.ind];
        const lab = { uf: "Utilisation factor increase since the outage began (%)", rel: "Connection reliability change since the outage began", wait: "Waiting time increase since the outage began (min)" }[S.ind];
        h += `<div class="blk full"><span class="ttl">Map colour</span><div class="seg seg-legend" id="indSegL">${[["uf", "Utilisation factor increase"], ["rel", "Connection reliability change"], ["wait", "Waiting time increase"]].map(([v, t]) => `<button data-v="${v}" class="${v === S.ind ? "on" : ""}">${t}</button>`).join("")}</div></div>`;
        h += classBar(cl, lab, (v) => (S.ind === "rel" ? (v === 0 ? "0" : String(v).replace("-", "−")) : String(v)));
        h += `<div class="blk">${noPower() ? `<span class="row"><i class="sw hatch"></i>Outage area: no power</span>` : `<span class="row"><i class="sw outline"></i>Outage area: power back</span>`}<span class="row"><i class="sw ring"></i>13 planning areas around the outage area</span></div>`;
      } else h += gradBar(P.ber_normal.fill, "Utilisation factor, weekday average");
      h += `<div class="blk"><span class="row"><i class="sw road"></i>Road</span></div>`;
    }
    if ($("legend").innerHTML === h) return;   // called on every time step
    $("legend").innerHTML = h;
    const seg = $("indSegL");
    if (seg) seg.onclick = (e) => { const v = e.target.dataset.v; if (v && v !== S.ind) { S.ind = v; paintAreas(true); legend(); } };
  }

  // ------------------------------------------------------------------ charts
  const PLOT_CFG = { displayModeBar: false, responsive: true };
  function dayTicks(f) {
    const vals = [], text = [];
    for (let d = Math.floor((f.base + f.lo) / 24); d * 24 + 12 <= f.base + f.hi; d++) {
      if (d * 24 + 12 < f.base + f.lo) continue;
      vals.push(iso(d * 24 + 12)); text.push(`${DAYS[((d % 7) + 7) % 7]} ${d + 1}`);
    }
    return { vals, text };
  }
  function baseLayout(xKind, yr, ytitle) {
    const f = frame();
    const lay = { margin: { l: 58, r: 12, t: 6, b: 30 }, paper_bgcolor: "#fff", plot_bgcolor: "#fff", showlegend: false, hovermode: "x unified",
      font: { family: "system-ui, -apple-system, Segoe UI, Roboto, sans-serif", size: 11, color: "#2b3d40" },
      hoverlabel: { bgcolor: "#fff", bordercolor: "#c9d3d1", font: { size: 11 } },
      yaxis: { range: yr, gridcolor: "#eef2f1", zeroline: false, linecolor: "#9aa", ticks: "outside", ticklen: 3, title: { text: ytitle || "", font: { size: 10.5 } } },
      shapes: [] };
    if (!yr) lay.yaxis.autorange = true;
    if (xKind === "hour") {
      lay.xaxis = { range: [0, 24], tickvals: [0, 6, 12, 18, 24], ticktext: ["0", "6", "12", "18", "24"], gridcolor: "#eef2f1", linecolor: "#9aa", ticks: "outside", ticklen: 3, title: { text: "Hour of the day", font: { size: 10.5 } }, hoverformat: ".1f" };
      return lay;
    }
    const tk = dayTicks(f);
    lay.xaxis = { type: "date", range: [iso(f.base + f.lo), iso(f.base + f.hi)], tickvals: tk.vals, ticktext: tk.text, hoverformat: "%a %H:%M",
      linecolor: "#9aa", ticks: "", showgrid: false };
    for (let d = Math.ceil((f.base + f.lo) / 24); d * 24 < f.base + f.hi; d++) lay.shapes.push({ type: "line", xref: "x", yref: "paper", x0: iso(24 * d), x1: iso(24 * d), y0: 0, y1: 1, line: { color: "#eef2f1", width: 1 }, layer: "below" });
    if (xKind === "outage") {
      lay.shapes.push({ type: "rect", xref: "x", yref: "paper", x0: iso(f.base), x1: iso(f.base + f.dur), y0: 0, y1: 1, fillcolor: OUTAGE_BG, line: { width: 0 }, layer: "below" });
      for (const x of [0, f.dur]) lay.shapes.push({ type: "line", xref: "x", yref: "paper", x0: iso(f.base + x), x1: iso(f.base + x), y0: 0, y1: 1, line: { color: "#404040", width: 0.6 }, layer: "below" });
    }
    return lay;
  }
  function band(x, lo, hi, col, alpha) {
    return [{ x, y: nn(lo), mode: "lines", line: { width: 0 }, hoverinfo: "skip", showlegend: false },
            { x, y: nn(hi), mode: "lines", line: { width: 0 }, fill: "tonexty", fillcolor: hexA(col, alpha), hoverinfo: "skip" }];
  }
  function lineT(x, y, col, name, unit, d, extra, lo, hi) {
    const t = { x, y: nn(y), mode: "lines", line: { color: col, width: 1.6 }, name, hovertemplate: `%{y:,.${d}f}${unit}<extra>${name}</extra>` };
    if (lo && hi) {
      const L0 = nn(lo), H0 = nn(hi);
      t.customdata = L0.map((v, i) => [v, H0[i]]);
      t.hovertemplate = `%{y:,.${d}f}${unit} (range %{customdata[0]:,.${d}f} to %{customdata[1]:,.${d}f})<extra>${name}</extra>`;
    }
    return Object.assign(t, extra || {});
  }
  function addChart(holder, id, title, key) {
    const el = document.createElement("div"); el.className = "chart";
    el.innerHTML = `<h3>${title}</h3>${key ? `<div class="chart-key mini">${key}</div>` : ""}<div class="plot" id="${id}"></div>`;
    holder.appendChild(el); return id;
  }
  const hOf = (x) => (typeof x === "string" ? (Date.parse(x + "Z") - MON) / 3600000 : x);
  function plot(list, id, traces, lay, dynamic = true, cursor = true) {
    for (const t of traces) t._h = (t.x || []).map(hOf);
    const p = { id, lay, traces, dynamic, cursor };
    list.push(p);
    p.ready = Plotly.newPlot(id, cut(p), withCursor(p), PLOT_CFG);
  }
  function cut(p) {
    const f = frame();
    if (p.dailyShape) return dailyTraces();
    if (!p.dynamic || S.full || S.T >= f.hi - 1e-6) return p.traces.map(({ _h, ...t }) => t);   // S.full: first view, complete curves
    const lim = f.base + S.T + 1e-6;
    return p.traces.map(({ _h, ...t }) => {
      let n = 0; while (n < _h.length && _h[n] <= lim) n++;
      const o = { ...t, x: t.x.slice(0, n), y: t.y.slice(0, n) };
      if (t.customdata) o.customdata = t.customdata.slice(0, n);
      return o;
    });
  }
  // the time axis first shows the paper's window (outage −12 to +72 h, normal operation the first week) and widens
  // with the time bar up to the whole simulated period
  function withCursor(p) {
    if (p.lay.xaxis && p.lay.xaxis.type === "date") {
      const f = frame(), end = f.hi;   // the whole view at all times
      p.lay.xaxis.range = [iso(f.base + f.lo), iso(f.base + end)];
    }
    if (p.dailyShape) return { ...p.lay, annotations: S.T < 24 - 1e-9 ? [{ text: "Builds up after the first full day", xref: "paper", yref: "paper", x: 0.5, y: 0.5,
      showarrow: false, font: { size: 12, color: "#5b6b6e" } }] : [] };
    if (!p.cursor) return p.lay;
    const x = iso(frame().base + S.T);
    return { ...p.lay, shapes: (p.lay.shapes || []).concat([{ name: "cursor", type: "line", xref: "x", yref: "paper", x0: x, x1: x, y0: 0, y1: 1, line: { color: "#17323d", width: 1.2 } }]) };
  }
  function redrawCharts() {
    if (S.panelBusy) return;   // the panel is being redrawn; it redraws the charts at the current time when it ends
    for (const p of S.plots.concat(S.morePlots)) { const el = $(p.id); if (el) Plotly.react(el, cut(p), withCursor(p), PLOT_CFG); }
  }

  // daily load profile (Figure 7d), built up over the days of the analysed week played so far (Day 1 to Day 7 of the
  // dashboard = simulated days 3 to 9, the days the paper averages): per simulation and 30 minutes the average over the
  // days played, divided by its daily average; average and range over the 10 simulations. A profile relative to the
  // daily average needs one full day, so the chart stays empty during Day 1 ("Builds up after the first full day").
  // At the end of Day 7 (and later) it equals the paper's Figure 7d curve.
  function dailyTraces() {
    const D = (S.caseId === "six" ? S.paper.six_normal : S.paper.ber_normal).daily, R = D.per_run_day_bin, nd = R[0].length, played = Math.max(0, Math.min(S.T, nd * 24));
    if (played < 24 - 1e-9) return [];
    const prof = R.map((run) => {
      const s = new Array(48).fill(0), c = new Array(48).fill(0);
      for (let d = 0; d < nd; d++) for (let b = 0; b < 48; b++) if (d * 24 + b * 0.5 + 0.5 <= played + 1e-9) { s[b] += run[d][b]; c[b] += 1; }
      const m = s.map((v, b) => (c[b] ? v / c[b] : NaN)), ok = m.filter(Number.isFinite), mu = ok.reduce((a, v) => a + v, 0) / (ok.length || 1);
      return m.map((v) => v / mu);
    });
    const h = Array.from({ length: 48 }, (_, b) => b * 0.5), mean = [], lo = [], hi = [];
    for (let b = 0; b < 48; b++) { const v = prof.map((q) => q[b]); mean.push(v.reduce((a, x) => a + x, 0) / v.length); lo.push(Math.min(...v)); hi.push(Math.max(...v)); }
    return [...band(h, lo, hi, OURS, 0.25), lineT(h, mean, OURS, AVG, "", 2, { line: { color: OURS, width: 1.5 } }, lo, hi)];
  }

  function chartsSixOutage(holder) {
    const O = S.paper.six_outage, R = O.resp[S.sc], f = frame(), col = RCOL[S.sc], bcol = BANDCOL[S.sc];
    const sel = S.sel && S.sel !== 4 ? String(S.sel) : null;
    const spec = [["uf_inc", "Utilisation factor increase (%)", [0, 1010], " %", 0, [0, 250, 500, 750, 1000]],
                  ["drconn", "Connection reliability change", [-1.03, 0.03], "", 2, [-1, -0.75, -0.5, -0.25, 0]],
                  ["wt", "Waiting time (min)", [0, 202], " min", 1, [0, 50, 100, 150, 200]]];
    for (const [key, title, yr, unit, d, tv] of spec) {
      const p = R.paper[key], x = p.t.map((t) => iso(f.base + t)), tr = [];
      const id = addChart(holder, "c_" + key, title, key === "wt" ? `<span>Average over all EVs charging or trying to charge, as in the paper: EVs charging at home or at work count with 0 min, and EVs with an empty battery count while they search and are towed</span>` : "");
      if (sel) {
        const q = R.district[key][sel];
        tr.push(lineT(x, p.m, "#b5b5b5", "Most affected district with power", unit, d, { line: { color: "#b5b5b5", width: 1.4 } }));
        tr.push(...band(x, q.lo, q.hi, bcol, 0.22));
        tr.push(lineT(x, key === "wt" ? q.nm : p.nm, NORMAL_C, WITHOUT, unit, d, { line: { color: NORMAL_C, width: 1, dash: "dash" }, hoverinfo: key === "wt" ? undefined : "skip" }));
        tr.push(lineT(x, q.m, col, sixName(sel), unit, d, null, q.lo, q.hi));
      } else {
        tr.push(...band(x, p.lo, p.hi, bcol, 0.22));
        tr.push(lineT(x, p.nm, NORMAL_C, WITHOUT, unit, d, { line: { color: NORMAL_C, width: 1, dash: "dash" }, hoverinfo: key === "wt" ? undefined : "skip" }));
        tr.push(lineT(x, p.m, col, AVG, unit, d, null, p.lo, p.hi));
      }
      const lay = baseLayout("outage", yr);
      lay.yaxis.tickvals = tv; lay.yaxis.tickformat = key === "drconn" ? ".2f" : ",d";
      plot(S.plots, id, tr, lay);
    }
  }
  function chartsBerOutage(holder) {
    const O = S.paper.ber_outage, R = O.resp[S.sc].ring, f = frame(), col = RCOL[S.sc], bcol = BANDCOL[S.sc];
    const ext = (k, fn) => fn(...RESP.map((r) => fn(...nn(O.resp[r].ring[k][fn === Math.max ? "hi" : "lo"]).filter(Number.isFinite))));
    const ymax = (k) => { const v = ext(k, Math.max); const st = v > 200 ? 100 : v > 100 ? 50 : 20; return Math.ceil(v / st) * st; };
    const spec = [["uf", "Utilisation factor increase (%)", [0, ymax("uf")], " %", 0],
                  ["rel", "Connection reliability change", [Math.floor(ext("rel", Math.min) * 10) / 10 - 0.02, 0.04], "", 2],
                  ["wait", "Waiting time (min)", [0, ymax("wait")], " min", 1]];
    for (const [key, title, yr, unit, d] of spec) {
      const p = R[key], x = p.t.map((t) => iso(f.base + t));
      const id = addChart(holder, "c_" + key, title, key === "wait" ? `<span>Average over all EVs charging or trying to charge, as in the paper: EVs charging at home or at work count with 0 min, and EVs with an empty battery count while they search and are towed</span>` : "");
      const tr = [...band(x, p.lo, p.hi, bcol, 0.22),
        key === "wait" ? lineT(x, p.nm, NORMAL_C, WITHOUT, unit, d, { line: { color: NORMAL_C, width: 1, dash: "dash" } })
          : { x, y: x.map(() => 0), mode: "lines", line: { color: NORMAL_C, width: 1, dash: "dash" }, hoverinfo: "skip" },
        lineT(x, p.m, col, AVG, unit, d, null, p.lo, p.hi)];
      if (key === "wait" && p.n) {   // waiting time wording of the outage charts
        const L = tr[tr.length - 1];
        L.customdata = L.customdata.map((c, i) => [c[0], c[1], p.n[i], p.waiting[i], p.low[i]]);
        L.hovertemplate = `%{y:,.1f} min (range %{customdata[0]:,.1f} to %{customdata[1]:,.1f}), average over %{customdata[2]:,.0f} EVs charging or trying to charge in this half hour: %{customdata[3]:,.0f} waiting for a free charger, %{customdata[4]:,.0f} of them with an almost empty battery (5 % or less)<extra>${AVG}</extra>`;
      }
      const lay = baseLayout("outage", yr); lay.yaxis.tickformat = key === "rel" ? ".2f" : ",d";   // as the six district case
      plot(S.plots, id, tr, lay);
    }
  }
  function chartsNormal(holder) {
    const six = S.caseId === "six", N = six ? S.paper.six_normal : S.paper.ber_normal, f = frame();
    const xw = (t) => t.map((v) => iso(f.base + v));
    let id = addChart(holder, "c_power", "Charging power per EV (kW)",
      ["public", "home", "work"].map((k) => `<span><i style="border-color:${LCOL[k]}"></i>${LLAB[k]}</span>`).join(""));
    let tr = [];
    for (const k of ["public", "home", "work"]) { const p = N.power[k]; tr.push(...band(xw(p.t), p.lo, p.hi, LCOL[k], 0.3)); }
    for (const k of ["public", "home", "work"]) { const p = N.power[k]; tr.push(lineT(xw(p.t), p.m, LCOL[k], LLAB[k], " kW", 2, { line: { color: LCOL[k], width: 1.2 } }, p.lo, p.hi)); }
    plot(S.plots, id, tr, baseLayout("week", [0, six ? 1.6 : 0.66]));
    id = addChart(holder, "c_uf", "Utilisation factor");
    const u = N.uf, x = xw(u.t);
    tr = [...band(x, u.lo, u.hi, OURS, 0.3), lineT(x, u.m, OURS, AVG, "", 3, { line: { color: OURS, width: 1.2 } }, u.lo, u.hi)];
    plot(S.plots, id, tr, baseLayout("week", [0, six ? 0.7 : 0.4]));
    {
      id = addChart(holder, "c_daily", "Daily shape of the electricity demand, relative to its daily average");
      const lay = baseLayout("hour", six ? [0.6, 1.36] : [0.4, 1.6]);
      lay.shapes.push({ type: "line", xref: "paper", x0: 0, x1: 1, y0: 1, y1: 1, line: { color: "#8c8c8c", width: 0.8, dash: "dot" }, layer: "below" });
      lay.hovermode = "x";
      const p = { id, lay, traces: [], dynamic: true, cursor: false, dailyShape: true };
      S.plots.push(p); Plotly.newPlot(id, cut(p), withCursor(p), PLOT_CFG);
    }
  }

  // normal operation, both cases, below the paper's charts: electricity demand, EV
  // charging by location, waiting time of charging cars, nodal voltage deviation and thermal loading ratio (average of
  // all districts or planning areas); same 10 simulations, average and range
  function chartsNormalMore(holder) {
    const six = S.caseId === "six", D = S.more[six ? "six" : "ber"].normal, f = frame();
    const xs = (s) => s.t.map((t) => iso(f.base + t));
    const top = (list, mn) => { let hi = mn; for (const a of list) for (const v of a || []) if (v !== null && Number.isFinite(v)) hi = Math.max(hi, v); return hi * 1.05; };
    {
      const b = D.base, e = D.ev, x = xs(b), tot = nn(b.m).map((v, i) => v + nn(e.m)[i]);
      const id = addChart(holder, "c_load", "Electricity demand (MW)",
        `<span><i class="band" style="background:#cfd6d8"></i>Base load</span><span><i class="band" style="background:${hexA(OURS, 0.35)}"></i>EV charging</span>`);
      const tr = [{ x, y: nn(b.m), mode: "lines", line: { color: "#9aa6a9", width: 1 }, fill: "tozeroy", fillcolor: "#cfd6d8", name: "Base load", hovertemplate: "%{y:,.1f} MW<extra>Base load</extra>" },
        { x, y: tot, mode: "lines", line: { color: OURS, width: 1.2 }, fill: "tonexty", fillcolor: hexA(OURS, 0.35), customdata: nn(e.m), name: "Total", hovertemplate: "%{y:,.1f} MW, of which EV charging %{customdata:,.1f} MW<extra>Total</extra>" }];
      { const lay = baseLayout("week", [0, top([tot], 0)], ""); lay.yaxis.tickformat = ",d"; plot(S.plots, id, tr, lay); }
    }
    {
      const id = addChart(holder, "c_loc", "EV charging by location (MW)",
        ["public", "home", "work"].map((k) => `<span><i style="border-color:${LCOL[k]}"></i>${LLAB[k]}</span>`).join(""));
      const tr = [];
      for (const k of ["public", "home", "work"]) { const q = D[k], x = xs(q); tr.push(...band(x, q.lo, q.hi, LCOL[k], 0.2)); tr.push(lineT(x, q.m, LCOL[k], LLAB[k], " MW", 1, { line: { color: LCOL[k], width: 1.4 } }, q.lo, q.hi)); }
      { const lay = baseLayout("week", [0, top(["public", "home", "work"].map((k) => D[k].hi), 0)], ""); lay.yaxis.tickformat = ",d"; plot(S.plots, id, tr, lay); }
    }
    const one = (k, title, unit, d, mn, dtick, note) => {
      const q = D[k]; if (!q) return;
      const x = xs(q), id = addChart(holder, "c_" + k, title, note ? `<span>${note}</span>` : "");
      const lay = baseLayout("week", [0, Math.max(mn, top([q.hi], 0))], "");
      if (dtick && top([q.hi], 0) <= mn) lay.yaxis.dtick = dtick;
      plot(S.plots, id, [...band(x, q.lo, q.hi, OURS, 0.3), lineT(x, q.m, OURS, AVG, unit, d, { line: { color: OURS, width: 1.2 } }, q.lo, q.hi)], lay);
    };
    one("waitc", "Waiting time of charging EVs (min)", " min", 1, 10, 2, "Only EVs that end up charging; EVs that give up or end with an empty battery are not included");
    const all = six ? "all districts" : "all planning areas";
    one(six ? "grid_nvd" : "nvd", `Nodal voltage deviation, average of ${all}`, "", 4, 0.01);
    one(six ? "grid_tlr" : "tlr", `Thermal loading ratio, average of ${all}`, "", 3, 1);
  }

  // ------------------------------------------------------------------ more results
  async function renderMore() {
    const holder = $("moreCharts"), my = (S.moreReq = (S.moreReq || 0) + 1);
    for (const p of S.morePlots) { try { Plotly.purge(p.id); } catch (_) {} }
    S.morePlots = []; holder.innerHTML = "";
    if (!$("more").open || !isOutage()) return;
    S.more = S.more || await data("more");
    if (my !== S.moreReq) return;   // a newer call (opening the section while the view loads) draws the charts
    const six = S.caseId === "six", C = S.more[six ? "six" : "ber"], out = isOutage(), D = out ? C.outage[S.sc] : C.normal, f = frame();
    const col = out ? RCOL[S.sc] : OURS, bcol = out ? BANDCOL[S.sc] : OURS;
    const xs = (s) => s.t.map((t) => iso(f.base + t));
    const kind = out ? "outage" : "week";
    const withoutKey = out ? `<span><i class="dash"></i>${WITHOUT}</span>` : "";
    // y axis from the whole series (not only the part drawn so far) with a minimum range, so a near-zero signal never
    // looks large. The Berlin reliability, waiting time and empty battery charts keep their own axis rule.
    const keepAsBefore = (k) => !six && ["rel", "wait"].includes(k);   // both empty battery charts use the same axis rule
    const span = (list) => { let lo = Infinity, hi = -Infinity; for (const a of list) for (const v of a || []) if (v !== null && Number.isFinite(v)) { lo = Math.min(lo, v); hi = Math.max(hi, v); } return [lo, hi]; };
    const yax = (lay, k, list, mn, opt = {}) => {
      if (keepAsBefore(k)) return lay;
      let [lo, hi] = span(list); if (!Number.isFinite(lo)) return lay;
      lo = Math.min(lo, mn[0]); hi = Math.max(hi, mn[1]);
      const eps = 1e-6 * Math.max(1, Math.abs(hi), Math.abs(lo)); if (lo > mn[0] - eps) lo = mn[0]; if (hi < mn[1] + eps) hi = Math.max(hi, mn[1]);   // rounding noise such as −1e-13 MW
      const pad = 0.04 * (hi - lo), r0 = lo === mn[0] ? lo : lo - pad, r1 = hi === mn[1] ? hi + 0.012 * (hi - lo) : hi + pad;   // a little room so the top tick (1.00, 10) is labelled
      lay.yaxis.range = [opt.floor0 ? 0 : r0, r1]; lay.yaxis.autorange = false;   // floor0: the axis starts at 0 in both cases
      if (opt.dtick && hi - lo <= opt.within + 1e-9) { lay.yaxis.dtick = opt.dtick; lay.yaxis.tick0 = mn[0]; }
      if (opt.fmt) lay.yaxis.tickformat = opt.fmt;
      return lay;
    };
    const MIN = { relchg: [[-0.05, 0.05], { dtick: 0.01, within: 0.1, fmt: ".2f" }], waitinc: [[0, 10], { dtick: 2, within: 10 }],
      reqok: [[95, 100], { dtick: 1, within: 5 }], waitc: [[0, 10], { dtick: 2, within: 10 }],
      rel: [[0.95, 1.0], { dtick: 0.01, within: 0.05, fmt: ".2f" }], wait: [[0, 10], { dtick: 2, within: 10 }], strand: [[0, 10], { dtick: 2, within: 10, fmt: ",d" }], strand_area: [[0, 10], { dtick: 2, within: 10, fmt: ",d" }], strand_extra: [[0, 10], { dtick: 2, within: 10, fmt: ",d", floor0: true }],
      eevp: [[0, 0], {}], grid_nvd: [[0, 0.01], {}], grid_tlr: out ? [[0, 0.1], {}] : [[0, 1], {}], grid_nvd_avg: [[0, 0.01], {}], grid_tlr_avg: [[0, 1], {}], nvd: [[0, 0.01], {}], tlr: [[0, 1], {}] };
    const one = (k, title, unit, d, ytitle) => {
      const s = D[k]; if (!s) return;
      const change = k === "relchg" || k === "waitinc" || k === "strand_extra";   // outage minus the same simulation without outage (paper rule)
      const key = !out ? "" : change ? `<span><i style="border-color:${col}"></i>${AVG}</span>` : `<span><i style="border-color:${col}"></i>Outage</span>${withoutKey}`;
      const x = xs(s), id = addChart(holder, "m_" + k, title, key);
      const tr = [...band(x, s.lo, s.hi, bcol, 0.2)];
      if (out && s.nm) tr.push(lineT(x, s.nm, NORMAL_C, WITHOUT, unit, d, { line: { color: NORMAL_C, width: 1, dash: "dash" } }));
      tr.push(lineT(x, s.m, col, !out || change ? AVG : "Outage", unit, d, null, s.lo, s.hi));
      const [mn, opt] = MIN[k] || [[0, 0], {}];
      plot(S.morePlots, id, tr, yax(baseLayout(kind, null, ytitle), k, [s.lo, s.hi, s.m, s.nm], mn, opt));
    };
    if (!out) {   // electricity demand: normal operation only
      const b = D.base, e = D.ev, x = xs(b), tot = nn(b.m).map((v, i) => v + nn(e.m)[i]);
      const id = addChart(holder, "m_load", "Electricity demand (MW)",
        `<span><i class="band" style="background:#cfd6d8"></i>Base load</span><span><i class="band" style="background:${hexA(OURS, 0.35)}"></i>EV charging</span>`);
      const tr = [{ x, y: nn(b.m), mode: "lines", line: { color: "#9aa6a9", width: 1 }, fill: "tozeroy", fillcolor: "#cfd6d8", name: "Base load", hovertemplate: "%{y:,.1f} MW<extra>Base load</extra>" },
        { x, y: tot, mode: "lines", line: { color: OURS, width: 1.2 }, fill: "tonexty", fillcolor: hexA(OURS, 0.35), customdata: nn(e.m), name: "Total", hovertemplate: "%{y:,.1f} MW, of which EV charging %{customdata:,.1f} MW<extra>Total</extra>" }];
      plot(S.morePlots, id, tr, yax(baseLayout(kind, null, "MW"), "load", [tot], [0, 0]));
    }
    {
      const id = addChart(holder, "m_loc", "EV charging by location (MW)",
        ["public", "home", "work"].map((k) => `<span><i style="border-color:${LCOL[k]}"></i>${LLAB[k]}</span>`).join("") + withoutKey);
      const tr = [];
      for (const k of ["public", "home", "work"]) { const s = D[k], x = xs(s); tr.push(...band(x, s.lo, s.hi, LCOL[k], 0.2)); if (out) tr.push(lineT(x, s.nm, LCOL[k], `${LLAB[k]}, ${WITHOUT.toLowerCase()}`, " MW", 1, { line: { color: LCOL[k], width: 1, dash: "dash" } })); tr.push(lineT(x, s.m, LCOL[k], LLAB[k], " MW", 1, { line: { color: LCOL[k], width: 1.4 } }, s.lo, s.hi)); }
      plot(S.morePlots, id, tr, yax(baseLayout(kind, null, ""), "loc", ["public", "home", "work"].flatMap((k) => [D[k].hi, D[k].nm]), [0, 0]));
    }
    const area = six ? "all districts" : "whole city";
    if (!out) {   // driving, charging and parked in one chart
      const V = [["eevd", "#1f6fd1", "Driving"], ["eevc", "#2e8b57", "Charging"], ["eevp", "#8c6d1f", "Parked"]];
      const id = addChart(holder, "m_state", "EVs driving, charging and parked",
        V.map(([, c, n]) => `<span><i style="border-color:${c}"></i>${n}</span>`).join(""));
      const tr = [];
      for (const [k, c, n] of V) { const s = D[k], x = xs(s); tr.push(...band(x, s.lo, s.hi, c, 0.2)); tr.push(lineT(x, s.m, c, n, " vehicles", 0, { line: { color: c, width: 1.4 } }, s.lo, s.hi)); }
      plot(S.morePlots, id, tr, yax(baseLayout(kind, null, "vehicles"), "state", V.map(([k]) => D[k].hi), [0, 0]));
      // normal operation: share of charging requests (episodes, by start) that end up charging, and the waiting of the
      // cars that charge (episodes that end up charging); both from the episodes the paper's od_data reads
      one("reqok", `Charging requests that end up charging (%), ${area}`, " %", 2, "%");
      one("waitc", `Waiting time of charging EVs (min), ${area}`, " min", 2, "min");
    } else {
      // the outage area and the areas around it: six district case all districts, Berlin the 6 + 13 planning areas
      // extra EVs with an empty battery because of the outage, whole case study,
      // outage run minus the same simulation without outage, per 30 minutes; both cases
      one("strand_extra", "Extra EVs with an empty battery because of the outage", " per 30 min", 1, "");
      // the grid as in normal operation, the average of the areas with power, with the same
      // simulation without outage dashed (six district case: extreme grid case replay)
      const wp = six ? "all districts with power" : "all planning areas with power";
      one("grid_nvd_avg", `Nodal voltage deviation, average of ${wp}`, "", 4, "");
      one("grid_tlr_avg", `Thermal loading ratio, average of ${wp}`, "", 3, "");
    }
    if (six && !out) {
      one("grid_nvd", "Nodal voltage deviation, average of all districts", "", 4, "");
      one("grid_tlr", "Thermal loading ratio, average of all districts", "", 3, "");
    }
    // no grid increase charts in the outage views of either case study
  }

  function chartKey() {
    const outage = isOutage(), col = RCOL[S.sc], bcol = BANDCOL[S.sc];
    let h;
    if (outage) {
      h = S.sel && S.caseId === "six" && S.sel !== 4
        ? `<span><i style="border-color:${col}"></i>${sixName(S.sel)}, ${AVG.toLowerCase()}</span><span><i class="ref"></i>Most affected district with power</span>`
        : `<span><i style="border-color:${col}"></i>${AVG}</span>`;
      h += `<span><i class="band" style="background:${hexA(bcol, 0.22)}"></i>${RANGE}</span><span><i class="dash"></i>${WITHOUT}</span><span><i class="grey"></i>Outage</span>`;
    } else h = `<span><i style="border-color:${OURS}"></i>${AVG}</span><span><i class="band" style="background:${hexA(OURS, 0.3)}"></i>${RANGE}</span>`;
    $("chartKey").innerHTML = h;
  }
  function titles() {
    const six = S.caseId === "six";
    let t, s;
    if (!isOutage()) {
      t = six ? "Six district case · normal operation" : "Berlin · normal operation";
      s = `One week, Monday to Sunday · ${six ? "35,000" : "65,719"} EVs`;
    } else if (six) {
      t = `District 4 outage of 31 h · ${RNAME[S.sc]}`;
      s = S.sel && S.sel !== 4 ? `${sixName(S.sel)} and the most affected district with power` : "Most affected district with power";
    } else {
      t = `Köpenick outage of 31.2 h · ${RNAME[S.sc]}`;
      s = "13 planning areas around the outage area";
    }
    $("viewTitle").textContent = t; $("viewSub").textContent = s;
  }
  function selectionBox() {
    const box = $("selection");
    if (!S.sel || !S.paper) { box.hidden = true; return; }
    const six = S.caseId === "six", name = areaName(S.sel), st = S.mapSt || mapState();
    let vals = "";
    if (!isOutage()) {
      const m = (six ? S.paper.six_normal : S.paper.ber_normal).map[S.sel];
      vals = m ? `<span>Utilisation factor, weekday average: <b>${fmt(m.m, 2)}</b> (${fmt(m.lo, 2)} to ${fmt(m.hi, 2)} across 10 simulations)</span>` : "No public charging point";
    } else if (six) {
      const V = sixVals(st);
      vals = S.sel === 4 ? "No power during the outage. The charts show the most affected district with power." : st.kind === "pre" ? "Before the outage."
        : `<span>Since the outage began: <b>${fmt(V.perport[S.sel] ?? 0, 1)}</b> extra public charging sessions per charging point</span><span><b>${fmt(V.arrows[S.sel] ?? 0)}</b> extra sessions of District 4 residents</span>`;
    } else {
      const O = S.paper.ber_outage, g = (k) => berVals(st, k).values[S.sel];
      vals = O.dark.includes(S.sel) ? "No power during the outage." : st.kind === "pre" ? "Before the outage."
        : `<span>Since the outage began: utilisation factor increase <b>${sgn(g("uf"))} %</b></span><span>connection reliability change <b>${sgn(g("rel"), 2)}</b></span><span>waiting time increase <b>${sgn(g("wait"), 1)} min</b></span>` + (O.ring.includes(S.sel) ? "<span>One of the 13 planning areas around the outage area</span>" : "") + "<span>The charts show the 13 planning areas around the outage area together.</span>";
    }
    box.innerHTML = `<b>${name}</b><span class="vals">${vals}</span><button id="selClear">Show all</button>`;
    box.hidden = false; $("selClear").onclick = () => select(S.sel);
  }
  // panel redraws run one after the other: a redraw waits until the charts of the previous one are drawn, so no chart
  // is removed while Plotly is still drawing it
  function renderPanel() {
    const run = () => { S.panelBusy = true; return renderPanelNow().then(() => Promise.all(S.plots.concat(S.morePlots).map((p) => p.ready).filter(Boolean))).catch(() => {}).then(() => { S.panelBusy = false; redrawCharts(); }); };
    S.panelQ = (S.panelQ || Promise.resolve()).then(run, run);
    return S.panelQ;
  }
  async function renderPanelNow() {
    for (const p of S.plots) { try { Plotly.purge(p.id); } catch (_) {} }
    S.plots = []; $("charts").innerHTML = "";
    titles(); chartKey(); selectionBox();
    $("more").hidden = !isOutage();
    if (!isOutage()) { S.more = S.more || await data("more"); chartsNormal($("charts")); chartsNormalMore($("charts")); } else if (S.caseId === "six") chartsSixOutage($("charts")); else chartsBerOutage($("charts"));
    await renderMore();
  }

  // all data sources of each case study, grouped as the paper's input table (Table 2: six district basis and
  // Berlin basis), with links; opened from the map credit ("All data sources")
  const lk = (u, t) => `<a href="${u}" target="_blank" rel="noopener">${t}</a>`;
  const SRC_RBTS = `Roy Billinton Test System: Billinton et al. (1989), ${lk("https://doi.org/10.1109/59.32623", "doi:10.1109/59.32623")}; Allan et al. (1991), ${lk("https://doi.org/10.1109/59.76730", "doi:10.1109/59.76730")}; P. Bangalore (2011), Development of test system for distribution system reliability analysis, integration of electric vehicles into the distribution system, master's thesis, Chalmers University of Technology, ${lk("https://publications.lib.chalmers.se/records/fulltext/152475.pdf", "PDF")}`;
  // each entry says the source and what EVCN-Simulator builds from it; one closing note on what EVCN-Simulator simulates
  const SRC_NOTE = {
    six: "Using these inputs, EVCN-Simulator simulates how the EVs travel, charge and wait, and how their charging loads the power grid, in normal operation and during the outage. The authors describe the model and its sources in the paper.",
    berlin: "Using these inputs, EVCN-Simulator simulates how the EVs travel, charge and wait, and how their charging loads the power grid, in normal operation and during the outage. The authors describe the model and its sources in the paper.",
  };
  const sixRoads = () => [S.sixLayer ? "Road network, shown on the map" : "Road network (not shown on the map)",
    `Sioux Falls test network (LeBlanc et al., 1975, ${lk("https://doi.org/10.1016/0041-1647(75)90030-1", "doi:10.1016/0041-1647(75)90030-1")}), from Transportation Networks for Research, ${lk("https://github.com/bstabler/TransportationNetworks/tree/master/SiouxFalls", "SiouxFalls files")} (for academic research use). Each district uses one copy of it. The network is not included in the software; ${S.sixLayer ? "the map draws it from your own copy of these files after you run evcn dashboard-map." : "to show it on the map, run evcn dashboard-map with your own copy of these files."}`];
  const SOURCE_ROWS = {
    six: [
      ["Travel", `EVCN-Simulator generates a weekly activity plan for each EV (home, work and other stops), following the activity model of Tang and Wang (2016), ${lk("https://doi.org/10.1109/TSG.2015.2437415", "doi:10.1109/TSG.2015.2437415")}. Trip times and the share of people working on weekdays and weekends come from Mobilität in Deutschland 2023, statistical tables (infas and DLR, 2025), ${lk("https://www.mobilitaet-in-deutschland.de/pdf/infas_Tabellen_MiD2023_7555_Bund.pdf", "PDF")}.`],
      ["EVs", `35,000 EVs, the fleet size of Tang et al. (2023), ${lk("https://doi.org/10.3389/fenrg.2023.1112169", "doi:10.3389/fenrg.2023.1112169")}. EVCN-Simulator gives each EV a vehicle model in proportion to ${lk("https://www.kba.de/SharedDocs/Downloads/DE/Statistik/Fahrzeuge/FZ10/fz10_2025_12.xlsx?__blob=publicationFile", "new registrations in Germany in 2025")} (Kraftfahrt-Bundesamt). Battery size and energy use from ${lk("https://ev-database.org/", "EV Database")}; fast charging curves from ${lk("https://www.fastnedcharging.com/en/brands-overview", "Fastned")}.`],
      ["Public charging", `1,600 charging points, divided among the districts as the minimum number of charging points per region in Tang et al. (2023), Figure 8, rounded. EVCN-Simulator places them at 228 stations.`],
      ["Home and workplace charging", `EVCN-Simulator sets which EVs can charge at home and at work, and at what power, informed by studies of home charging in Germany (Nationale Leitstelle Ladeinfrastruktur, ${lk("https://nationale-leitstelle.de/wp-content/uploads/2024/11/Studie_Einfach_zu_Hause_laden.pdf", "2024")} and ${lk("https://nationale-leitstelle.de/wp-content/uploads/2025/09/Neuauflage-Publikation-Mehrparteienhaeuser.pdf", "2025")}) and of workplace charging (U.S. Department of Energy, ${lk("https://www.energy.gov/sites/default/files/2015/12/f27/105313-5400-BR-0-EERE%20Charging%20Challenge-FINAL_0.pdf", "2015")} and ${lk("https://www.energy.gov/sites/prod/files/2017/01/f34/WPCC_2016%20Annual%20Progress%20Report.pdf", "2017")}).`],
      ["Power grid", `Roy Billinton Test System: Billinton et al. (1989), ${lk("https://doi.org/10.1109/59.32623", "doi:10.1109/59.32623")}; Allan et al. (1991), ${lk("https://doi.org/10.1109/59.76730", "doi:10.1109/59.76730")}; P. Bangalore (2011), master's thesis, Chalmers University of Technology, ${lk("https://publications.lib.chalmers.se/records/fulltext/152475.pdf", "PDF")}. Each district is connected to one node (bus) of the test system. EVCN-Simulator adds each district's charging load to its bus and computes the voltages and the line loading.`],
      ["Outage", `District 4 without power for 31 hours, a scenario chosen for this study.`],
    ],
    berlin: [
      ["Road network, shown on the map", `Network of the MATSim Open Berlin scenario v7.0 (${lk("https://svn.vsp.tu-berlin.de/repos/public-svn/matsim/scenarios/countries/de/berlin/berlin-v7.0/input/", "v7.0 input files")}), built from © ${lk("https://www.openstreetmap.org/copyright", "OpenStreetMap contributors")} (ODbL). Simplified for display.`],
      ["Travel", `Activity plans of the 25 % sample of the MATSim Open Berlin scenario v7.0, ${lk("https://svn.vsp.tu-berlin.de/repos/public-svn/matsim/scenarios/countries/de/berlin/berlin-v7.0/input/", "v7.0 input files")} (CC BY 4.0): Rakow (2026), ${lk("https://doi.org/10.14279/depositonce-25155", "doi:10.14279/depositonce-25155")}; Rakow, Kreuschner and Nagel (2025), ${lk("https://doi.org/10.1016/j.trpro.2025.04.091", "doi:10.1016/j.trpro.2025.04.091")}. EVCN-Simulator selects plans and assigns them to the EVs.`],
      ["EVs", `65,719 EVs. The number per planning area follows the EV stock per postcode in 2023 (Amt für Statistik Berlin-Brandenburg, ${lk("https://daten.berlin.de/datensaetze/elektrofahrzeuge-wfs-3e1829ab", "daten.berlin.de")}). EVCN-Simulator assigns the EVs to households following Straub (2023), ${lk("https://doi.org/10.14279/depositonce-17741", "doi:10.14279/depositonce-17741")}. Battery size and energy use from ${lk("https://ev-database.org/", "EV Database")}; fast charging curves from ${lk("https://www.fastnedcharging.com/en/brands-overview", "Fastned")}.`],
      ["Public charging", `All public charging sites in Berlin in the Bundesnetzagentur Ladesäulenregister (charging point register), editions of 22 April 2026 (sites and charging points) and ${lk("https://data.bundesnetzagentur.de/Bundesnetzagentur/DE/Fachthemen/ElektrizitaetundGas/E-Mobilitaet/Ladesaeulenregister_BNetzA_2026-09-01.csv", "1 September 2026")} (connector types) (CC BY 4.0), assigned to planning areas by EVCN-Simulator.`],
      ["Home and workplace charging", `EVCN-Simulator works out who can charge at home and at work in each planning area from the land use of the ${lk("https://www.berlin.de/sen/stadtentwicklung/planung/flaechennutzungsplanung/flaechennutzungsplan-fnp/", "Flächennutzungsplan Berlin")} (land use plan; Senatsverwaltung für Stadtentwicklung, Bauen und Wohnen, Geoportal Berlin, Datenlizenz Deutschland Zero 2.0) and the parking spaces and charging build out of Reiner Lemoine Institut et al. (2021), Studie Elektromobilität Berlin 2025+, published as the annex to the Senate report to the Main Committee of the Abgeordnetenhaus Berlin, report no. 3262 C of 15 July 2021, ${lk("https://www.parlament-berlin.de/ados/18/Haupt/vorgang/h18-3262.C-v.pdf", "PDF")}.`],
      ["Power grid", `Proxy grid for Berlin built by EVCN-Simulator: a 110 kV supply to each of the 12 Berlin districts, 110 substations (110/10 kV) at locations from © ${lk("https://www.openstreetmap.org/copyright", "OpenStreetMap contributors")} (ODbL), and one 10/0.4 kV connection per planning area. EVCN-Simulator sets the line and transformer ratings. Base load: modelled daily household and commercial shapes approximating the German ${lk("https://www.stromnetz.berlin/files/globalassets/dokumente/netz-nutzen/lastprofile/informationen-standardlastprofile-2023.pdf", "standard load profiles")}, scaled to the city peak of 2.6 GW reported by Stromnetz Berlin.`],
      ["Outage", `Onset time (14:10) and duration (about 31 hours, simulated as 31.2 h) of the outage of the Landjägerstraße substation in Treptow-Köpenick on 19 February 2019, from the Senate of Berlin's answers to written questions ${lk("https://pardok.parlament-berlin.de/starweb/adis/citat/VT/19/SchrAnfr/S19-10538.pdf", "19/10538")} and ${lk("https://pardok.parlament-berlin.de/starweb/adis/citat/VT/19/SchrAnfr/S19-10590.pdf", "19/10590")} (2022). In the simulation the outage starts on the Monday of the simulated week. The six planning areas without power were chosen for this study.`],
      ["Planning areas, shown on the map", `Lebensweltlich orientierte Räume (LOR), the 58 Prognoseräume (forecast areas), status 1 January 2023, Amt für Statistik Berlin-Brandenburg, ${lk("https://daten.berlin.de/datensaetze/lebensweltlich-orientierte-raume-lor-01-01-2021-wfs-34c86848", "daten.berlin.de")} (CC BY 3.0 DE). Simplified for display.`],
    ],
  };
  const SOURCES = { get six() { return [sixRoads(), ...SOURCE_ROWS.six]; }, berlin: SOURCE_ROWS.berlin };
  function showSources() {
    let p = $("srcPanel");
    if (!p) { p = document.createElement("div"); p.id = "srcPanel"; p.className = "src-panel"; $("mapPane").appendChild(p); }
    const six = S.caseId === "six";
    p.innerHTML = `<div class="src-head"><b>How this example is built: data sources and EVCN-Simulator · ${six ? "six district case" : "Berlin"}</b><button id="srcClose" aria-label="Close">×</button></div>`
      + `<dl>${SOURCES[six ? "six" : "berlin"].map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("")}</dl><p class="src-note">${SRC_NOTE[six ? "six" : "berlin"]}</p>`;
    p.hidden = false; $("srcClose").onclick = () => { p.hidden = true; };
  }
  document.addEventListener("click", (e) => { if (e.target && e.target.id === "srcLink") { e.preventDefault(); showSources(); } });

  // ------------------------------------------------------------------ time
  const FRAME_MS = 500;
  const SKY = [[0, [20, 25, 34]], [4.5, [20, 25, 34]], [5.5, [52, 48, 76]], [6.5, [196, 160, 150]], [7.5, [236, 222, 206]], [8.5, [243, 245, 241]],
               [17.5, [243, 245, 241]], [18.5, [236, 214, 192]], [19.5, [196, 150, 134]], [20.5, [58, 50, 78]], [21.5, [20, 25, 34]], [24, [20, 25, 34]]];
  function sky(h) {
    h = ((h % 24) + 24) % 24;
    let c = SKY[0][1];
    for (let i = 0; i < SKY.length - 1; i++) { const [h0, c0] = SKY[i], [h1, c1] = SKY[i + 1]; if (h >= h0 && h <= h1) { const g = h1 > h0 ? (h - h0) / (h1 - h0) : 0; c = c0.map((v, k) => Math.round(v + (c1[k] - v) * g)); break; } }
    const pane = $("mapPane"), lum = (0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]) / 255, day = lum > 0.55;
    pane.style.setProperty("--map-bg", `rgb(${c.join(",")})`); pane.classList.toggle("map-day", day); pane.classList.toggle("map-night", !day);
    const sun = $("skySun"), moon = $("skyMoon"), up = h >= 6 && h < 20;
    const P = (s) => { const u = 1 - s; return [u * u * 10 + 2 * u * s * 100 + s * s * 190, u * u * 58 + 2 * u * s * -26 + s * s * 58]; };
    const [x, y] = P(up ? (h - 6) / 14 : (((h - 20) + 24) % 24) / 10);
    (up ? sun : moon).setAttribute("transform", `translate(${x.toFixed(1)},${y.toFixed(1)})`);
    sun.style.display = up ? "" : "none"; moon.style.display = up ? "none" : ""; $("sky").classList.toggle("night", !up);
  }
  function timeText(T) {
    const f = frame(), c = clockOf(f.base + T, T >= f.hi - 1e-6);
    if (!isOutage()) return T >= f.hi - 1e-6 ? "Day 7, Sun 24:00" : c;
    if (T < 0) return `${c} · before the outage`;
    const hm = (x) => { const t = Math.round(x * 60); return `${Math.floor(t / 60)} h ${String(t % 60).padStart(2, "0")} min`; };
    if (T < f.dur) return `${c} · outage for ${hm(T)}`;
    if (T < f.dur + 0.5) return `${c} · end of the outage`;
    return `${c} · power back for ${hm(T - f.dur)}`;
  }
  function marker() {
    const m = $("paperMark"), f = frame();
    if (!isOutage()) { m.hidden = true; return; }
    const sc = $("scrub"), frac = (f.dur - f.lo) / (f.hi - f.lo);
    m.style.left = sc.offsetLeft + 8 + frac * (sc.offsetWidth - 16) + "px"; m.hidden = false;
  }
  async function setTime(T, animate) {
    if (S.loading) return;
    const f = frame();
    S.T = Math.round(Math.max(f.lo, Math.min(f.hi, T)) * 60) / 60;   // whole minutes (the time bar steps are 1/12 h)
    $("scrub").value = String(S.T);
    paintAreas(); legend();
    const txt = timeText(S.T);
    $("readout").textContent = txt; $("timeBanner").textContent = txt;
    sky(clockH(S.T)); redrawCharts();
  }
  const stepH = () => (Number($("speed").value) / 60) * (FRAME_MS / 1000);
  function setPlaying(on) {
    if (on && (S.full || S.T >= frame().hi - 1e-6)) { const f = frame(); S.T = f.lo; S.full = false; }   // Play from the first view starts at the beginning
    S.playing = on; $("btnPlay").textContent = on ? "Pause" : "Play"; $("btnPlay").classList.toggle("on", on);
    clearTimeout(S.timer);
    if (on) S.timer = setTimeout(tick, FRAME_MS);
    if (S.paper && S.view) { legend(); setTime(S.T, false); }   // the six district normal map switches between "now" and the weekday average
  }
  async function tick() {
    if (!S.playing) return;
    const f = frame(), T = S.T + stepH();
    if (T >= f.hi) { S.playing = false; await setTime(f.hi, false); setPlaying(false); return; }
    await setTime(T, true);
    if (S.playing) S.timer = setTimeout(tick, FRAME_MS);
  }

  // ------------------------------------------------------------------ view switching
  function select(id) {
    S.sel = S.sel === id ? 0 : id;
    paintAreas(true); renderPanel();
    $("map").dataset.selected = String(S.sel);
  }
  function segOn(segId, v) { for (const b of $(segId).querySelectorAll("button")) b.classList.toggle("on", b.dataset.v === v); }
  async function show(opts = {}) {
    const req = ++S.req;
    clearTimeout(S.timer); S.playing = false; $("btnPlay").textContent = "Play"; $("btnPlay").classList.remove("on");
    S.loading = true;
    const prevCase = S.view && S.view.caseId;
    S.sel = opts.sel || (opts.keepSel ? S.sel : 0);
    $("map").dataset.selected = String(S.sel);
    segOn("caseSeg", S.caseId); segOn("scSeg", S.sc);
    if (prevCase !== S.caseId || !map) { if (S.caseId === "six") await drawSix(); else await drawBerlin(); }
    { const sp = $("srcPanel"); if (sp && !sp.hidden && prevCase && prevCase !== S.caseId) showSources(); }   // the open panel follows the case study
    if (req !== S.req) return;
    S.view = { caseId: S.caseId, sc: S.sc };
    const f = frame();
    $("scrub").min = String(f.lo); $("scrub").max = String(f.hi);
    // opening time: normal operation at the end (complete curves, weekday-average map = the paper's map); outage views
    // at the end of the outage (the map of the paper)
    S.T = opts.T !== undefined ? Math.max(f.lo, Math.min(f.hi, opts.T)) : isOutage() ? f.dur : f.hi;
    // the first view shows the complete curves (all days) with the map at the end of the outage, the paper's map
    S.full = opts.full !== undefined ? opts.full : opts.T === undefined;
    S.mapKey = null; S.loading = false;
    paintAreas(true); legend();
    if (S.caseId === "six") { fitSix(); S.layoutGen = (S.layoutGen || 0) + 1; S.mapKey = null; paintAreas(true); }
    await renderPanel(); marker();
    await setTime(S.T, false);
    document.body.dataset.ready = "1";
  }

  async function init() {
    S.paper = await data("paper");
    const q = new URLSearchParams(location.search);
    S.caseId = q.get("case") === "berlin" ? "berlin" : "six";
    S.sc = ["normal", "none", "het", "uniform"].includes(q.get("sc")) ? q.get("sc") : "none";
    S.ind = ["uf", "rel", "wait"].includes(q.get("ind")) ? q.get("ind") : "uf";
    $("caseSeg").onclick = (e) => { const v = e.target.dataset.v; if (v && v !== S.caseId) { S.caseId = v; show(); } };
    $("scSeg").onclick = (e) => {
      const v = e.target.dataset.v; if (!v || v === S.sc) return;
      const was = isOutage(), clock = frame().base + S.T; S.sc = v;
      // between the three outage responses the time stays; a switch to or from normal operation opens the view at its
      // default time (outage: end of the outage; normal operation: end of the 12 days)
      let T; if (was && isOutage()) T = clock - frame().base;
      show({ keepSel: true, T, full: T !== undefined ? S.full : undefined });
    };
    $("btnPlay").onclick = () => setPlaying(!S.playing);
    $("scrub").oninput = (e) => { S.full = false;  if (S.playing) { S.playing = false; clearTimeout(S.timer); $("btnPlay").textContent = "Play"; $("btnPlay").classList.remove("on"); legend(); } setTime(parseFloat(e.target.value), false); };
    $("paperMark").onclick = () => { if (isOutage()) setTime(frame().dur, false); };
    $("more").addEventListener("toggle", () => { const run = () => renderMore().then(() => Promise.all(S.morePlots.map((p) => p.ready).filter(Boolean))).then(() => redrawCharts()).catch(() => {}); S.panelQ = (S.panelQ || Promise.resolve()).then(run, run); });
    window.addEventListener("resize", marker);
    document.addEventListener("keydown", (e) => { if (e.code === "Space" && e.target.tagName !== "SELECT") { e.preventDefault(); setPlaying(!S.playing); } });
    const t = q.get("t"), sel = parseInt(q.get("sel") || "0", 10) || 0;
    if (q.get("more") === "1") $("more").open = true;
    S.forceNow = q.get("now") === "1";   // now=1: show the six district map of the current 30 minutes without playing
    await show({ T: t !== null ? parseFloat(t) : undefined, sel });
    if (q.get("zoom")) { map.setZoom(S.initZoom + parseFloat(q.get("zoom"))); berlinLabels(); }
    if (q.get("play") === "1") setPlaying(true);
  }
  init().catch((e) => { console.error(e); $("viewTitle").textContent = "The page could not load its data. Please reload the page."; });
})();
