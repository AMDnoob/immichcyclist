"use strict";
/* The public page for a country's rides: browse them, take a GPX of all or part of one, or plan a new route on the same roads. */
const $ = s => document.querySelector(s), NS = "http://www.w3.org/2000/svg";
const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
const svg = (tag, attrs) => { const e = document.createElementNS(NS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); return e; };
const draft = location.search === "?draft", base = location.pathname.replace(/\/$/, "");
let metric = !/^en-(US|GB)$/.test(navigator.language);
try { const u = localStorage.getItem("units"); if (u) metric = u === "km"; } catch {}
const num = (n, d = 0) => n.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
const far = m => metric ? num(m / 1000, 1) + " km" : num(m / 1609.344, 1) + " mi";
const high = m => metric ? num(m) + " m" : num(m * 3.28084) + " ft";
const get = async f => { const r = await fetch(base + "/" + f + (draft ? "?draft" : "")); if (!r.ok) throw new Error("gone"); return r.json(); };

let data, tab = "rides", chosen = null, path = null, part = [0, 1], turn = 0;
let writing = false, side = "rides", said = null, about = null;   // the open tab, the approved comments, and the photo a new comment is about
/* path: { name, points: [[lat, lon, altitude or null, meters along, piece]], climb } */

function line(s) {                         // Google's encoded polyline format
  const out = []; let i = 0, a = 0, b = 0;
  while (i < s.length) for (const k of [0, 1]) {
    let c, shift = 0, v = 0;
    do { c = s.charCodeAt(i++) - 63; v |= (c & 31) << shift; shift += 5; } while (c >= 32);
    v = v & 1 ? ~(v >> 1) : v >> 1;
    if (k) { b += v; out.push([a / 1e5, b / 1e5]); } else a += v;
  }
  return out;
}
function meters(a, b) { return Math.hypot((a[0] - b[0]) * 110574, (a[1] - b[1]) * 111320 * Math.cos((a[0] + b[0]) * Math.PI / 360)); }

/* ---------- map ---------- */
let map, rides = [], picked, here, pins;
function drawMap() {
  map = L.map("map", { preferCanvas: true, zoomSnap: .5 }).setView([30, 0], 2);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors' }).addTo(map);
  const all = L.featureGroup();
  rides = data.rides.map((r, n) => L.polyline(r.lines.map(line), { color: "#d6006c", weight: 3, opacity: .6 }).bindTooltip(el("span", { textContent: r.name }), { sticky: true }).on("click", () => { if (tab === "rides") location.hash = "ride-" + (n + 1); }).addTo(all));
  rides.all = all.addTo(map);
  picked = L.featureGroup().addTo(map);
  pins = L.featureGroup();
  here = L.marker([0, 0], { icon: L.divIcon({ className: "", html: '<div class="here"></div>', iconSize: [18, 18] }), interactive: false, keyboard: false, zIndexOffset: 1000 });
  map.on("click", e => { if (tab === "plan") place(e.latlng); });
  fit(all);
}
// A dot for each photo: of every ride, or just the chosen one
function dots() {
  pins.clearLayers();
  if (tab !== "rides") return pins.remove();
  data.rides.forEach((r, n) => { if (chosen == null || chosen === n) shots(n).forEach((p, k) => L.circleMarker([p[1], p[2]], { radius: chosen == null ? 5 : 7, color: "#14304a", weight: 2, fillColor: "#fff", fillOpacity: 1 }).on("click", e => { L.DomEvent.stop(e); look(n, k); }).addTo(pins)); });
  pins.addTo(map).bringToFront();
}
const shots = n => data.rides[n].photos || [];     // [[name, lat, lon, meters along, width, height, { c: caption, h: altitude, t: temperature, v: seconds, for a clip }]]
const photo = (p, small) => `${base}/p/${p[0]}${small ? "s" : ""}.jpg${draft ? "?draft" : ""}`;
const film = p => (p[6] || {}).v ? `${base}/p/${p[0]}.mp4${draft ? "?draft" : ""}` : null;
const warm = t => num(metric ? t : t * 1.8 + 32) + (metric ? " °C" : " °F");
const facts = p => { const m = p[6] || {}; return [far(p[3]) + " in", m.h == null ? "" : "at " + high(m.h), m.t == null ? "" : warm(m.t)].filter(Boolean).join(", "); };
const things = P => { const v = P.filter(film).length, n = P.length - v; return [n ? num(n) + (n === 1 ? " photo" : " photos") : "", v ? num(v) + (v === 1 ? " clip" : " clips") : ""].filter(Boolean).join(" and "); };

