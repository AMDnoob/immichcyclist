"use strict";
const $ = s => document.querySelector(s);
const NS = "http://www.w3.org/2000/svg";
let rides = [], ride = null, at = -1, show = "photos", playing = null, plot = null;
let metric = false, byCountry = false, where = "", mate = "", immich = "";
try { metric = localStorage.getItem("units") === "km"; byCountry = localStorage.getItem("group") === "country"; } catch {}

const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
const svg = (tag, attrs) => { const e = document.createElementNS(NS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); return e; };
const num = (n, d = 0) => n.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
const far = m => metric ? num(m / 1000, 1) + " km" : num(m / 1609.344, 1) + " mi";
const high = m => metric ? num(m) + " m" : num(m * 3.28084) + " ft";
const span = s => { const h = Math.floor(s / 3600), m = Math.round(s % 3600 / 60); return h ? h + " h " + m + " min" : m + " min"; };
const day = (iso, o) => iso ? new Date(iso.slice(0, 10) + "T12:00:00Z").toLocaleDateString("en-US", { timeZone: "UTC", ...o }) : "";
const clock = s => { const t = ((ride.clock + s) % 86400 + 86400) % 86400, h = Math.floor(t / 3600); return (h % 12 || 12) + ":" + String(Math.floor(t % 3600 / 60)).padStart(2, "0") + (h < 12 ? " am" : " pm"); };
const count = n => num(n) + (n === 1 ? " photo" : " photos");

async function api(path, options) {
  const r = await fetch(path, options);
  const body = await r.json().catch(() => ({}));
  if (r.status === 401 && path !== "/api/login") { signIn(); throw new Error("signed out"); }
  if (!r.ok) throw new Error(body.error || "Something went wrong. Reload the page to try again.");
  return body;
}

function line(s) {                         // Google's encoded polyline format, as Strava sends it
  const out = []; let i = 0, a = 0, b = 0;
  while (i < s.length) for (const k of [0, 1]) {
    let c, shift = 0, v = 0;
    do { c = s.charCodeAt(i++) - 63; v |= (c & 31) << shift; shift += 5; } while (c >= 32);
    v = v & 1 ? ~(v >> 1) : v >> 1;
    if (k) { b += v; out.push([a / 1e5, b / 1e5]); } else a += v;
  }
  return out;
}

/* ---------- map ---------- */
const map = L.map("map", { preferCanvas: true, zoomSnap: .5 }).setView([30, 0], 2);
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors' }).addTo(map);
const everyRide = L.featureGroup(), oneRide = L.featureGroup();
const here = L.marker([0, 0], { icon: L.divIcon({ className: "", html: '<div class="here"></div>', iconSize: [20, 20] }), interactive: false, keyboard: false, zIndexOffset: 1000 });

function drawAll() {
  everyRide.clearLayers();
  for (const r of visible()) {
    if (!r.line) continue;
    const pts = line(r.line);
    if (pts.length < 2) continue;
    const open = () => { location.hash = "ride/" + r.id; };
    L.polyline(pts, { color: "#d6006c", weight: r.photos ? 3 : 2, opacity: r.photos ? .8 : .45 }).bindTooltip(r.name, { sticky: true }).on("click", open).addTo(everyRide);
    if (r.photos) L.circleMarker(pts[0], { radius: 6, weight: 2.5, color: "#fff", fillColor: "#d6006c", fillOpacity: 1 }).bindTooltip(r.name + ", " + count(r.photos)).on("click", open).addTo(everyRide);
  }
}

function fit(layer) { const b = layer.getBounds(); if (b.isValid()) map.fitBounds(b, { padding: [36, 36], animate: false }); }

/* ---------- ride list ---------- */
function visible() {
  const q = $("#search").value.trim().toLowerCase();
  return rides.filter(r => (show === "all" || r.photos) && (!where || r.country === where) && (!mate || r.with.some(f => f.name === mate)) && (!q || r.name.toLowerCase().includes(q) || r.country.toLowerCase().includes(q) || r.with.some(f => f.name.toLowerCase().includes(q)) || day(r.local, { month: "long", day: "numeric", year: "numeric" }).toLowerCase().includes(q)));
}

function sketch(s) {
  const g = svg("svg", { viewBox: "-2 -2 48 48", "aria-hidden": "true" }), p = s ? line(s) : [];
  if (p.length > 1) {
    const k = Math.cos(p[0][0] * Math.PI / 180), xs = p.map(a => a[1] * k), ys = p.map(a => -a[0]);
    const x0 = Math.min(...xs), y0 = Math.min(...ys), w = Math.max(...xs) - x0, h = Math.max(...ys) - y0, z = 44 / (Math.max(w, h) || 1);
    g.append(svg("path", { d: "M" + p.map((_, i) => ((xs[i] - x0) * z + (44 - w * z) / 2).toFixed(1) + " " + ((ys[i] - y0) * z + (44 - h * z) / 2).toFixed(1)).join("L") }));
  }
  return g;
}

function tallies() {                       // countries with rides in the current view, most rides first
  const n = new Map();
  for (const r of rides) if (r.country && (show === "all" || r.photos)) n.set(r.country, (n.get(r.country) || 0) + 1);
  return [...n].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
}

function drawMates() {                     // friends on the rides in this view, most rides first
  const n = new Map(), s = $("#mate");
  for (const r of rides) if ((show === "all" || r.photos) && (!where || r.country === where)) for (const f of r.with) n.set(f.name, (n.get(f.name) || 0) + 1);
  if (mate && !n.has(mate)) mate = "";
  s.replaceChildren(el("option", { value: "", textContent: "With anyone" }), ...[...n].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([f, c]) => el("option", { value: f, textContent: "With " + f + " (" + num(c) + ")" })));
  s.value = mate; s.hidden = !n.size;
}

function drawWhere() {
  drawMates();
  const s = $("#where"), all = tallies();
  if (where && !all.some(c => c[0] === where)) where = "";
  s.replaceChildren(el("option", { value: "", textContent: "All countries" }), ...all.map(([c, n]) => el("option", { value: c, textContent: c + " (" + num(n) + ")" })));
  s.value = where;
  $("#group").textContent = byCountry ? "Group by year" : "Group by country";
}

function refresh() { limit = 150; drawWhere(); drawList(); if (!ride) { heading(); drawAll(); fit(everyRide); } }

