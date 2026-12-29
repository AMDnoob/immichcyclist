// Ride along: a flight over the real landscape, following a ride and stopping at its photos and clips.
// Heights come from Mapterhorn and the ground from Sentinel-2 satellite pictures. Without WebGL, the photos still play.
let box = null, stopAll = null;

export function close() { if (stopAll) stopAll(); if (box) { const b = box; box = null; b.remove(); } }

const meters = (a, b) => Math.hypot((a[0] - b[0]) * 110574, (a[1] - b[1]) * 111320 * Math.cos((a[0] + b[0]) * Math.PI / 360));
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));

// Which photos to stop at. Everything with a caption, then clips and photos spread evenly along the way.
function choose(shots, end) {
  const n = clamp(Math.round(end / 4500), 6, 22), bins = Array.from({ length: n }, () => []), out = new Set(shots.filter(s => s.caption));
  for (const s of shots) bins[Math.min(n - 1, Math.floor(s.d / end * n))].push(s);
  let films = [...out].filter(s => s.film).length;
  for (const b of bins) {
    if (!b.length || b.some(s => out.has(s))) continue;
    const film = films < 9 && b.find(s => s.film);
    if (film) films++;
    out.add(film || b.filter(s => !s.film)[b.filter(s => !s.film).length >> 1] || b[0]);
  }
  return [...out].sort((a, b) => a.d - b.d);
}

/* ride: { name, story, points: [[lat, lon, altitude or null, meters, piece]], shots: [{ src, small, film, d, lat, lon, w, h, caption, facts }] }
   tools: { el, far, high, say(d) -> text, places: promise of [[name, kind, lat, lon, meters along, meters away, height]], next: { name, go } or null } */
const VIEWS = { behind: { text: "Behind the rider", pitch: 70, out: 0, pad: .28 }, high: { text: "From higher up", pitch: 50, out: 1.5, pad: .14 }, above: { text: "Straight down, north up", pitch: 0, out: 1.2, pad: 0, north: true } };
let liked = {}; try { liked = JSON.parse(localStorage.getItem("along") || "{}"); } catch {}
const like = (k, v) => { liked[k] = v; try { localStorage.setItem("along", JSON.stringify(liked)); } catch {} };
const TOWN = ["city", "town", "suburb", "village"];