/* ---------- photos ---------- */
let seen = null;                           // { n, k }: the photo being looked at
function strip() {
  const box = $("#strip"), P = chosen == null || tab !== "rides" ? [] : shots(chosen);
  box.hidden = !P.length;
  box.replaceChildren(...P.map((p, k) => el("button", { type: "button", onclick: () => look(chosen, k), onmouseenter: () => here.setLatLng([p[1], p[2]]).addTo(map), onmouseleave: () => here.remove() }, el("img", { src: photo(p, true), alt: (p[6] || {}).c || (film(p) ? "Clip " : "Photo ") + (k + 1) + " of " + P.length, loading: "lazy" }), film(p) ? el("span", { textContent: "Clip" }) : "")));
  box.scrollLeft = 0;
}
function look(n, k) {
  const P = shots(n), p = P[k], box = $("#look"), im = $("#look img");
  seen = { n, k };
  const v = $("#look video"), clip = film(p), own = (p[6] || {}).c;
  im.hidden = !!clip; v.hidden = !clip; v.pause();
  for (const e of [im, v]) { e.width = p[4]; e.height = p[5]; }
  if (clip) { v.poster = photo(p); v.src = clip; v.play().catch(() => {}); } else { v.removeAttribute("src"); im.src = photo(p); im.alt = own || "Photo " + (k + 1) + " of " + P.length + " from " + data.rides[n].name; }
  $("#look p").replaceChildren(own ? el("strong", { textContent: own }) : "", el("span", { textContent: data.rides[n].name + ", " + facts(p) }), ...(said || []).filter(c => c.photo === p[0] && !c.to).map(c => el("span", { className: "word", textContent: c.name + ": " + c.text })));
  $("#prev").disabled = !k; $("#next").disabled = k === P.length - 1;
  for (const q of [P[k + 1], P[k - 1]]) if (q) new Image().src = photo(q);
  if (!box.open) box.showModal();
}
const step = d => { if (seen && shots(seen.n)[seen.k + d]) look(seen.n, seen.k + d); };
$("#prev").onclick = () => step(-1); $("#next").onclick = () => step(1); $("#shut").onclick = () => $("#look").close();
$("#look").onclick = e => { if (e.target === e.currentTarget) e.target.close(); };
$("#look").onkeydown = e => { if (e.target.tagName === "VIDEO") return; const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (d) { e.preventDefault(); step(d); } };
$("#look").onclose = () => { seen = null; $("#look video").pause(); };

function fit(layer) { const b = layer.getBounds(); if (b.isValid()) map.fitBounds(b, { padding: [30, 30], animate: false }); }

/* ---------- speed, power, heart rate and cadence ---------- */
const KINDS = {
  speed: { name: "Speed", say: v => num(metric ? v * 3.6 : v * 2.236936, 1) + (metric ? " km/h" : " mph"), scale: v => metric ? v * 3.6 : v * 2.236936 },
  power: { name: "Power", say: v => num(Math.round(v)) + " W" }, heart: { name: "Heart rate", say: v => num(Math.round(v)) + " bpm", loose: true }, cadence: { name: "Cadence", say: v => num(Math.round(v)) + " rpm", loose: true } };
let kind = ""; try { kind = localStorage.getItem("share-stat") || ""; } catch {}
const quick = n => ((data.rides[n].stats || {}).speed || {}).avg || 0;
const hours = s => { const m = Math.round(s / 60); return m < 60 ? m + " min" : num(Math.floor(m / 60)) + " h " + m % 60 + " min"; };
// What each was at a share of the way along (0 to 1)
function valuesAt(S, f, only) { return Object.keys(KINDS).filter(k => S && (S[k] || []).length && (!only || only.includes(k))).map(k => KINDS[k].say(S[k][Math.min(S[k].length - 1, Math.max(0, Math.floor(f * S[k].length)))])); }
function inPart(S, k) {                    // the average over the chosen part: slow stretches take longer, so they count for more
  const V = S[k], a = Math.floor(part[0] * V.length), b = Math.max(a + 1, Math.ceil(part[1] * V.length)); let sum = 0, of = 0;
  for (let i = a; i < b; i++) { const v = S.speed ? Math.max(.5, S.speed[Math.min(S.speed.length - 1, Math.floor(i / V.length * S.speed.length))]) : 1; sum += V[i] / v; of += 1 / v; }
  return sum / of;
}
function stats() {
  const box = $("#stats"), whole = part[0] === 0 && part[1] === 1, sums = path && path.sums || {}, S = path && path.stats || {}, some = tab === "rides" ? Object.keys(KINDS).filter(k => sums[k]) : [];
  box.hidden = !some.length; if (!some.length) return;
  const now = some.includes(kind) && S[kind] ? kind : "";
  $("#kinds").replaceChildren(...some.map(k => {
    const s = sums[k], K = KINDS[k], more = now === k && whole ? [k === "speed" ? "highest " + K.say(s.max) : "highest " + num(s.max), s.np ? "weighted " + num(s.np) + " W" : "", s.kj ? num(s.kj) + " kJ of work" : ""].filter(Boolean).join(", ") : "";
    const b = el("button", { type: "button", disabled: !S[k], onclick: () => { kind = now === k ? "" : k; try { localStorage.setItem("share-stat", kind); } catch {} stats(); map.invalidateSize({ animate: false }); } }, el("span", { textContent: K.name }), el("strong", { textContent: K.say(whole || !S[k] ? s.avg : inPart(S, k)) + (more ? ", " + more : "") }));
    b.setAttribute("aria-pressed", String(now === k)); return b;
  }), ...(whole && sums.speed && sums.speed.time ? [el("button", { type: "button", tabIndex: -1, disabled: true, style: "opacity:1" }, el("span", { textContent: "Time riding" }), el("strong", { textContent: hours(sums.speed.time) }))] : []));
  const box2 = $("#trace"), g = $("#trace svg"); box2.hidden = !now; g.replaceChildren(); if (!now) return;
  const K = KINDS[now], W = box2.clientWidth, H = box2.clientHeight, V = S[now].map(K.scale || (v => v)), n = Math.min(V.length, Math.max(20, Math.floor(W / 4)));
  const v = Array.from({ length: n }, (_, i) => { const a = Math.floor(i / n * V.length), b = Math.max(a + 1, Math.floor((i + 1) / n * V.length)); return V.slice(a, b).reduce((x, y) => x + y, 0) / (b - a); });
  const order = [...v].sort((a, b) => a - b), top = order[n - 1], q = f => order[Math.floor(f * (n - 1))], cuts = [q(.25), q(.5), q(.75)], tone = x => cuts.filter(c => x > c).length;
  const zero = K.loose ? Math.floor(order[0] / 10) * 10 : 0, step = [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000].find(s => (top - zero) / s <= 3) || 2000, roof = Math.max(top, zero + step), Y = x => H - 2 - (x - zero) / (roof - zero || 1) * (H - 12);
  for (let i = 0; i < n;) { let j = i; const c = tone(v[i]); while (j + 1 < n && tone(v[j + 1]) === c) j++; let d = `M${(i / n * W).toFixed(1)} ${H - 2}`; for (let b = i; b <= j; b++) d += `V${Y(v[b]).toFixed(1)}H${((b + 1) / n * W).toFixed(1)}`; g.append(svg("path", { d: d + `V${H - 2}Z`, fill: `var(--s${c})` })); i = j + 1; }
  for (let t = zero + (K.loose ? 0 : step); t <= roof; t += step) { g.append(svg("line", { x1: 0, x2: W, y1: Y(t), y2: Y(t), stroke: "var(--line)", "stroke-width": 1 })); const l = svg("text", { x: 2, y: Math.max(11, Y(t) - 3), class: "axis" }); l.textContent = num(t) + (t + step > roof ? K.say(0).replace(/^[-\d.,]+/, "") : ""); g.append(l); }
}