let limit = 150;
function drawList() {
  const box = $("#rides"), order = new Map(tallies().map((c, i) => [c[0], i])); let list = visible(), year = null;
  if (byCountry) list = [...list].sort((a, b) => (order.get(a.country) ?? 999) - (order.get(b.country) ?? 999));
  box.replaceChildren();
  for (const r of list.slice(0, limit)) {
    const y = byCountry ? r.country || "Country not known yet" : (r.local || "").slice(0, 4);
    if (y !== year) {
      year = y;
      const li = el("li", { className: "year" });
      if (byCountry && r.country && !where) li.append(el("button", { title: "Show only " + y, onclick: () => { where = y; if (ride) location.hash = ""; else refresh(); drawWhere(); } }, y, el("small", { textContent: num(list.filter(x => x.country === y).length) + (list.filter(x => x.country === y).length === 1 ? " ride" : " rides") })));
      else li.textContent = y;
      box.append(li);
    }
    const b = el("button", {}, sketch(r.line), el("span", {}, el("strong", { textContent: r.name }),
      el("span", { className: "sub" }, el("span", { textContent: day(r.local, byCountry ? { month: "short", day: "numeric", year: "numeric" } : { month: "short", day: "numeric" }) + ", " + far(r.dist) }), r.photos ? el("span", { textContent: count(r.photos) }) : ""), r.with.length ? el("span", { className: "sub", textContent: "With " + several(r.with.map(f => f.name)) }) : ""));
    if (ride && ride.id === r.id) b.setAttribute("aria-current", "true");
    b.onclick = () => { location.hash = "ride/" + r.id; };
    box.append(el("li", {}, b));
  }
  if (list.length > limit) box.append(el("li", { className: "empty" }, el("button", { className: "link", textContent: "Show more rides", onclick: () => { limit += 300; drawList(); } })));
  if (!list.length) box.append(el("li", { className: "empty", textContent: $("#search").value ? "No rides match that search." : "No rides with photos yet. Choose All rides to see the rest." }));
}

const several = n => n.length < 3 ? n.join(" and ") : n.length < 5 ? n.slice(0, -1).join(", ") + " and " + n[n.length - 1] : n.slice(0, 3).join(", ") + " and " + (n.length - 3) + " more";
const the = c => /^(United|Netherlands|Philippines|Czech|Dominican|Bahamas)/.test(c) ? "the " + c : c;

function heading() {
  const h = $("#title h2"), p = $("#title p"), f = $("#facts");
  f.replaceChildren();
  $("#make").hidden = !(ride ? ride.points.length > 1 || ride.line : where && where !== "Virtual rides" && visible().some(r => r.line) && !mate);
  $("#share").hidden = !!ride || !!mate || !where || where === "Virtual rides" || !me.owner;
  drawStory();
  if (!ride) {
    const v = visible();
    const kind = show === "all" ? "Every ride" : "Rides with photos";
    h.textContent = !where ? kind : where === "Virtual rides" ? where : kind + " in " + the(where);
    if (mate) h.textContent += " with " + mate;
    $("#with").hidden = true;
    p.textContent = "Pick a ride from the list or the map.";
    fact("Rides", num(v.length)); fact("Distance", metric ? num(v.reduce((a, r) => a + r.dist, 0) / 1000) + " km" : num(v.reduce((a, r) => a + r.dist, 0) / 1609.344) + " mi"); fact("Climbed", high(v.reduce((a, r) => a + r.climb, 0))); fact("Moving", num(v.reduce((a, r) => a + r.moving, 0) / 3600) + " h"); fact("Photos", num(v.reduce((a, r) => a + r.photos, 0)));
    return;
  }
  h.textContent = ride.name; drawWith();
  p.textContent = day(ride.local, { weekday: "long", month: "long", day: "numeric", year: "numeric" });
  const c = (rides.find(r => r.id === ride.id) || {}).country; if (c && c !== "Virtual rides") p.textContent += " in " + the(c);
  fact("Distance", far(ride.dist)); fact("Climbed", high(ride.climb)); fact("Moving", span(ride.moving)); fact("Photos", num(ride.photos.length));
  function fact(k, v) { f.append(el("div", {}, el("dt", { textContent: k }), el("dd", { textContent: v }))); }
}
function fact(k, v) { $("#facts").append(el("div", {}, el("dt", { textContent: k }), el("dd", { textContent: v }))); }

/* ---------- friends on a ride ---------- */
let known = null, tagging = false;
function drawWith(message = "") {
  const box = $("#with"), r = rides.find(x => x.id === ride.id); if (!r) return;
  box.hidden = false; box.replaceChildren();
  if (!tagging) {
    if (r.with.length) box.append(el("span", { textContent: "With " + several(r.with.map(f => f.name)) }));
    return box.append(el("button", { className: "link", type: "button", textContent: r.with.length ? "Edit friends" : "Tag friends", onclick: startTagging }));
  }
  for (const f of r.with) box.append(el("span", { className: "mate" }, f.name, f.photos ? el("small", { textContent: f.photos === 1 ? "in 1 photo" : "in " + num(f.photos) + " photos" }) : "",
    f.photos ? el("button", { type: "button", className: "link", textContent: "This is me", onclick: () => tag("me", f.name) }) : "",
    el("button", { type: "button", title: "Remove " + f.name, textContent: "\u00d7", onclick: () => tag("remove", f.name) })));
  const input = el("input", { type: "text", maxLength: 60, placeholder: "Friend's name", autocomplete: "off" }), names = el("datalist", { id: "names" });
  input.setAttribute("list", "names"); input.setAttribute("aria-label", "Friend's name");
  names.append(...(known ? known.names : []).filter(n => !r.with.some(f => f.name === n)).map(n => el("option", { value: n })));
  const add = el("form", {}, input, names, el("button", { type: "submit", className: "add", textContent: "Add" }), el("button", { type: "button", className: "link", textContent: "Done", onclick: () => { tagging = false; drawWith(); resize(); } }));
  add.onsubmit = e => { e.preventDefault(); if (input.value.trim()) tag("add", input.value); };
  box.append(add, el("span", { id: "tagged", role: "status", textContent: message }));
  if (known) for (const n of known.me) box.append(el("button", { type: "button", className: "link", textContent: n + " isn't me", onclick: () => tag("notme", n) }));
  if (matchMedia("(hover: hover)").matches) input.focus();
}
const resize = () => { map.invalidateSize({ animate: false }); if (ride) drawProfile(); };
async function startTagging() {
  tagging = true; drawWith(); resize();
  try { known = await api("/api/friends"); if (ride && tagging) drawWith(); } catch {}
}
async function tag(what, name) {
  const id = ride.id;
  try {
    const now = await api("/api/friends", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ride: id, do: what, name }) });
    if (Array.isArray(now)) rides.find(r => r.id === id).with = now; else for (const r of rides) r.with = now[r.id] || [];
    known = await api("/api/friends").catch(() => known);
    drawWhere(); drawList(); if (ride && ride.id === id) { drawWith(); resize(); }
  } catch (e) { if (ride) drawWith(e.message); }
}