export async function open(ride, tools) {
  close();
  const { el, far, high } = tools, P = ride.points, end = P[P.length - 1][3], stops = choose(ride.shots, end), still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const NS = "http://www.w3.org/2000/svg", svg = (tag, a) => { const e = document.createElementNS(NS, tag); for (const k in a) e.setAttribute(k, a[k]); return e; };
  let names = [], view = VIEWS[liked.view] ? liked.view : "behind", cam = null, tiny = null, wide = true, arrow = null, been = null, riding = false, landing = false, settling = 0;
  let map = null, ML = null, here = null, gone = false, d = 0, turn = null, spot = null, playing = false, speed = 1, on = null, shown = 0, seen = -1, sound = true, last = 0, drawn = 0, frame = 0;

  const at = m => {
    let a = 0, b = P.length - 1;
    while (b - a > 1) { const k = (a + b) >> 1; if (P[k][3] <= m) a = k; else b = k; }
    const p = P[a], q = P[b], f = clamp((m - p[3]) / ((q[3] - p[3]) || 1), 0, 1);
    return p[4] !== q[4] ? (f < 1 ? p : q) : [p[0] + (q[0] - p[0]) * f, p[1] + (q[1] - p[1]) * f, p[2] == null || q[2] == null ? null : p[2] + (q[2] - p[2]) * f, m, p[4]];
  };

  // ---- the page
  const button = (text, act, className = "") => el("button", { type: "button", textContent: text, className, onclick: act });
  const ground = el("div", { id: "along-map" }), card = el("div", { className: "card first" }), stage = el("div", { className: "shot", hidden: true }), said = el("p", { className: "said" }), near = el("p", { className: "near" }), line = svg("svg", { "aria-hidden": "true" });
  const go = button("Pause", () => play(!playing)), pace = button("Faster", () => { speed = speed === 1 ? 2 : 1; pace.textContent = speed === 1 ? "Faster" : "Normal speed"; }, "pace");
  const mute = button("Sound off", () => { sound = !sound; mute.textContent = sound ? "Sound off" : "Sound on"; const v = stage.querySelector("video"); if (v) v.muted = !sound; });
  mute.hidden = !stops.some(s => s.film);
  const track = el("div", { className: "track", tabIndex: 0 }, line), hud = el("div", { className: "hud", hidden: true }, el("div", { className: "row" }, el("div", { className: "words" }, near, said), el("span", { className: "acts" }, button("Back", () => hop(-1)), go, button("Next photo", () => hop(1)), pace, mute)), track);
  // Where you are: a small map with north at the top, a compass, and how to look at the ride
  const small = el("button", { type: "button", className: "small" }), needle = svg("svg", { viewBox: "0 0 44 44", class: "compass", role: "img", "aria-label": "Compass" }), turner = svg("g", {});
  turner.append(svg("path", { d: "M22 6 27 22H17Z", fill: "#d6006c" }), svg("path", { d: "M22 38 27 22H17Z", fill: "#8fa5b3" })); needle.append(svg("circle", { cx: 22, cy: 22, r: 21, fill: "#fff" }), turner);
  const north = svg("text", { x: 22, y: 9.5, "text-anchor": "middle", class: "n" }); north.textContent = "N"; turner.append(north);
  const from = el("select", { onchange: () => { view = from.value; like("view", view); settle(); } }, ...Object.entries(VIEWS).map(([k, v]) => el("option", { value: k, textContent: v.text }))); from.value = view; from.setAttribute("aria-label", "View");
  const flip = (text, key, act) => { const b = button(text, () => { like(key, liked[key] === false); b.setAttribute("aria-pressed", String(liked[key] !== false)); act(); }); b.setAttribute("aria-pressed", String(liked[key] !== false)); return b; };
  const showMap = flip("Map", "map", () => { small.hidden = liked.map === false; sketch(); }), showNames = flip("Names", "names", () => label());
  small.hidden = liked.map === false; showNames.hidden = true;
  const where = el("div", { className: "where" }, el("div", { className: "sheet" }, small, needle), el("div", { className: "acts" }, from, showMap, showNames));
  const credit = el("p", { className: "credit" }, "Heights ", el("a", { href: "https://mapterhorn.com/attribution", target: "_blank", rel: "noopener", textContent: "© Mapterhorn" }), ". Ground ", el("a", { href: "https://cloudless.eox.at", target: "_blank", rel: "noopener", textContent: "EOxCloudless" }), " by ", el("a", { href: "https://eox.at", target: "_blank", rel: "noopener", textContent: "EOX" }), " (contains modified Copernicus Sentinel data 2024). Small map and names ", el("a", { href: "https://www.openstreetmap.org/copyright", target: "_blank", rel: "noopener", textContent: "© OpenStreetMap contributors" }));
  box = el("dialog", { id: "along" }, ground, el("div", { className: "shade" }), where, stage, card, hud, credit, button("Close", close, "shut"));
  box.setAttribute("aria-label", "Ride along: " + ride.name);
  track.setAttribute("role", "slider"); track.setAttribute("aria-label", "Place in the ride"); track.setAttribute("aria-valuemin", 0); track.setAttribute("aria-valuemax", 100);
  const mine = box, grown = new ResizeObserver(() => mine.style.setProperty("--hud", hud.offsetHeight + (innerWidth <= 800 ? 58 : 44) + "px")); grown.observe(hud);
  box.addEventListener("close", () => { if (box === mine) close(); });
  document.body.append(box); box.showModal();
  stopAll = () => { gone = true; stopAll = null; cancelAnimationFrame(frame); grown.disconnect(); removeEventListener("resize", profile); document.removeEventListener("visibilitychange", hide); if (tiny) tiny.remove(); if (map) map.remove(); };
  const hide = () => { if (document.hidden) play(false); };
  document.addEventListener("visibilitychange", hide); addEventListener("resize", profile);

  // ---- the start
  const words = t => (t || "").split(/\n\n+/).filter(Boolean).map(x => el("p", {}, ...x.split("\n").flatMap((l, i) => i ? [el("br"), l] : [l])));
  const begin = button("Start riding", () => { card.hidden = true; land(); }, "main-button");
  begin.disabled = true;
  const climb = P.some(p => p[2] != null) ? ", highest point " + high(P.reduce((h, p) => Math.max(h, p[2] ?? -1e9), -1e9)) : "";
  card.append(el("h2", { textContent: ride.name }), el("p", { className: "quiet", textContent: far(end) + climb + (stops.length ? ", " + stops.length + (stops.length === 1 ? " stop" : " stops") + " for photos" + (stops.some(s => s.film) ? " and clips" : "") : "") }), ...words(ride.story), el("div", { className: "acts" }, begin));
  begin.textContent = "Getting the landscape ready";

  // ---- the landscape
  const middle = at(0), v = end / clamp(end / 1000 * .6, 35, 120);              // meters of road for each second
  const zoom = clamp(Math.log2(78271 * Math.cos(middle[0] * Math.PI / 180) / (v * .0085)), 11.4, 14.6);
  const heading = m => { const a = at(Math.max(0, m - v * .8)), b = at(Math.min(end, m + v * 2.2)), k = Math.cos(a[0] * Math.PI / 180); return Math.atan2((b[1] - a[1]) * k, b[0] - a[0]) * 180 / Math.PI; };
  const shape = to => { const out = [], put = p => { const l = out[out.length - 1]; if (!l || l.piece !== p[4]) { const n = [[p[1], p[0]]]; n.piece = p[4]; out.push(n); } else l.push([p[1], p[0]]); }; for (const p of P) { if (p[3] > to) break; put(p); } if (to < end) put(at(to)); return { type: "Feature", properties: {}, geometry: { type: "MultiLineString", coordinates: out.filter(l => l.length > 1) } }; };
  drawSmall();
  Promise.resolve(tools.places).then(list => { if (gone || !Array.isArray(list)) return; names = list.map(([name, kind, lat, lon, d, away, ele]) => ({ name, kind, lat, lon, d, away, ele })); showNames.hidden = !names.length || !map; label(); if (!hud.hidden) profile(); }).catch(() => {});
  try {
    if (!document.querySelector("#maplibre-css")) document.head.append(el("link", { id: "maplibre-css", rel: "stylesheet", href: "/maplibre/maplibre-gl.css" }));
    ML = await import("/maplibre/maplibre-gl.mjs");
    if (gone) return;
    ML.setWorkerUrl(new URL("/maplibre/maplibre-gl-worker.mjs", location.href).href);
    map = new ML.Map({ container: ground, interactive: false, attributionControl: false, pixelRatio: Math.min(devicePixelRatio || 1, 1.5), fadeDuration: 150, maxPitch: 75, ...whole(), pitch: 0, bearing: 0,
      style: { version: 8, sources: {
        ground: { type: "raster", tiles: ["https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-2024_3857/default/g/{z}/{y}/{x}.jpg"], tileSize: 256, maxzoom: 14 },
        heights: { type: "raster-dem", tiles: ["https://tiles.mapterhorn.com/{z}/{x}/{y}.webp"], tileSize: 512, maxzoom: 12, encoding: "terrarium" },
        way: { type: "geojson", data: shape(end) }, done: { type: "geojson", data: shape(0) } },
      layers: [{ id: "back", type: "background", paint: { "background-color": "#31485a" } }, { id: "ground", type: "raster", source: "ground", paint: { "raster-brightness-min": .06, "raster-saturation": .15 } },
        { id: "way-edge", type: "line", source: "way", layout: { "line-join": "round", "line-cap": "round" }, paint: { "line-color": "#14304a", "line-width": 7, "line-opacity": .55 } },
        { id: "way", type: "line", source: "way", layout: { "line-join": "round", "line-cap": "round" }, paint: { "line-color": "#ffffff", "line-width": 3.5, "line-opacity": .9 } },
        { id: "done", type: "line", source: "done", layout: { "line-join": "round", "line-cap": "round" }, paint: { "line-color": "#a80055", "line-width": 5 } }],
      terrain: { source: "heights", exaggeration: 1.2 },
      sky: { "sky-color": "#6ea3d0", "horizon-color": "#dbe7ee", "fog-color": "#dbe7ee", "sky-horizon-blend": .7, "horizon-fog-blend": .6, "fog-ground-blend": .75 } } });
    showNames.hidden = !names.length; label();
    map.on("error", () => {});                                                  // a missing tile is no reason to stop
    here = new ML.Marker({ element: el("div", { className: "rider" }) }).setLngLat([middle[1], middle[0]]).addTo(map);
    for (const s of stops) { const p = s.lat == null ? at(s.d) : [s.lat, s.lon], q = at(s.d), near = meters(p, q) < 400 ? p : q, e = el("button", { type: "button", className: "post", tabIndex: -1 }, el("img", { src: s.small, alt: "" })); e.hidden = true; e.onclick = () => { d = s.d; seen = stops.indexOf(s) - 1; meet(); }; s.post = new ML.Marker({ element: e, anchor: "bottom" }).setLngLat([near[1], near[0]]).addTo(map); }
    await Promise.race([new Promise(r => map.once("idle", r)), new Promise(r => setTimeout(r, 9000))]);
  } catch { if (map) { try { map.remove(); } catch {} } map = null; ground.classList.add("none"); }
  if (gone) return;
  begin.disabled = false; begin.textContent = stops.length || map ? "Start riding" : "Start"; begin.focus();
  label(); sketch();

  // The whole ride from above, with room for the words in the middle
  function whole() {
    let s = 90, n = -90, w = 180, e = -180; for (const p of P) { s = Math.min(s, p[0]); n = Math.max(n, p[0]); w = Math.min(w, p[1]); e = Math.max(e, p[1]); }
    const big = innerWidth > 1000;          // beside the words on a big screen, above them on a small one
    return { bounds: [[w, s], [e, n]], fitBoundsOptions: { padding: big ? { left: 300, right: 660, top: 70, bottom: 70 } : { left: 40, right: 40, top: innerHeight > 600 ? 190 : 30, bottom: Math.round(innerHeight * .48) }, maxZoom: 13 } };
  }
  function land() {                        // from the view of the whole ride down to where it starts
    const down = () => { if (gone || !landing) return; landing = false; riding = true; hud.hidden = false; profile(); look(0, true); play(true); go.focus(); };
    landing = true; label();
    if (!map || still) return down();
    const V = VIEWS[view]; d = 0;
    map.once("moveend", down);
    map.flyTo({ center: [middle[1], middle[0]], zoom: zoom - V.out, pitch: V.pitch, bearing: V.north ? 0 : heading(0), padding: { top: Math.round(innerHeight * V.pad), bottom: 0, left: 0, right: 0 }, duration: 4200, essential: true });
    setTimeout(down, 6000);                                                     // in case the browser never says it's there
  }

  // ---- the small map
  function drawSmall() {
    small.onclick = () => { wide = !wide; sketch(true); };
    if (!window.L) { small.remove(); showMap.remove(); return; }
    const lines = [], L = window.L; let l; for (const p of P) { if (!l || l.piece !== p[4]) { l = []; l.piece = p[4]; lines.push(l); } l.push([p[0], p[1]]); }
    tiny = L.map(small, { zoomControl: false, attributionControl: false, dragging: false, scrollWheelZoom: false, doubleClickZoom: false, boxZoom: false, keyboard: false, touchZoom: false, zoomSnap: .25, fadeAnimation: false, zoomAnimation: false, preferCanvas: true });
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19 }).addTo(tiny);
    tiny.setView([P[0][0], P[0][1]], 10);
    tiny.route = L.polyline(lines, { color: "#14304a", weight: 3, opacity: .75, interactive: false }).addTo(tiny);
    been = L.polyline([], { color: "#d6006c", weight: 4, interactive: false }).addTo(tiny);
    arrow = L.marker([P[0][0], P[0][1]], { interactive: false, keyboard: false, icon: L.divIcon({ className: "", iconSize: [22, 22], html: '<svg viewBox="0 0 22 22" width="22" height="22"><path d="M11 1.5 18.5 19 11 15 3.5 19Z" fill="#d6006c" stroke="#fff" stroke-width="2" stroke-linejoin="round"/></svg>' }) }).addTo(tiny);
    sketch(true);
  }
  function sketch(fit) {                   // puts the small map where the ride is
    if (!tiny || small.hidden) return;
    const p = at(d);
    small.setAttribute("aria-label", wide ? "Map of the whole ride. Press to come closer." : "Map around you. Press to see the whole ride.");
    if (small.clientWidth !== tiny.width_) { tiny.width_ = small.clientWidth; tiny.invalidateSize({ animate: false }); fit = true; }
    if (wide) { if (fit) tiny.fitBounds(tiny.route.getBounds(), { padding: [14, 14], animate: false, maxZoom: 14 }); }
    else if (fit || !tiny.getBounds().pad(-.25).contains([p[0], p[1]])) tiny.setView([p[0], p[1]], clamp(Math.round(zoom) - 1, 11, 13), { animate: false });
    arrow.setLatLng([p[0], p[1]]); arrow.getElement().firstChild.style.transform = `rotate(${heading(d)}deg)`;
    been.setLatLngs(shape(d).geometry.coordinates.map(l => l.map(q => [q[1], q[0]])));
  }

  // ---- names in the landscape: a few at a time, the ones you're coming to
  function label() {
    if (!map || !ML) return;
    const on_ = liked.names !== false, rank = n => (n.kind === "city" ? 0 : n.kind === "pass" ? 1 : n.kind === "town" ? 2 : n.kind === "peak" ? 3 : 4);
    const now = new Set(!on_ || landing ? [] : riding ? names.filter(n => n.d > d - v * 2 && n.d < d + v * 30).sort((a, b) => a.d - b.d).slice(0, innerWidth < 800 ? 4 : 7) : [...names].sort((a, b) => rank(a) - rank(b)).reduce((out, n) => out.length < (innerWidth < 800 ? 4 : 7) && out.every(m => Math.abs(m.d - n.d) > end / 11) ? [...out, n] : out, []));
    for (const n of names) {
      if (now.has(n) && !n.pin) n.pin = new ML.Marker({ element: el("div", { className: "name " + n.kind }, el("span", { textContent: n.name + (n.ele && !TOWN.includes(n.kind) ? ", " + high(n.ele) : "") })), anchor: "bottom", opacityWhenCovered: .35 }).setLngLat([n.lon, n.lat]).addTo(map);
      else if (!now.has(n) && n.pin) { n.pin.remove(); n.pin = null; }
    }
  }
  function around() {                      // the same in words
    const top = names.find(n => n.kind === "pass" && Math.abs(n.d - d) < 250); if (top) return "At " + top.name;
    const town = names.filter(n => TOWN.includes(n.kind) && Math.abs(n.d - d) + n.away < 6000).sort((a, b) => Math.abs(a.d - d) + a.away - Math.abs(b.d - d) - b.away)[0];
    const next = names.find(n => n.kind === "pass" && n.d > d && n.d - d < 30000);
    return [town ? "Near " + town.name : "", next ? next.name + (town ? " " : " is ") + "in " + far(next.d - d) : ""].filter(Boolean).join(", ");
  }
  function settle() {                      // finishes a change of view while the ride stands still
    if (landing || !riding) return;
    if (still) return look(0, true);
    const until = performance.now() + 1800; let was = performance.now(); const mine = ++settling;
    const step = now => { if (gone || playing || mine !== settling) return; if (now > until) return look(0, true); look(Math.min(.1, (now - was) / 1000)); was = now; requestAnimationFrame(step); };
    requestAnimationFrame(step);
  }

  function look(dt, now) {                 // moves the camera to where the ride is
    const V = VIEWS[view], p = at(d), to = V.north ? 0 : heading(d);
    if (landing) return;
    if (!spot || now) { spot = [p[0], p[1]]; turn = to; }
    if (!cam || now) cam = { pitch: V.pitch, out: V.out, pad: V.pad };
    const slow = 1 - Math.exp(-dt * 2.6); for (const k in cam) cam[k] += (V[k] - cam[k]) * slow;
    const near = 1 - Math.exp(-dt * 3.2), ease = 1 - Math.exp(-dt * .9);
    spot = [spot[0] + (p[0] - spot[0]) * near, spot[1] + (p[1] - spot[1]) * near];
    turn += (((to - turn) % 360 + 540) % 360 - 180) * (V.north ? slow : ease) + (on && !V.north ? dt * 2.5 : 0);
    turner.setAttribute("transform", `rotate(${(-turn).toFixed(1)} 22 22)`);
    const due = performance.now() - drawn > 110 || now;
    if (due) sketch();
    if (!map) { if (due) drawn = performance.now(); return; }
    here.setLngLat([p[1], p[0]]);
    stops.forEach((s, i) => { if (s.post) s.post.getElement().hidden = i > seen + 5 || i < seen - 1; });    // the next few, so they don't pile up
    map.jumpTo({ center: [spot[1], spot[0]], bearing: turn, pitch: cam.pitch, zoom: zoom - cam.out, padding: { top: Math.round(innerHeight * cam.pad), bottom: 0, left: 0, right: 0 } });
    if (due) { drawn = performance.now(); label(); const s = map.getSource("done"); if (s) s.setData(shape(d)); }
  }

  // ---- riding
  function play(yes) {
    playing = yes; go.textContent = yes ? "Pause" : "Ride on"; last = performance.now();
    const v = stage.querySelector("video"); if (v) yes ? v.play().catch(() => {}) : v.pause();
    cancelAnimationFrame(frame); if (yes) frame = requestAnimationFrame(tick);
  }
  function tick(now) {
    if (gone || !playing) return;
    const dt = Math.min(.25, (now - last) / 1000); last = now;
    if (on) { if (!on.film) { shown -= dt * speed; if (shown <= 0) leave(); } }
    else {
      const next = stops[seen + 1], before = stops[seen], ahead = next ? next.d - d : 1e9, behind = before ? d - before.d : d, soft = clamp(.22 + Math.min(ahead, behind) / (v * 1.5), .22, 1);
      d = still && next ? next.d : Math.min(end, d + v * dt * speed * soft);
      if (next && d >= next.d - 1) { d = Math.max(d, next.d); meet(); }
      else if (d >= end) { look(dt); tell(); return finish(); }
    }
    look(dt, still && !on); tell();
    frame = requestAnimationFrame(tick);
  }
  function tell() {
    const p = at(d);
    const w = Math.min(120, end / 4), a = at(Math.max(0, d - w)), b = at(Math.min(end, d + w)), g = a[2] == null || b[2] == null || a[4] !== b[4] ? 0 : Math.round((b[2] - a[2]) / ((b[3] - a[3]) || 1) * 100);
    near.textContent = around(); near.hidden = !near.textContent;
    said.textContent = [far(d).replace(/ \D+$/, "") + " of " + far(end), p[2] == null ? "" : "at " + high(p[2]), g > 1 ? "climbing " + g + "%" : g < -1 ? "descending " + -g + "%" : "", tools.say ? tools.say(d) : ""].filter(Boolean).join(", ");
    const x = d / end * 100; line.style.setProperty("--at", x + "%"); track.style.setProperty("--at", x + "%"); track.setAttribute("aria-valuenow", Math.round(x)); track.setAttribute("aria-valuetext", [near.textContent, said.textContent].filter(Boolean).join(". "));
  }
  function meet() {                        // shows the next photo or clip
    leave(true); on = stops[++seen]; if (!on) return;
    if (on.post) on.post.getElement().classList.add("met");
    const pic = on.film ? el("video", { src: on.film, poster: on.src, playsInline: true, muted: !sound }) : el("img", { src: on.src, alt: on.caption || "Photo " + far(on.d) + " into the ride" });
    if (on.w) { pic.width = on.w; pic.height = on.h; }
    const mine = on, over = () => { if (on === mine) leave(); };
    if (on.film) { pic.onended = over; pic.onerror = over; pic.onloadedmetadata = () => { if (!pic.videoWidth) over(); }; pic.play().catch(() => { pic.muted = true; pic.play().catch(over); }); } else pic.onerror = over;
    stage.replaceChildren(el("figure", {}, pic, el("figcaption", {}, on.caption ? el("strong", { textContent: on.caption }) : "", el("span", { textContent: on.facts || "" }))));
    stage.hidden = false; shown = still ? 6 : 4.2 + Math.min(8, (on.caption || "").length * .055);
    const after = stops[seen + 1]; if (after) new Image().src = after.src;
    tell(); if (!playing) look(0, true);
  }
  function leave(quick) { if (!on) return; const v = stage.querySelector("video"); if (v) { v.onended = v.onerror = null; v.pause(); } on = null; stage.hidden = true; if (!quick) last = performance.now(); }
  function hop(by) {
    riding = true; landing = false; card.hidden = true; hud.hidden = false;
    if (by > 0) { if (!stops[seen + 1]) { d = end; leave(true); look(0, true); tell(); return finish(); } d = stops[seen + 1].d; }
    else { const k = Math.max(-1, seen - (on ? 2 : 1)); if (!stops[k + 1]) return; seen = k; d = stops[k + 1].d; }
    look(0, true); meet();
  }
  function seek(m) { leave(true); d = clamp(m, 0, end); seen = stops.filter(s => s.d < d).length - 1; card.hidden = true; look(0, true); tell(); }
  function finish() {
    play(false); leave(true); hud.hidden = true; card.classList.remove("first");
    const again = button("Ride it again", () => { d = 0; seen = -1; for (const s of stops) if (s.post) s.post.getElement().classList.remove("met"); card.hidden = true; hud.hidden = false; look(0, true); play(true); go.focus(); }, tools.next ? "" : "main-button");
    card.replaceChildren(el("h2", { textContent: "That's the whole ride" }), el("p", { textContent: far(end) + climb + "." }), el("div", { className: "acts" }, tools.next ? button("Next: " + tools.next.name, tools.next.go, "main-button") : "", again, button("Close", close)));
    card.hidden = false; card.querySelector(".main-button").focus();
  }

  // ---- the profile, for finding your place
  function profile() {
    const W = track.clientWidth, H = track.clientHeight; if (!W) return;
    line.replaceChildren(); let lo = Infinity, hi = -Infinity; const flat = P[0][2] == null;
    for (const p of P) { lo = Math.min(lo, p[2]); hi = Math.max(hi, p[2]); }
    const Y = a => flat ? H * .6 : H - 6 - (a - lo) / Math.max(hi - lo, 80) * (H - 16), n = Math.max(2, Math.floor(W / 3)); let path = `M0 ${H}`;
    for (let i = 0; i <= n; i++) path += `L${(i / n * W).toFixed(1)} ${Y(at(end * i / n)[2]).toFixed(1)}`;
    line.append(svg("path", { d: path + `L${W} ${H}Z`, class: "all" }), svg("path", { d: path + `L${W} ${H}Z`, class: "been" }));
    for (const s of stops) line.append(svg("circle", { cx: s.d / end * W, cy: Y(at(s.d)[2]), r: 3.2 }));
    let last_ = -1e9;                        // names of the bigger places over the profile, where there's room
    for (const n of names.filter(n => ["pass", "city", "town"].includes(n.kind))) {
      const x = n.d / end * W, t = svg("text", { x: clamp(x, 0, W), y: -3, "text-anchor": x < 50 ? "start" : x > W - 50 ? "end" : "middle", class: "stop-name" }); t.textContent = n.name;
      const half = n.name.length * 3.4 + 8; if (x - half < last_) continue; last_ = x + half; line.append(t);
    }
    tell();
  }
  track.onclick = e => { const r = track.getBoundingClientRect(); seek((e.clientX - r.left) / r.width * end); };
  mine.addEventListener("keydown", e => {
    if (e.target.closest("button, a") && (e.key === " " || e.key === "Enter")) return;
    if (e.key === " " && !hud.hidden) { e.preventDefault(); play(!playing); }
    else if (e.key === "ArrowRight" && !hud.hidden) { e.preventDefault(); hop(1); } else if (e.key === "ArrowLeft" && !hud.hidden) { e.preventDefault(); hop(-1); }
  });
}