/* ---------- comments ---------- */
async function loadTalk() {
  try { said = (await get("comments.json")).comments; } catch { said = null; }
  for (const e of [$('.which [data-tab="talk"]'), $("#talk-photo")]) e.hidden = !said;
  if (said) { talk(); mark_(); }
}
const mine = n => said ? said.filter(c => n == null || c.ride === n) : [];
const mark_ = () => { const b = $("#talk-one"), n = chosen == null ? 0 : mine(chosen).length; b.hidden = !said || tab !== "rides" || chosen == null; b.textContent = n ? "Comments (" + n + ")" : "Comment"; };
function talk() {
  if (!said) return;
  const all = said.length; $('.which [data-tab="talk"]').textContent = all ? "Comments (" + num(all) + ")" : "Comments";
  const f = $("#write").elements, pick_ = f.about, want = about ? String(about.n) : chosen == null ? "" : String(chosen);
  if (pick_.options.length !== data.rides.length + 1) pick_.replaceChildren(el("option", { value: "", textContent: "The whole page" }), ...data.rides.map((r, n) => el("option", { value: n, textContent: r.name })));
  pick_.value = want;
  $("#about-photo").hidden = !about; if (about) $("#about-photo img").src = photo([about.name], true);
  if (!f.name.value) try { f.name.value = localStorage.getItem("comment-name") || ""; } catch {}
  for (const x of $("#write").querySelectorAll("input, textarea, select, .main-button")) x.disabled = draft;
  $("#write > .quiet").textContent = draft ? "Visitors can write here once this page is published." : "Comments show up here once the rider has read and approved them.";
  const show_ = mine(chosen), day = s => new Date(s + "T12:00:00Z").toLocaleDateString("en-US", { month: "long", day: "numeric", year: "numeric" });
  const one = c => {
    const k = c.photo && c.ride != null ? shots(c.ride).findIndex(p => p[0] === c.photo) : -1;
    return el("li", {}, el("strong", { textContent: c.mine ? "The rider" : c.name }), el("span", { className: "quiet", textContent: "  " + day(c.day) }), el("p", { textContent: c.text }),
      !c.to && k >= 0 ? el("button", { type: "button", className: "pic", onclick: () => look(c.ride, k) }, el("img", { src: photo(shots(c.ride)[k], true), alt: "The photo this is about", loading: "lazy" })) : "",
      !c.to && c.ride != null && chosen == null ? el("button", { type: "button", className: "link", textContent: data.rides[c.ride].name, onclick: () => { location.hash = "ride-" + (c.ride + 1); } }) : "",
      ...(c.to ? [] : [said.filter(x => x.to === c.id)].filter(a => a.length).map(a => el("ul", {}, ...a.map(one)))));
  };
  $("#begin").hidden = writing || !said.length; $("#write").hidden = !writing && !!said.length;      // reading comes first where there's something to read
  const heads = show_.filter(c => !c.to || !said.some(x => x.id === c.to)).reverse();
  $("#said").replaceChildren(...heads.map(one), ...(chosen != null && said.length > show_.length ? [el("li", {}, el("button", { type: "button", className: "link", textContent: "Show comments on every ride", onclick: () => { history.replaceState(null, "", location.pathname + location.search); pick(null); } }))] : []));
}
$("#begin").onclick = () => { writing = true; talk(); $("#write textarea").focus(); };
$("#write select").onchange = e => { about = null; const v = e.target.value; if (v === "") { history.replaceState(null, "", location.pathname + location.search); pick(null); } else location.hash = "ride-" + (+v + 1); };
$("#about-photo button").onclick = () => { about = null; talk(); };
$("#write").onsubmit = async e => {
  e.preventDefault(); const f = e.target.elements, b = $("#write .main-button"), told = $("#sent"), v = f.about.value;
  b.disabled = true; told.hidden = true;
  try {
    const r = await fetch(base + "/comment", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ride: v === "" ? null : +v, photo: about ? about.name : null, name: f.name.value, text: f.text.value, web: f.web.value }) });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "");
    try { localStorage.setItem("comment-name", f.name.value.trim()); } catch {}
    f.text.value = ""; about = null; writing = false; talk(); told.textContent = "Sent. Your comment will show up here once the rider has approved it.";
  } catch (x) { told.textContent = x instanceof TypeError || !x.message ? "That didn't go through. Check your connection and try again." : x.message; }
  told.hidden = false; b.disabled = false;
};
const toTalk = write => { writing = write; open("talk"); if (innerWidth <= 800) $("#side").scrollIntoView(); if (!draft && write) $("#write textarea").focus({ preventScroll: innerWidth <= 800 }); };
$("#talk-one").onclick = () => { about = null; toTalk(!mine(chosen).length); };
$("#talk-photo").onclick = () => { const s = seen; $("#look").close(); about = { n: s.n, name: shots(s.n)[s.k][0] }; if (chosen !== s.n) { const keep = about; history.replaceState(null, "", "#ride-" + (s.n + 1)); pick(s.n); about = keep; } toTalk(true); };