/* ---------- one ride ---------- */
function whereIs(p) { return p.lat != null ? [p.lat, p.lon] : p.d != null && ride.points.length ? pointAt(p.d).slice(2, 4) : null; }

function pointAt(d) {
  const P = ride.points; let a = 0, b = P.length - 1;
  while (b - a > 1) { const m = (a + b) >> 1; if (P[m][0] <= d) a = m; else b = m; }
  const f = Math.min(1, Math.max(0, (d - P[a][0]) / ((P[b][0] - P[a][0]) || 1)));
  return P[a].map((v, i) => v == null ? null : v + f * (P[b][i] - v));
}

async function openRide(id, photo) {
  if (!ride || ride.id !== id) {
    stop(); closePhoto(false);
    busy("Loading the ride");
    let d;
    try { d = await api("/api/rides/" + id); } catch (e) { return busy(e.message); }
    ride = d; at = -1; tagging = false;
    $("#app").classList.add("open");
    heading(); drawList(); busy();
    $("#profile").hidden = false;
    everyRide.remove(); oneRide.clearLayers(); tinted.clearLayers(); dots.clearLayers(); casing = plain = null; here.remove(); oneRide.addTo(map);
    map.invalidateSize({ animate: false });
    const pts = ride.points.length ? ride.points.map(p => [p[2], p[3]]) : line(ride.line);
    if (pts.length > 1) { casing = L.polyline(pts, { color: "#fff", weight: 8, interactive: false }).addTo(oneRide); plain = L.polyline(pts, { color: "#d6006c", weight: 4, interactive: false }).addTo(oneRide); }
    ride.photos.forEach((p, i) => {
      const w = whereIs(p); if (!w) return;
      L.circleMarker(w, { radius: 5, weight: 2, color: "#14304a", fillColor: "#fff", fillOpacity: 1 }).on("click", () => go(i))
        .bindTooltip(() => el("img", { src: thumb(p), alt: "", width: 150, height: 112 }), { className: "shot", direction: "top", offset: [0, -6] }).addTo(dots);
    });
    drawProfile();
    map.invalidateSize({ animate: false });
    fit(oneRide);
  }
  if (photo != null) { const i = ride.photos.findIndex(p => p.id === photo); if (i >= 0) return view(i); }
  closePhoto();
}

const thumb = p => "/api/photo/" + p.id + "/thumbnail";
const go = i => { location.replace("#ride/" + ride.id + "/" + ride.photos[i].id); };

/* ---------- stage profile ---------- */
function drawProfile() {
  const box = $("#plot"), s = $("#plot svg"), pins = $("#pins");
  s.replaceChildren(); pins.replaceChildren(); plot = null;
  const has = ride.photos.length > 0, P = ride.points;
  drawStats();
  const tight = innerWidth <= 800 && !$("#trace").hidden;                        // no room for the photos too on a phone
  $("#profile").classList.toggle("stat", !$("#trace").hidden);
  $("#play").hidden = !has; $("#fly").hidden = P.length < 2; $("#steep").hidden = P.length < 2 || P[0][1] == null;
  const small = box.clientHeight < 200, W = box.clientWidth, H = box.clientHeight, size = has && !tight ? (small ? 46 : 58) : 0, foot = 20;
  if (P.length < 2) {
    readout("The full route is still on its way from Strava. It'll be here in a day or two.");
    if (has) { const n = Math.max(1, Math.floor(W / (size + 8))), step = Math.max(1, Math.ceil(ride.photos.length / n)); for (let i = 0, k = 0; i < ride.photos.length; i += step, k++) pin(i, k * (size + 8), size, Math.min(step, ride.photos.length - i)); }
    return;
  }
  const flat = P[0][1] == null, top = size + (size ? 26 : 12), end = P[P.length - 1][0] || 1;
  let lo = Infinity, hi = -Infinity;
  for (const p of P) { if (p[1] < lo) lo = p[1]; if (p[1] > hi) hi = p[1]; }
  if (flat) { lo = 0; hi = 1; }
  const room = Math.max(hi - lo, flat ? 1 : 80), base = H - foot;
  const X = d => d / end * W, Y = a => flat ? base - 14 : base - 6 - (a - lo) / room * (base - 6 - top);
  plot = { X, Y, W, end, base, flat };
  const n = Math.min(260, Math.floor(W / 4)), colors = ["var(--g0)", "var(--g1)", "var(--g2)", "var(--g3)"];
  let prev = pointAt(0), run = "", tone = -1, x0 = 0;
  const flush = x => { if (run) s.append(svg("path", { d: `M${x0} ${base}L${run}${x} ${base}Z`, fill: colors[tone], stroke: colors[tone], "stroke-width": .6 })); };
  for (let i = 1; i <= n; i++) {
    const p = pointAt(end * i / n), g = flat ? 0 : (p[1] - prev[1]) / ((p[0] - prev[0]) || 1) * 100, c = g >= 9 ? 3 : g >= 6 ? 2 : g >= 3 ? 1 : 0;
    const a = X(prev[0]).toFixed(1), b = X(p[0]).toFixed(1);
    if (c !== tone) { flush(a); tone = c; x0 = a; run = `${a} ${Y(prev[1]).toFixed(1)}L`; }
    run += `${b} ${Y(p[1]).toFixed(1)}L`;
    prev = p;
  }
  flush(W);
  const unit = metric ? 1000 : 1609.344, total = end / unit, every = [1, 2, 5, 10, 20, 25, 50, 100].find(k => total / k <= W / 90) || 200;
  for (let k = 0; k <= total; k += every) {
    const x = X(k * unit); if (x > W - 14 && k) break;
    const t = svg("text", { x, y: H - 4, class: "axis", "text-anchor": k ? "middle" : "start" }); t.textContent = k ? num(k) : (metric ? "0 km" : "0 mi"); s.append(t);
  }
  const placed = ride.photos.map((p, i) => ({ i, d: p.d == null ? 0 : p.d }));
  if (size) {
    const cells = Math.max(1, Math.floor(W / (size + 8))), wide = W / cells, group = {};
    for (const p of placed) (group[Math.min(cells - 1, Math.floor(X(p.d) / wide))] ||= []).push(p);
    for (const c in group) {
      const g = group[c], mid = g[g.length >> 1], x = c * wide + wide / 2, px = X(mid.d), py = Y(pointAt(mid.d)[1]);
      s.append(svg("path", { d: `M${x} ${size}V${size + 8}L${px} ${Math.min(py, size + 20)}V${py}`, fill: "none", stroke: "var(--ink)", "stroke-width": 1.2 }), svg("circle", { cx: px, cy: py, r: 2.6, fill: "var(--ink)" }));
      pin(g[0].i, x - size / 2, size, g.length);
    }
  }
  plot.cursor = svg("g", { visibility: "hidden" });
  plot.cursor.append(svg("line", { y1: size + 4, y2: base, stroke: "var(--ink)", "stroke-width": 1.5 }), svg("circle", { r: 6, fill: "var(--route)", stroke: "#fff", "stroke-width": 2.5 }));
  s.append(plot.cursor);
  drawTrace();
  readout();
  if (at >= 0) mark(at);
}