/* ---------- rides ---------- */
function list() {
  const by = $("#order select").value, order = data.rides.map((_, n) => n), R = data.rides;
  order.sort((a, b) => by === "name" ? R[a].name.localeCompare(R[b].name) : by === "short" ? R[a].dist - R[b].dist : by === "fast" ? quick(b) - quick(a) : R[b][by] - R[a][by]);
  $("#rides").replaceChildren(...order.map(n => {
    const b = el("button", { onclick: () => { location.hash = "ride-" + (n + 1); } }, shots(n).length ? el("img", { src: photo(shots(n)[shots(n).length >> 1], true), alt: "", loading: "lazy" }) : "",
      el("strong", { textContent: R[n].name }), el("span", { textContent: far(R[n].dist) + (R[n].climb ? ", " + high(R[n].climb) + " of climbing" : "") + (shots(n).length ? ", " + things(shots(n)) : "") }));
    if (n === chosen) b.setAttribute("aria-current", "true");
    return el("li", {}, b);
  }));
}

function unfold(d) {
  const points = []; let m = 0;
  d.pieces.forEach((p, k) => line(p.line).forEach((q, i, a) => { if (i) m += meters(a[i - 1], q); points.push([q[0], q[1], p.alt ? p.alt[i] : null, m, k]); }));
  return points;
}

/* ---------- Ride along ---------- */
let along = null, setting = false;
async function fly(n) {
  if (setting) return; setting = true;
  try {
    along ||= await import("/along.js?v=3");
    const r = data.rides[n], d = await get("r/" + n + ".json"), points = unfold(d), end = points.length && points[points.length - 1][3];
    if (points.length < 2) return;
    history.replaceState(null, "", "#ride-" + (n + 1)); if (tab === "rides") pick(n);
    along.open({ name: r.name, story: r.story, points, shots: shots(n).map(p => ({ id: p[0], src: photo(p), small: photo(p, true), film: film(p), d: p[3], lat: p[1], lon: p[2], w: p[4], h: p[5], caption: (p[6] || {}).c, facts: facts(p) })) },
      { el, far, high, places: d.places || [], say: m => valuesAt(d.stats, m / end, ["speed", "power", "heart"]).join(", "), next: n ? { name: data.rides[n - 1].name, go: () => fly(n - 1) } : null });      // the latest ride comes first in the list
  } catch { alert("Ride along didn't load. Check your connection and try again."); } finally { setting = false; }
}
$("#fly-all").onclick = () => fly(data.rides.length - 1);
$("#fly").onclick = () => fly(chosen);

async function pick(n) {
  if (n !== chosen) about = null;
  chosen = n; list(); talk(); path = null; const mine = ++turn;
  for (const l of rides) l.setStyle({ opacity: n == null ? .6 : .22 });
  if (n == null) return show();
  let d; try { d = await get("r/" + n + ".json"); } catch { return; }
  if (mine !== turn || tab !== "rides") return;
  path = { name: data.rides[n].name, points: unfold(d), stats: d.stats || {}, sums: data.rides[n].stats || {} }; part = [0, 1];
  show(); fit(picked);
  if (innerWidth <= 800) scrollTo({ top: 0 });
}

/* ---------- elevation, and choosing a part of a ride ---------- */
const at = d => {                          // where you are after d meters
  const P = path.points; let a = 0, b = P.length - 1;
  while (b - a > 1) { const m = (a + b) >> 1; if (P[m][3] <= d) a = m; else b = m; }
  const p = P[a], q = P[b], f = Math.min(1, Math.max(0, (d - p[3]) / ((q[3] - p[3]) || 1)));
  if (p[4] !== q[4]) return f < 1 ? [...p] : [...q];
  return [p[0] + (q[0] - p[0]) * f, p[1] + (q[1] - p[1]) * f, p[2] == null ? null : p[2] + (q[2] - p[2]) * f, d, p[4]];
};
function pieces() {                        // the chosen part, as separate stretches where something was left out
  const P = path.points, end = P[P.length - 1][3], a = part[0] * end, b = part[1] * end, out = [];
  const pts = part[0] === 0 && part[1] === 1 ? P : [at(a), ...P.filter(p => p[3] > a && p[3] < b), at(b)];
  for (const p of pts) { if (!out.length || out[out.length - 1][0][4] !== p[4]) out.push([]); out[out.length - 1].push(p); }
  return out.filter(s => s.length > 1);
}
function climb(segs) {                     // ignores wiggles under 3 meters
  let up = 0;
  for (const s of segs) { if (s[0][2] == null) continue; let lo = s[0][2], hi = lo; for (const p of s) { if (p[2] > hi) hi = p[2]; else if (p[2] < hi - 3) { up += hi - lo; lo = hi = p[2]; } if (p[2] < lo) lo = hi = p[2]; } up += hi - lo; }
  return up;
}

function show() {
  const foot = $("#foot"), was = foot.offsetHeight;
  foot.hidden = !path || path.points.length < 2;
  strip();
  if (was !== foot.offsetHeight) map.invalidateSize({ animate: false });
  picked.clearLayers(); here.remove();
  if (!foot.hidden) { mark(); profile(); }
  dots();
}
function mark() {
  const segs = pieces(), whole = part[0] === 0 && part[1] === 1, P = path.points, d = segs.reduce((s, q) => s + q[q.length - 1][3] - q[0][3], 0), up = climb(segs);
  picked.clearLayers();
  if (!whole) L.polyline(drawn(splits(P)), { color: "#14304a", weight: 3, opacity: .55, interactive: false }).addTo(picked);
  L.polyline(drawn(segs), { color: "#fff", weight: 9, opacity: .9, interactive: false }).addTo(picked);
  L.polyline(drawn(segs), { color: "#d6006c", weight: 5, opacity: 1, interactive: false }).addTo(picked);
  $("#foot h2").textContent = path.name;
  $("#facts").textContent = (whole ? "" : "Chosen part: ") + far(d) + (up >= 1 ? ", " + high(up) + " of climbing, highest point " + high(segs.reduce((h, q) => q.reduce((k, p) => Math.max(k, p[2]), h), -1e9)) : "") + (path.against > 200 ? ". " + far(path.against) + " goes the opposite way to these rides, so check for one-way streets." : tab === "rides" && whole ? ". Drag the ends of the profile to take just a part." : "");
  $("#fly").hidden = tab !== "rides"; const told = tab === "rides" && data.rides[chosen].story; $("#story").hidden = !told; $("#story").textContent = told || "";
  $("#print-one").hidden = tab !== "rides" || !data.prints; mark_(); stats();
  $("#get").textContent = whole ? "Download GPX" : "Download this part";
}
const drawn = segs => segs.map(s => s.map(p => [p[0], p[1]]));
function splits(P) { const out = []; for (const p of P) { if (!out.length || out[out.length - 1][0][4] !== p[4]) out.push([]); out[out.length - 1].push(p); } return out; }

function profile() {
  const box = $("#plot"), s = $("#plot svg"), P = path.points, W = box.clientWidth, H = box.clientHeight, floor = H - 18, end = P[P.length - 1][3];
  s.replaceChildren(); for (const g of box.querySelectorAll(".grip")) g.remove();
  const flat = P[0][2] == null; let lo = Infinity, hi = -Infinity;
  for (const p of P) { if (p[2] < lo) lo = p[2]; if (p[2] > hi) hi = p[2]; }
  const X = d => d / end * W, Y = a => flat ? floor - 16 : floor - 5 - (a - lo) / Math.max(hi - lo, 80) * (floor - 13);
  const n = Math.min(300, Math.floor(W / 4)), tones = ["var(--g0)", "var(--g1)", "var(--g2)", "var(--g3)"];
  let p = at(0);
  for (let i = 1; i <= n; i++) {
    const q = at(end * i / n), g = flat || p[4] !== q[4] ? 0 : (q[2] - p[2]) / ((q[3] - p[3]) || 1) * 100, c = tones[g >= 9 ? 3 : g >= 6 ? 2 : g >= 3 ? 1 : 0];
    s.append(svg("path", { d: `M${X(p[3])} ${floor}V${Y(p[2])}L${X(q[3]) + .5} ${Y(q[2])}V${floor}Z`, fill: c })); p = q;
  }
  const unit = metric ? 1000 : 1609.344, every = [1, 2, 5, 10, 20, 25, 50, 100].find(k => end / unit / k <= W / 90) || 200;
  for (let k = 0; k <= end / unit; k += every) { const x = X(k * unit); if (k && x > W - 14) break; const t = svg("text", { x, y: H - 3, class: "axis", "text-anchor": k ? "middle" : "start" }); t.textContent = k ? num(k) : metric ? "0 km" : "0 mi"; s.append(t); }
  const shade = [svg("rect", { y: 0, height: floor, fill: "#fff", opacity: .72 }), svg("rect", { y: 0, height: floor, fill: "#fff", opacity: .72 })]; s.append(...shade);
  const lay = () => { shade[0].setAttribute("x", 0); shade[0].setAttribute("width", part[0] * W); shade[1].setAttribute("x", part[1] * W); shade[1].setAttribute("width", Math.max(0, (1 - part[1]) * W)); };
  lay();
  const read = $("#read");
  const spot = f => {
    const q = at(f * end); here.setLatLng([q[0], q[1]]).addTo(map);
    read.textContent = [far(q[3]) + " in", q[2] == null ? "" : high(q[2]), ...(tab === "rides" ? valuesAt(path.stats, f) : [])].filter(Boolean).join(", "); read.hidden = false;
    read.style.left = Math.min(W - read.offsetWidth, Math.max(0, f * W - read.offsetWidth / 2)) + "px";
  };
  box.onpointermove = e => { if (e.target.className !== "grip") spot(Math.min(1, Math.max(0, (e.clientX - box.getBoundingClientRect().left) / W))); };
  box.onpointerleave = () => { here.remove(); read.hidden = true; };
  $("#trace").onpointermove = box.onpointermove; $("#trace").onpointerleave = box.onpointerleave; read.hidden = true;
  if (tab !== "rides") return;
  const least = Math.min(.5, 500 / end);
  for (const k of [0, 1]) {
    const g = el("button", { className: "grip", type: "button" }), said = () => { g.style.left = part[k] * W + "px"; g.setAttribute("aria-valuenow", Math.round(part[k] * 100)); g.setAttribute("aria-valuetext", far(part[k] * end)); };
    g.setAttribute("role", "slider"); g.setAttribute("aria-label", k ? "End of the part" : "Start of the part"); g.setAttribute("aria-valuemin", 0); g.setAttribute("aria-valuemax", 100);
    const set = f => { part[k] = k ? Math.min(1, Math.max(part[0] + least, f)) : Math.max(0, Math.min(part[1] - least, f)); said(); lay(); mark(); spot(part[k]); };
    g.onpointerdown = e => { g.setPointerCapture(e.pointerId); const move = v => set((v.clientX - box.getBoundingClientRect().left) / W); g.onpointermove = move; g.onpointerup = g.onpointercancel = () => { g.onpointermove = null; here.remove(); read.hidden = true; }; };
    g.onkeydown = e => { const v = { ArrowLeft: -.01, ArrowRight: .01, ArrowDown: -.01, ArrowUp: .01, PageUp: .1, PageDown: -.1 }[e.key]; if (v) { e.preventDefault(); set(part[k] + v); } };
    said(); box.append(g);
  }
}