/* ---------- speed, power, heart rate and the rest ---------- */
const kinds = {
  speed: { name: "Speed", say: v => num(v * (metric ? 3.6 : 2.23694), 1) + (metric ? " km/h" : " mph"), scale: () => metric ? 3.6 : 2.23694 },
  power: { name: "Power", say: v => num(Math.round(v)) + " W" },
  heart: { name: "Heart rate", say: v => num(Math.round(v)) + " bpm", loose: true },
  cadence: { name: "Cadence", say: v => num(Math.round(v)) + " rpm" },
  temp: { name: "Temperature", say: v => num(Math.round(metric ? v : v * 1.8 + 32)) + (metric ? " °C" : " °F"), loose: true, from: v => metric ? v : v * 1.8 + 32 } };
const tinted = L.featureGroup();           // the route in the colors of the chosen stat
const dots = L.featureGroup();             // where photos were taken
function showDots() { if (!ride) return; !trace || map.getZoom() >= 13 ? dots.addTo(oneRide) : dots.remove(); }
map.on("zoomend", showDots);
let stat = null, casing = null, plain = null, trace = null;
try { stat = localStorage.getItem("stat"); } catch {}

function drawStats() {
  const box = $("#stats"), S = ride.stats || { sums: {}, series: {} }, some = Object.keys(kinds).filter(k => S.sums[k]);
  box.hidden = !some.length;
  if (stat == null) stat = innerWidth > 800 && innerHeight > 860 ? "power" : "";      // small screens start with it closed
  const now = !stat || S.sums[stat] ? stat : some.find(k => k === "heart") || some[0];
  box.dataset.now = now || "";
  $("#stats .tabs").replaceChildren(...some.map(k => {
    const b = el("button", { type: "button", textContent: kinds[k].name, onclick: () => { stat = now === k ? "" : k; try { localStorage.setItem("stat", stat); } catch {} drawProfile(); map.invalidateSize({ animate: false }); } });
    b.setAttribute("aria-pressed", String(k === now)); return b;
  }));
  const sums = $("#sums"), s = now && S.sums[now], add = (k, v, title) => { const d = el("div", {}, el("dt", { textContent: k }), el("dd", { textContent: v })); if (title) d.title = title; sums.append(d); };
  sums.replaceChildren(); sums.hidden = !s; $("#trace").hidden = !s || !(S.series[now] || []).length || ride.points.length < 2;
  if (!s) return;
  const say = kinds[now].say;
  add(now === "power" && !s.meter ? "Average, estimated by Strava" : "Average", say(s.avg));
  if (s.np && s.meter) add("Weighted average", say(s.np), "Counts hard efforts more, so it shows how tough an uneven ride was");
  if (s.min != null) add("Lowest", say(s.min));
  if (s.max != null) add("Highest", say(s.max));
  if (s.kj) add("Work", num(s.kj) + " kJ");
  if ((s.best || []).length) add("Best", s.best.map(([t, w]) => ({ 5: "5 sec ", 60: "1 min ", 300: "5 min ", 1200: "20 min ", 3600: "1 hour " })[t] + num(w)).join(", ") + " W", "The highest average power you held for that long");
  if (S.waiting && now !== "speed" || S.waiting && !some.some(k => k !== "speed")) sums.append(el("div", { className: "quiet", textContent: "The chart is still on its way from Strava." }));
}