/* ---------- GPX ---------- */
const safe = s => s.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/g, "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
function gpx(name, tracks) {
  return '<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1" creator="immichcyclist" xmlns="http://www.topografix.com/GPX/1/1">\n<metadata><name>' + safe(name) + "</name></metadata>\n" + tracks.map(t =>
    "<trk><name>" + safe(t.name) + "</name><type>cycling</type>" + t.segs.map(s => "<trkseg>\n" + s.map(p => `<trkpt lat="${p[0].toFixed(5)}" lon="${p[1].toFixed(5)}">${p[2] == null ? "" : `<ele>${p[2].toFixed(1)}</ele>`}</trkpt>\n`).join("") + "</trkseg>").join("") + "</trk>\n").join("") + "</gpx>\n";
}
function save(name, tracks) {
  const url = URL.createObjectURL(new Blob([gpx(name, tracks)], { type: "application/gpx+xml" })), a = el("a", { href: url, download: (name.replace(/[^\p{L}\p{N}\-_ ]+/gu, "").trim().slice(0, 60) || "route") + ".gpx" });
  document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 60000);
}
$("#get").onclick = () => { const name = tab === "plan" ? $("#route-name").value.trim() || path.name : path.name + (part[0] === 0 && part[1] === 1 ? "" : ", part"); save(name, [{ name, segs: pieces() }]); };
$("#all").onclick = () => save(data.title, data.rides.map(r => ({ name: r.name, segs: r.lines.map(line) })));

/* ---------- 3D prints ---------- */
let printPage = null;
async function print3d(subject) {
  try { printPage ||= await import("/print.js?v=11"); } catch { return alert("The 3D preview didn't load. Reload the page to try again."); }
  printPage.open(subject, { el, num, far, high, metric, the: c => c, day: () => "", country: data.country, config: { bed: [256, 256] }, picture: (id, small) => photo([id], small),
    shared: { print: base + "/print" + (draft ? "?draft" : ""), page: location.origin + base } });
}
$("#print-all").onclick = () => print3d({ kind: "country", country: data.country, rides: data.rides.map(r => ({ ...r })) });
$("#print-one").onclick = () => {
  const r = data.rides[chosen], P = path.points;
  print3d({ kind: "ride", ride: { id: chosen, name: r.name, type: "Ride", dist: r.dist, climb: r.climb, points: P.map(p => [p[3], p[2]]), photos: shots(chosen) } });
};

/* ---------- planning a route on roads from these rides ---------- */
let net = null, stops = [], legs = [], web = null;
const AGAINST = 1.6;                       // roads only ridden the other way count as this much longer
const tell = t => { $("#tell").textContent = t; };

async function loadRoads() {
  tell("Loading the roads");
  const d = await get("roads.json"), links = Array.from({ length: d.nodes }, () => []), spot = [];
  const edges = d.edges.map(([a, b, s, alt, one, two], i) => {
    const p = line(s).map((q, k) => [q[0], q[1], alt ? alt[k] : null]), along = [0];
    for (let k = 1; k < p.length; k++) along.push(along[k - 1] + meters(p[k - 1], p[k]));
    links[a].push(i); if (a !== b) links[b].push(i);
    spot[a] = p[0]; spot[b] = p[p.length - 1];
    return { a, b, p, along, len: along[along.length - 1], one, two };
  });
  net = { edges, links, spot };
  web = L.featureGroup(edges.length ? [L.polyline(drawn(edges.map(e => e.p)), { color: "#d6006c", weight: 3, opacity: .5, interactive: false })] : []);
}