function drawTrace() {
  const now = $("#stats").dataset.now, box = $("#trace"), g = $("#trace svg"), V = now && ride.stats && ride.stats.series[now], P = ride.points;
  g.replaceChildren(); trace = null; tinted.clearLayers();
  if (plain) V && V.length ? plain.remove() : plain.addTo(oneRide);
  if (!V || !V.length || !plot) { if (casing) { plain.bringToBack(); casing.bringToBack(); } return showDots(); }
  const k = kinds[now], from = k.from || (v => v * (k.scale ? k.scale() : 1)), W = box.clientWidth, H = box.clientHeight, n = Math.min(260, Math.floor(W / 4)), end = plot.end;
  const sum = new Array(n).fill(0), of = new Array(n).fill(0), bin = d => Math.min(n - 1, Math.floor(d / end * n));
  P.forEach((p, i) => { sum[bin(p[0])] += from(V[i]); of[bin(p[0])]++; });
  const v = sum.map((x, i) => of[i] ? x / of[i] : null);
  for (let i = 0; i < n; i++) if (v[i] == null) v[i] = i ? v[i - 1] : v.find(x => x != null);
  const order = [...v].sort((a, b) => a - b), top = order[n - 1], busy_ = order.filter(x => x > order[0] || k.loose), q = f => busy_[Math.floor(f * (busy_.length - 1))] ?? top, cuts = [q(.25), q(.5), q(.75)];
  const zero = k.loose ? Math.floor(order[0] / 10) * 10 : 0, step = [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000].find(s => (top - zero) / s <= 3) || 2000, roof = Math.max(top, zero + step);
  const Y = x => H - 4 - (x - zero) / (roof - zero || 1) * (H - 14), tone = x => cuts.filter(c => x > c).length;
  // The four colors are the easiest to the hardest quarter of the ride
  for (let i = 0; i < n;) {                // one shape for each stretch in the same color
    let j = i; const c = tone(v[i]);
    while (j + 1 < n && tone(v[j + 1]) === c) j++;
    let d = `M${(i / n * W).toFixed(1)} ${H - 4}`;
    for (let b = i; b <= j; b++) d += `V${Y(v[b]).toFixed(1)}H${((b + 1) / n * W).toFixed(1)}`;
    g.append(svg("path", { d: d + `V${H - 4}Z`, fill: `var(--s${c})` }));
    i = j + 1;
  }
  for (let t = zero + (k.loose ? 0 : step); t <= roof; t += step) {
    g.append(svg("line", { x1: 0, x2: W, y1: Y(t), y2: Y(t), stroke: "var(--line)", "stroke-width": 1 }));
    const l = svg("text", { x: 2, y: Math.max(11, Y(t) - 3), class: "axis" }); l.textContent = num(t) + (t + step > roof ? k.say(0).replace(/^[-\d.,]+/, "") : ""); g.append(l);
  }
  trace = { V, line: svg("line", { y1: 0, y2: H - 4, stroke: "var(--ink)", "stroke-width": 1.5, visibility: "hidden" }) };
  g.append(trace.line);
  const runs = [[], [], [], []], ink = getComputedStyle(document.documentElement);
  for (let i = 0; i < P.length - 1;) {
    let j = i; const c = tone(v[bin(P[i][0])]);
    while (j + 1 < P.length - 1 && tone(v[bin(P[j + 1][0])]) === c) j++;
    runs[c].push(P.slice(i, j + 2).map(p => [p[2], p[3]]));
    i = j + 1;
  }
  runs.forEach((r, c) => { if (r.length) L.polyline(r, { color: ink.getPropertyValue("--s" + c).trim(), weight: 4.5, interactive: false }).addTo(tinted); });
  dots.remove(); tinted.addTo(oneRide).bringToBack(); if (casing) casing.bringToBack(); showDots();
}

// What each stat was at a point of the ride
function valuesAt(d, only) {
  const P = ride.points, S = ride.stats ? ride.stats.series : {}; let a = 0, b = P.length - 1;
  while (b - a > 1) { const m = (a + b) >> 1; if (P[m][0] <= d) a = m; else b = m; }
  const near = d - P[a][0] < P[b][0] - d ? a : b;
  return Object.keys(kinds).filter(k => (S[k] || []).length && (!only || only.includes(k))).map(k => kinds[k].say(S[k][near]));
}

function pin(i, x, size, n) {
  const p = ride.photos[i], b = el("button", { title: clock(p.s), onclick: e => { e.stopPropagation(); go(i); } });
  b.dataset.first = i; b.dataset.last = i + n - 1;
  Object.assign(b.style, { left: x + "px", width: size + "px", height: size + "px" });
  b.setAttribute("aria-label", (n > 1 ? n + " photos from " : "Photo at ") + clock(p.s));
  const im = el("img", { src: thumb(p), alt: "", loading: "lazy" }); let k = i; im.onerror = () => { if (++k < i + Math.min(n, 12)) im.src = thumb(ride.photos[k]); else im.remove(); };
  b.append(im); if (n > 1) b.append(el("span", { textContent: n }));
  $("#pins").append(b);
}

function readout(text) {
  $("#read").textContent = text || (ride.photos.length ? "Move along the profile to follow the ride. Click to see the nearest photo." : "Move along the profile to follow the ride.");
}

function cursor(d) {
  if (!plot) return;
  const p = pointAt(d), x = plot.X(d), y = plot.Y(p[1]);
  plot.cursor.setAttribute("visibility", "visible");
  const [l, c] = plot.cursor.children; l.setAttribute("x1", x); l.setAttribute("x2", x); c.setAttribute("cx", x); c.setAttribute("cy", y);
  here.setLatLng([p[2], p[3]]).addTo(map);
  let text = far(d) + " in, at " + clock(p[4]);
  if (!plot.flat) {
    const w = Math.min(150, plot.end / 4), a = pointAt(Math.max(0, d - w)), b = pointAt(Math.min(plot.end, d + w)), g = Math.round((b[1] - a[1]) / ((b[0] - a[0]) || 1) * 100);
    text += ", " + high(p[1]) + " up" + (g > 0 ? ", climbing " + g + "%" : g < 0 ? ", descending " + -g + "%" : ", flat");
  }
  if (trace) { trace.line.setAttribute("visibility", "visible"); trace.line.setAttribute("x1", x); trace.line.setAttribute("x2", x); }
  const v = valuesAt(d, ["speed", "power", "heart", $("#stats").dataset.now]);
  readout(text + (v.length ? ". " + v.join(", ") : ""));
}

function under(e) { const r = $("#plot").getBoundingClientRect(); return Math.min(plot.end, Math.max(0, (e.clientX - r.left) / plot.W * plot.end)); }
const unmark = () => { if (plot) plot.cursor.setAttribute("visibility", "hidden"); if (trace) trace.line.setAttribute("visibility", "hidden"); here.remove(); };
for (const chart of [$("#plot"), $("#trace")]) {
chart.addEventListener("pointermove", e => { if (plot && !playing) cursor(under(e)); });
chart.addEventListener("pointerleave", () => { if (!plot || playing) return; if (at >= 0) mark(at); else { unmark(); readout(); } });
chart.addEventListener("click", e => {
  if (!plot || !ride.photos.length) return;
  const d = under(e); let best = 0;
  ride.photos.forEach((p, i) => { if (p.d != null && Math.abs(p.d - d) < Math.abs((ride.photos[best].d ?? 1e12) - d)) best = i; });
  stop(); go(best);
});
}

/* ---------- photo ---------- */
const icon = d => { const s = svg("svg", { width: 34, height: 34, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": 2.5, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" }); s.append(svg("path", { d })); return s; };

function mark(i) {
  const p = ride.photos[i];
  for (const b of $("#pins").children) b.setAttribute("aria-current", String(i >= +b.dataset.first && i <= +b.dataset.last));
  if (p.d != null) cursor(p.d);
  const w = whereIs(p); if (w) { here.setLatLng(w).addTo(map); map.setView(w, Math.max(map.getZoom(), 12), { animate: false }); }
}