function nearest(ll) {                     // the closest place on any road
  const k = Math.cos(ll.lat * Math.PI / 180) * 111320, best = { m: Infinity };
  net.edges.forEach((e, i) => {
    for (let j = 1; j < e.p.length; j++) {
      const ax = (e.p[j - 1][1] - ll.lng) * k, ay = (e.p[j - 1][0] - ll.lat) * 110574, bx = (e.p[j][1] - ll.lng) * k - ax, by = (e.p[j][0] - ll.lat) * 110574 - ay;
      const f = Math.min(1, Math.max(0, -(ax * bx + ay * by) / ((bx * bx + by * by) || 1))), m = Math.hypot(ax + f * bx, ay + f * by);
      if (m < best.m) Object.assign(best, { m, edge: i, d: e.along[j - 1] + f * (e.along[j] - e.along[j - 1]) });
    }
  });
  return best;
}
const cost = (e, from, to) => Math.abs(to - from) * ((to > from ? e.one : e.two) ? 1 : AGAINST);

function between(A, B) {                   // shortest way from A to B: [{ edge, from, to }]
  const E = net.edges, a = E[A.edge], b = E[B.edge], goal = pointOn(b, B.d), N = net.links.length;
  let best = A.edge === B.edge ? cost(a, A.d, B.d) : Infinity, last = null;
  const dist = new Float64Array(N).fill(Infinity), via = new Int32Array(N).fill(-1), from = new Int32Array(N).fill(-1), done = new Uint8Array(N), heap = [];
  const push = (n, c) => { heap.push([c + meters(net.spot[n], goal), n]); let i = heap.length - 1; while (i) { const u = (i - 1) >> 1; if (heap[u][0] <= heap[i][0]) break; [heap[u], heap[i]] = [heap[i], heap[u]]; i = u; } };
  const pop = () => { const top = heap[0], x = heap.pop(); if (heap.length) { heap[0] = x; for (let i = 0; ;) { let c = 2 * i + 1; if (c >= heap.length) break; if (c + 1 < heap.length && heap[c + 1][0] < heap[c][0]) c++; if (heap[i][0] <= heap[c][0]) break; [heap[i], heap[c]] = [heap[c], heap[i]]; i = c; } } return top; };
  for (const [n, to] of [[a.a, 0], [a.b, a.len]]) { const c = cost(a, A.d, to); if (c < dist[n]) { dist[n] = c; from[n] = to ? -3 : -2; push(n, c); } }
  while (heap.length) {
    const [f, n] = pop();
    if (f >= best) break;
    if (done[n]) continue;
    done[n] = 1;
    for (const [m, s] of [[b.a, 0], [b.b, b.len]]) if (m === n && dist[n] + cost(b, s, B.d) < best) { best = dist[n] + cost(b, s, B.d); last = [n, s]; }
    for (const i of net.links[n]) {
      const e = E[i];
      for (const [x, y, s, t] of [[e.a, e.b, 0, e.len], [e.b, e.a, e.len, 0]]) {
        if (x !== n || done[y]) continue;
        const c = dist[n] + cost(e, s, t);
        if (c < dist[y]) { dist[y] = c; via[y] = i; from[y] = n; push(y, c); }
      }
    }
  }
  if (best === Infinity) return null;
  if (!last) return [{ edge: A.edge, from: A.d, to: B.d }];
  const out = [{ edge: B.edge, from: last[1], to: B.d }];
  let n = last[0];
  while (from[n] >= 0) { const e = E[via[n]], up = e.b === n && e.a === from[n]; out.push({ edge: via[n], from: up ? 0 : e.len, to: up ? e.len : 0 }); n = from[n]; }
  out.push({ edge: A.edge, from: A.d, to: from[n] === -3 ? a.len : 0 });
  return out.reverse().filter(s => s.from !== s.to);
}
function pointOn(e, d) {
  let j = 1; while (j < e.p.length - 1 && e.along[j] < d) j++;
  const p = e.p[j - 1], q = e.p[j], f = (d - e.along[j - 1]) / ((e.along[j] - e.along[j - 1]) || 1);
  return [p[0] + (q[0] - p[0]) * f, p[1] + (q[1] - p[1]) * f, p[2] == null ? null : p[2] + (q[2] - p[2]) * f];
}
function walk(s) {
  const e = net.edges[s.edge], up = s.to > s.from, lo = Math.min(s.from, s.to), hi = Math.max(s.from, s.to);
  const p = [pointOn(e, lo), ...e.p.filter((_, i) => e.along[i] > lo && e.along[i] < hi), pointOn(e, hi)];
  return up ? p : p.reverse();
}