function view(i) {
  const p = ride.photos[i], box = $("#photo"), first = at < 0;
  at = i; box.hidden = false; $("#stage").classList.add("viewing");
  if (first) map.invalidateSize({ animate: false });
  const own = p.from === "apple", missing = () => pic.replaceWith(el("p", { className: "note", textContent: own ? "This one can't be opened. It may only be in iCloud, or the drive with your Apple Photos library may not be connected." : "Immich hasn't made a preview of this one yet. You can still open it in Immich." }));
  const pic = p.video ? el("video", { controls: true, playsInline: true, poster: "/api/photo/" + p.id + "/preview", src: "/api/photo/" + p.id + "/video" }) : el("img", { src: "/api/photo/" + p.id + "/preview", alt: "Photo taken at " + clock(p.s) });
  pic.onerror = !own || !p.video ? missing : () => {      // iPhone videos don't play everywhere, so ask for one that does
    const wait = el("p", { className: "note", textContent: "Converting this clip so your browser can play it. This can take a minute or two." });
    pic.after(wait); pic.onloadeddata = () => wait.remove(); pic.src += "?plain";
    pic.onloadedmetadata = null; pic.onerror = () => { wait.remove(); missing(); };
  };
  if (own && p.video) pic.onloadedmetadata = () => { if (!pic.videoWidth) pic.onerror(); };      // sound, but no picture
  const prev = el("button", { id: "prev", className: "step", onclick: () => { stop(); move(-1); } }, icon("M15 5l-7 7 7 7")), next = el("button", { id: "next", className: "step", onclick: () => { stop(); move(1); } }, icon("M9 5l7 7-7 7"));
  prev.setAttribute("aria-label", "Previous photo"); next.setAttribute("aria-label", "Next photo"); prev.hidden = i === 0; next.hidden = i === ride.photos.length - 1;
  const shut = el("button", { id: "close", onclick: () => { stop(); location.replace("#ride/" + ride.id); } }, icon("M15 5l-7 7 7 7"), "Map"); shut.firstChild.setAttribute("width", 18); shut.firstChild.setAttribute("height", 18);
  const cap = el("div", { id: "caption" }, el("strong", { textContent: clock(p.s) }));
  if (p.d != null) cap.append(el("span", { textContent: [far(p.d) + " in", ...ride.points.length > 1 ? valuesAt(p.d, ["power", "heart"]) : []].join(", ") }));
  cap.append(el("span", { textContent: num(i + 1) + " of " + num(ride.photos.length) }), own ? el("span", { textContent: "From Apple Photos" }) : el("a", { href: (location.protocol === "https:" && immich ? immich : "http://" + location.hostname + ":2283") + "/photos/" + p.id, target: "_blank", rel: "noopener", textContent: "Open in Immich" }));
  if (p.caption) cap.prepend(el("strong", { className: "own", textContent: p.caption }));
  cap.append(el("button", { type: "button", className: "link", textContent: p.caption ? "Change the caption" : "Add a caption", onclick: () => { stop(); captioning(cap, p, i); } }));
  box.replaceChildren(pic, prev, next, shut, cap);
  mark(i);
  for (const k of [1, 2]) { const q = ride.photos[i + k]; if (q && !q.video) new Image().src = "/api/photo/" + q.id + "/preview"; }
}

/* ---------- your own words ---------- */
const saveWords = body => api("/api/words", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
function captioning(cap, p, i) {
  const field = el("input", { type: "text", maxLength: 300, value: p.caption || "" }), wrong = el("span"), form = el("form", {}, field, el("button", { textContent: "Save" }), el("button", { type: "button", className: "link", textContent: "Cancel", onclick: () => view(i) }), wrong);
  field.setAttribute("aria-label", "Caption"); wrong.setAttribute("role", "alert");
  form.onsubmit = async e => { e.preventDefault(); try { p.caption = (await saveWords({ photo: p.id, text: field.value })).text; if (ride && ride.photos[at] === p) view(at); } catch (x) { wrong.textContent = x.message; } };
  cap.replaceChildren(form); field.focus();
}
function drawStory(writing) {
  const box = $("#story"), mine = ride; box.hidden = !ride; if (!ride) return box.replaceChildren();
  if (!writing) return box.replaceChildren(ride.story ? el("p", { textContent: ride.story }) : "", el("button", { type: "button", className: "link", textContent: ride.story ? "Change the story" : "Write about this day", onclick: () => drawStory(true) }));
  const field = el("textarea", { rows: 5, maxLength: 4000, value: ride.story || "", placeholder: "What do you want people to know about this day?" }), wrong = el("span"), form = el("form", {}, field, el("div", {}, el("button", { className: "add", textContent: "Save" }), el("button", { type: "button", className: "link", textContent: "Cancel", onclick: () => drawStory() }), el("span", { className: "quiet", textContent: "Only you see this, unless you share this ride on a public page." }), wrong));
  field.setAttribute("aria-label", "Story"); wrong.setAttribute("role", "alert");
  form.onsubmit = async e => { e.preventDefault(); try { mine.story = (await saveWords({ ride: mine.id, text: field.value })).text; if (ride === mine) { drawStory(); map.invalidateSize({ animate: false }); } } catch (x) { wrong.textContent = x.message; } };
  box.replaceChildren(form); field.focus(); map.invalidateSize({ animate: false });
}

/* ---------- Ride along ---------- */
let along = null;
$("#fly").onclick = async () => {
  stop(); closePhoto();
  try { along ||= await import("/along.js?v=3"); } catch { return busy("Ride along didn't load. Reload the page to try again."); }
  const r = ride, P = r.points.map(p => [p[2], p[3], p[1], p[0], 0]), stat = d => r.points.length > 1 ? valuesAt(d, ["speed", "power", "heart", "temp"]).join(", ") : "";
  along.open({ name: r.name, story: r.story, points: P, shots: r.photos.filter(p => p.d != null).map(p => ({ id: p.id, src: "/api/photo/" + p.id + "/preview", small: thumb(p), film: p.video ? "/api/photo/" + p.id + "/video" : null, d: p.d, lat: p.lat, lon: p.lon, caption: p.caption, facts: [clock(p.s), far(p.d) + " in"].join(", ") })) },
    { el, far, high, say: stat, places: api("/api/rides/" + r.id + "/places").catch(() => []) });
};

function closePhoto(refit = true) {
  if (at < 0) return;
  at = -1; $("#photo").hidden = true; $("#photo").replaceChildren(); $("#stage").classList.remove("viewing");
  for (const b of $("#pins").children) b.removeAttribute("aria-current");
  unmark();
  map.invalidateSize({ animate: false }); if (refit) { fit(oneRide); readout(); }
}

function move(n) { const i = at + n; if (i >= 0 && i < ride.photos.length) go(i); else stop(); }
function stop() { clearInterval(playing); playing = null; $("#play").textContent = "Ride through the photos"; }
$("#play").onclick = () => {
  if (playing) return stop();
  if (at < 0 || at === ride.photos.length - 1) go(0);
  $("#play").textContent = "Pause";
  playing = setInterval(() => { const v = $("#photo video"); if (!v || v.paused) move(1); }, 2500);
};

addEventListener("keydown", e => {
  if (/INPUT|VIDEO|TEXTAREA/.test(e.target.tagName) || $("#print") || $("#along") || !ride || e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.key === "ArrowRight" && ride.photos.length) { e.preventDefault(); stop(); at < 0 ? go(0) : move(1); }
  if (e.key === "ArrowLeft" && at >= 0) { e.preventDefault(); stop(); move(-1); }
  if (e.key === "Escape" && at >= 0) { stop(); location.replace("#ride/" + ride.id); }
});

/* ---------- pages ---------- */
function busy(text) { $("#busy").hidden = !text; $("#busy").textContent = text || ""; }

function home() {
  stop(); closePhoto(false); ride = null;
  $("#app").classList.remove("open"); $("#profile").hidden = true;
  oneRide.remove(); here.remove(); busy(); heading(); drawList(); drawAll(); everyRide.addTo(map);
  map.invalidateSize({ animate: false }); fit(everyRide);
}

/* The 3D print page is its own file, loaded the first time it's opened. */
let printPage = null, config = {};
async function openPrint() {
  stop();
  const subject = ride ? { kind: "ride", ride } : { kind: "country", country: where, rides: visible(), show };
  try { printPage ||= await import("/print.js?v=13"); } catch { return busy("The 3D preview didn't load. Reload the page to try again."); }
  printPage.open(subject, { el, num, far, high, day, metric, config, the, picture: (id, small) => "/api/photo/" + id + "/" + (small ? "thumbnail" : "preview"), country: ride && (rides.find(r => r.id === ride.id) || {}).country });
}
$("#make").onclick = openPrint;

/* So is the window for sharing a country. */
let sharePage = null;
$("#share").onclick = async () => {
  try { sharePage ||= await import("/sharing.js?v=8"); } catch { return busy("The sharing window didn't load. Reload the page to try again."); }
  sharePage.open(where, { api, el, num, far, day, the, site: config.site });
};

function route() {
  if (printPage) printPage.close(); if (sharePage) sharePage.close(); if (along) along.close();
  const m = location.hash.match(/^#ride\/(\d+)(?:\/([0-9a-f-]+))?$/);
  if (m) openRide(+m[1], m[2] || null); else home();
}

function signIn() { if (optionsPage) optionsPage.close(); if (commentsPage) commentsPage.close(); written = null; $("#talk").hidden = $("#comments").hidden = true; if (along) along.close(); if (printPage) printPage.close(); if (sharePage) sharePage.close(); $("#app").hidden = true; $("#connect").hidden = true; $("#login").hidden = false; $("#login input").focus(); ways(); }

/* Single sign-on, when Immich is set up for it */
const problems = {
  expired: "That sign-in took too long or started in another window. Try again.", canceled: "Sign-in was canceled.",
  refused: "Immich didn't accept that sign-in. Check its OAuth settings, and that the email matches your Immich account.",
  other: "That account can't use this dashboard. Ask its owner to invite you.", empty: "Your rides aren't here yet. Run the dashboard setup again to fetch them from Strava.",
  down: "Immich isn't answering. Check that it's running." };
async function ways() {
  const said = new URLSearchParams(location.search).get("signin");
  if (said) { $("#login-error").textContent = problems[said] || problems.refused; history.replaceState(null, "", "/" + location.hash); }
  const w = await fetch("/api/signin").then(r => r.ok ? r.json() : null).catch(() => null);
  if (!w) return;
  $("#sso").hidden = !w.oauth; $("#sso").textContent = w.button;
  $("#by-password").hidden = !w.password;
  if (w.immich === false) { $("#login .quiet").textContent = "Enter this dashboard's password."; const f = $("#login form").email; f.closest("label").hidden = true; f.required = false; f.disabled = true; $("#login input[name=password]").focus(); }
}
$("#sso").onclick = async () => {
  const b = $("#sso"); b.disabled = true; $("#login-error").textContent = "";
  try { location.href = (await api("/api/oauth/start", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" })).url; }
  catch (x) { $("#login-error").textContent = x.message; }
  setTimeout(() => { b.disabled = false; }, 3000);
};

/* ---------- Strava, friends and copying photos ---------- */
const post = (path, body = {}) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
const strava = async () => { location.href = (await post("/api/strava/start")).url; };
const stravaSaid = { expired: "That took too long or started in another window. Try again.", canceled: "Strava wasn't connected.", scope: "Strava was connected without your activities. Try again, and leave the boxes about activities ticked.",
  full: "Strava doesn't let more people connect to this dashboard yet. Ask its owner to raise the limit in their Strava API settings.", different: "That's a different Strava account from the one these rides came from.", refused: "Strava didn't accept that. Try again.", down: "The part that gets rides from Strava isn't running." };
let optionsPage = null, me = { owner: true, connected: true };
$("#settings").onclick = async () => {
  try { optionsPage ||= await import("/settings.js?v=1"); } catch { return busy("Settings didn't load. Reload the page to try again."); }
  optionsPage.open({ api, post, el, num, me, strava, immich, site: config.site, left: () => { location.href = "/"; } });
};
$("#strava").onclick = async () => { const b = $("#strava"); b.disabled = true; $("#connect-error").textContent = ""; try { await strava(); } catch (x) { $("#connect-error").textContent = x.message; b.disabled = false; } };
$("#leave").onclick = () => $("#logout").click();

/* ---------- new rides from Strava ---------- */
let checking = false;
async function newer() {                   // shows when Strava was last checked, and brings in rides that arrived since
  if ($("#app").hidden) return null;
  const s = await api("/api/sync").catch(() => null); if (!s) return null;
  const at = s.at && new Date(s.at * 1000), today = at && at.toDateString() === new Date().toDateString();
  $("#sync").hidden = !s.can && !s.at; $("#sync button").hidden = !s.can;
  if (!checking) $("#sync span").textContent = s.problem ? s.problem : at ? "Strava checked " + (today ? "at " : at.toLocaleDateString([], { month: "short", day: "numeric" }) + " at ") + at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) + "." + (s.left > 20 ? " Full routes for " + num(s.left) + " older rides are still coming." : "") : "Getting your rides from Strava. This can take a few minutes.";
  s.fresh = [];
  if (s.count !== rides.length || s.latest !== (rides[0] || {}).id) {
    const known = new Set(rides.map(r => r.id)), got = await api("/api/rides").catch(() => null); if (!got) return s;
    rides = got; s.fresh = got.filter(r => !known.has(r.id)); drawWhere(); drawList(); if (!ride && !location.hash) home();
  }
  return s;
}
const added = s => { const r = s.fresh[0], n = s.fresh.length; $("#sync span").replaceChildren(n === 1 ? "New ride: " : num(n) + " new rides. Latest: ", el("a", { href: "#ride/" + r.id, textContent: r.name }), "."); };
$("#sync button").onclick = async () => {
  if (checking) return; checking = true;  const say = $("#sync span"), b = $("#sync button"); b.hidden = true; say.textContent = "Checking Strava…";
  let s = null;
  try {
    const before = (await api("/api/sync")).at || 0; await api("/api/sync", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    for (let k = 0; k < 45; k++) { await new Promise(r => setTimeout(r, 2000)); s = await newer(); if (s && s.at > before) break; }
    checking = false;
    if (!s || s.at <= before) say.textContent = "Still checking. New rides will show up here by themselves.";
    else if (s.fresh.length) added(s); else if (s.problem) say.textContent = s.problem; else say.textContent = "No new rides on Strava.";
  } catch (x) { if (x.message !== "signed out") say.textContent = x.message; }
  checking = false; b.hidden = false;
};
/* ---------- comments on shared pages ---------- */
let commentsPage = null, written = null;
function counted(state) {
  written = state; const n = state.waiting;
  $("#comments").hidden = !state.pages.length; $("#talk").hidden = !n; $("#talk button").textContent = n === 1 ? "1 new comment to read" : num(n) + " new comments to read";
}
async function newComments() { if (!me.owner || $("#app").hidden) return; try { counted(await api("/api/comments")); } catch {} }
$("#comments").onclick = $("#talk button").onclick = async () => {
  try { commentsPage ||= await import("/comments.js?v=1"); } catch { return busy("Comments didn't load. Reload the page to try again."); }
  await newComments(); commentsPage.open(written || { waiting: 0, pages: [] }, { el, num, post, the, changed: counted });
};
const glance = async () => { if (document.hidden || checking) return; const s = await newer(); if (s && s.fresh.length) added(s); newComments(); };
setInterval(glance, 5 * 60000); setInterval(() => { if (!rides.length && !$("#app").hidden) glance(); }, 8000); document.addEventListener("visibilitychange", glance);

async function start() {
  try {
    me = await api("/api/me"); const said = new URLSearchParams(location.search).get("strava");
    if (said) history.replaceState(null, "", "/" + location.hash);
    $("#login").hidden = true; $("#connect").hidden = me.connected;
    if (!me.connected) { $("#app").hidden = true; $("#strava").hidden = !me.can; $("#connect-error").textContent = said ? stravaSaid[said] || stravaSaid.refused : me.can ? "" : "The owner of this dashboard still has to set up Strava."; return; }
    if (said) setTimeout(() => { $("#sync").hidden = false; $("#sync span").textContent = stravaSaid[said] || stravaSaid.refused; }, 1500);
    $("#login").hidden = true; $("#app").hidden = false; map.invalidateSize({ animate: false });
    busy("Matching your photos to your rides");
    [rides, config] = await Promise.all([api("/api/rides"), api("/api/config")]); immich = config.immich; busy(); $("#notice").hidden = !config.notice; $("#notice").textContent = config.notice || ""; drawWhere(); $("#units").textContent = metric ? "Use miles" : "Use kilometers"; drawList(); route(); newer(); newComments();
  } catch (e) { if (e.message !== "signed out") { $("#app").hidden = false; busy(e.message); } }
}

$("#login form").addEventListener("submit", async e => {
  e.preventDefault();
  const f = e.target, b = $("#by-password button"); b.disabled = true; $("#login-error").textContent = "";
  try { await api("/api/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email: f.email.value, password: f.password.value }) }); f.reset(); start(); }
  catch (x) { $("#login-error").textContent = x.message; }
  b.disabled = false;
});
$("#logout").onclick = async () => { await api("/api/logout", { method: "POST" }).catch(() => {}); rides = []; ride = null; location.hash = ""; signIn(); };
$("#back").onclick = () => { location.hash = ""; };
$("#side h1").onclick = () => { location.hash = ""; };
$("#search").oninput = refresh;
$("#mate").onchange = e => { mate = e.target.value; if (ride) location.hash = ""; else refresh(); };
$("#where").onchange = e => { where = e.target.value; if (ride) location.hash = ""; else refresh(); };
$("#group").onclick = () => { byCountry = !byCountry; try { localStorage.setItem("group", byCountry ? "country" : "year"); } catch {} drawWhere(); drawList(); };
for (const b of document.querySelectorAll(".which button")) b.onclick = () => {
  show = b.dataset.show; limit = 150;
  for (const c of document.querySelectorAll(".which button")) c.setAttribute("aria-pressed", String(c === b));
  refresh();
};
$("#units").onclick = () => { metric = !metric; try { localStorage.setItem("units", metric ? "km" : "mi"); } catch {} $("#units").textContent = metric ? "Use miles" : "Use kilometers"; heading(); drawList(); if (ride) drawProfile(); };
addEventListener("hashchange", () => { if (rides.length) route(); });
let wait; addEventListener("resize", () => { clearTimeout(wait); wait = setTimeout(() => { map.invalidateSize({ animate: false }); if (ride) drawProfile(); }, 120); });
start();