function snap(ll) {
  const s = nearest(ll);
  if (s.m > Math.max(250, 156543 * Math.cos(ll.lat * Math.PI / 180) / 2 ** map.getZoom() * 40)) return null;
  return s;
}
function place(ll) {
  if (!net) return;
  const s = snap(ll);
  if (!s) return tell("There's no ridden road there. Choose a spot closer to a pink line.");
  add(s);
}
function add(s) {
  if (stops.length) { const leg = between(stops[stops.length - 1], s); if (!leg) return tell("These rides don't have a road joining those two places. Try another spot."); legs.push(leg); }
  stops.push(s); redraw();
}
function redraw() {
  for (const s of stops) if (s.pin) s.pin.remove();
  stops.forEach((s, i) => {
    const q = pointOn(net.edges[s.edge], s.d);
    s.pin = L.marker([q[0], q[1]], { draggable: true, title: "Point " + (i + 1) + ". Drag to move it.", icon: L.divIcon({ className: "", html: `<div class="stop">${i + 1}</div>`, iconSize: [26, 26] }) }).addTo(map);
    s.pin.on("dragend", e => {
      const n = snap(e.target.getLatLng()), a = n && i ? between(stops[i - 1], n) : [], b = n && i < stops.length - 1 ? between(n, stops[i + 1]) : [];
      if (!n || !a || !b) { redraw(); return tell("That point has to stay on roads joined to the rest of your route."); }
      s.pin.remove(); stops[i] = n; if (i) legs[i - 1] = a; if (i < stops.length - 1) legs[i] = b; redraw();
    });
  });
  const pts = []; let m = 0, against = 0;
  for (const leg of legs) for (const s of leg) {
    const e = net.edges[s.edge]; if (!(s.to > s.from ? e.one : e.two)) against += Math.abs(s.to - s.from);
    for (const q of walk(s)) { const p = pts[pts.length - 1]; if (p) { const d = meters(p, q); if (d < .5) continue; m += d; } pts.push([q[0], q[1], q[2], m, 0]); }
  }
  path = pts.length > 1 ? { name: "New route", points: pts, against } : null; part = [0, 1];
  $("#undo").disabled = $("#clear").disabled = !stops.length; $("#back").disabled = stops.length < 2;
  tell(!stops.length ? "Tap a pink road to choose where you'll start." : stops.length === 1 ? "Now tap where you want to go. Your route will follow roads from these rides." : "Tap to keep going, or drag a point to change your route.");
  show();
}
$("#undo").onclick = () => { const s = stops.pop(); if (s && s.pin) s.pin.remove(); legs.length = Math.max(0, stops.length - 1); redraw(); };
$("#clear").onclick = () => { for (const s of stops) s.pin.remove(); stops = []; legs = []; redraw(); };
$("#back").onclick = () => add({ edge: stops[0].edge, d: stops[0].d });

/* ---------- page ---------- */
async function open(t) {
  const was = tab; side = t; tab = t === "plan" ? "plan" : "rides";
  for (const b of document.querySelectorAll(".which button")) b.setAttribute("aria-pressed", String(b.dataset.tab === t));
  $("#rides-tab").hidden = t !== "rides"; $("#plan-tab").hidden = t !== "plan"; $("#talk-tab").hidden = t !== "talk"; $("#sent").hidden = true; $("#map").classList.toggle("planning", t === "plan");
  if (tab === "rides" && was === "rides") return talk();      // the map and the chosen ride stay as they are
  if (t === "plan") {
    chosen = null; turn++; path = null; rides.all.remove(); show();
    if (!net) try { await loadRoads(); } catch { net = null; return tell("The roads didn't load. Check your connection, then open this again."); }
    if (tab !== "plan") return;
    web.addTo(map).bringToBack(); redraw();
  } else {
    if (web) web.remove(); for (const s of stops) if (s.pin) s.pin.remove();
    rides.all.addTo(map).bringToBack(); hash();
  }
}
function hash() { const m = location.hash.match(/^#ride-(\d+)$/), n = m ? +m[1] - 1 : null; pick(n != null && data.rides[n] ? n : null); }
for (const b of document.querySelectorAll(".which button")) b.onclick = () => { if (b.dataset.tab === "plan") history.replaceState(null, "", location.pathname + location.search); open(b.dataset.tab); };
$("#order select").onchange = list;
function words() {
  const time = data.rides.every(r => (r.stats || {}).speed) ? data.rides.reduce((s, r) => s + r.stats.speed.time, 0) : 0;
  $("#sum").textContent = num(data.rides.length) + (data.rides.length === 1 ? " ride, " : " rides, ") + (metric ? num(data.dist / 1000) + " km" : num(data.dist / 1609.344) + " mi") + (time > 3600 ? " and " + num(time / 3600) + " hours of riding" : " in total");
  $("#units").textContent = metric ? "Use miles" : "Use kilometers";
}
$("#units").onclick = () => { metric = !metric; try { localStorage.setItem("units", metric ? "km" : "mi"); } catch {} words(); list(); if (path) show(); };
addEventListener("hashchange", () => { if (tab === "rides") hash(); else if (/^#ride-/.test(location.hash)) open("rides"); });
let wait; addEventListener("resize", () => { clearTimeout(wait); wait = setTimeout(() => { if (map) { map.invalidateSize({ animate: false }); if (path) { profile(); stats(); } } }, 150); });
(async () => {
  try { data = await get("index.json"); } catch { $("#gone").hidden = false; return; }
  $("#app").hidden = false; $("#draft").hidden = !draft; $("h1:not(#gone h1)").textContent = data.title; document.title = data.title; $("#gaps").hidden = !data.gaps; $("#print-all").hidden = !data.prints; $("#about").hidden = !data.about; $("#about").textContent = data.about || "";
  $("#fly-all").textContent = data.rides.length > 1 ? "Ride along from the start" : "Ride along";
  $('#order option[value="fast"]').hidden = !data.rides.some((_, n) => quick(n));
  words(); list(); drawMap(); hash(); loadTalk();
})();
