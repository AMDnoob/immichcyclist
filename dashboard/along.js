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
   tools: { el, far, high, say(d) -> text, next: { name, go } or null } */
export async function open(ride, tools) {
  close();
  const { el, far, high } = tools, P = ride.points, end = P[P.length - 1][3], stops = choose(ride.shots, end), still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const NS = "http://www.w3.org/2000/svg", svg = (tag, a) => { const e = document.createElementNS(NS, tag); for (const k in a) e.setAttribute(k, a[k]); return e; };
  let map = null, ML = null, here = null, gone = false, d = 0, turn = null, spot = null, playing = false, speed = 1, on = null, shown = 0, seen = -1, sound = true, last = 0, drawn = 0, frame = 0;

  const at = m => {
    let a = 0, b = P.length - 1;
    while (b - a > 1) { const k = (a + b) >> 1; if (P[k][3] <= m) a = k; else b = k; }
    const p = P[a], q = P[b], f = clamp((m - p[3]) / ((q[3] - p[3]) || 1), 0, 1);
    return p[4] !== q[4] ? (f < 1 ? p : q) : [p[0] + (q[0] - p[0]) * f, p[1] + (q[1] - p[1]) * f, p[2] == null || q[2] == null ? null : p[2] + (q[2] - p[2]) * f, m, p[4]];
  };

  // ---- the page
  const button = (text, act, className = "") => el("button", { type: "button", textContent: text, className, onclick: act });
  const ground = el("div", { id: "along-map" }), card = el("div", { className: "card" }), stage = el("div", { className: "shot", hidden: true }), said = el("p", { className: "said" }), line = svg("svg", { "aria-hidden": "true" });
  const go = button("Pause", () => play(!playing)), pace = button("Faster", () => { speed = speed === 1 ? 2 : 1; pace.textContent = speed === 1 ? "Faster" : "Normal speed"; }, "pace");
  const mute = button("Sound off", () => { sound = !sound; mute.textContent = sound ? "Sound off" : "Sound on"; const v = stage.querySelector("video"); if (v) v.muted = !sound; });
  mute.hidden = !stops.some(s => s.film);
  const track = el("div", { className: "track", tabIndex: 0 }, line), hud = el("div", { className: "hud", hidden: true }, el("div", { className: "row" }, said, el("span", { className: "acts" }, button("Back", () => hop(-1)), go, button("Next photo", () => hop(1)), pace, mute)), track);
  const credit = el("p", { className: "credit" }, "Heights ", el("a", { href: "https://mapterhorn.com/attribution", target: "_blank", rel: "noopener", textContent: "© Mapterhorn" }), ". Ground ", el("a", { href: "https://cloudless.eox.at", target: "_blank", rel: "noopener", textContent: "EOxCloudless" }), " by ", el("a", { href: "https://eox.at", target: "_blank", rel: "noopener", textContent: "EOX" }), " (contains modified Copernicus Sentinel data 2024)");
  box = el("dialog", { id: "along" }, ground, el("div", { className: "shade" }), stage, card, hud, credit, button("Close", close, "shut"));
  box.setAttribute("aria-label", "Ride along: " + ride.name);
  track.setAttribute("role", "slider"); track.setAttribute("aria-label", "Place in the ride"); track.setAttribute("aria-valuemin", 0); track.setAttribute("aria-valuemax", 100);
  const mine = box;
  box.addEventListener("close", () => { if (box === mine) close(); });
  document.body.append(box); box.showModal();
  stopAll = () => { gone = true; stopAll = null; cancelAnimationFrame(frame); removeEventListener("resize", profile); document.removeEventListener("visibilitychange", hide); if (map) map.remove(); };
  const hide = () => { if (document.hidden) play(false); };
  document.addEventListener("visibilitychange", hide); addEventListener("resize", profile);

  // ---- the start
  const words = t => (t || "").split(/\n\n+/).filter(Boolean).map(x => el("p", {}, ...x.split("\n").flatMap((l, i) => i ? [el("br"), l] : [l])));
  const begin = button("Start riding", () => { card.hidden = true; hud.hidden = false; profile(); play(true); go.focus(); }, "main-button");
  begin.disabled = true;
  const climb = P.some(p => p[2] != null) ? ", highest point " + high(P.reduce((h, p) => Math.max(h, p[2] ?? -1e9), -1e9)) : "";
  card.append(el("h2", { textContent: ride.name }), el("p", { className: "quiet", textContent: far(end) + climb + (stops.length ? ", " + stops.length + (stops.length === 1 ? " stop" : " stops") + " for photos" + (stops.some(s => s.film) ? " and clips" : "") : "") }), ...words(ride.story), el("div", { className: "acts" }, begin));
  begin.textContent = "Getting the landscape ready";

  // ---- the landscape
  const middle = at(0), v = end / clamp(end / 1000 * .6, 35, 120);              // meters of road for each second
  const zoom = clamp(Math.log2(78271 * Math.cos(middle[0] * Math.PI / 180) / (v * .0085)), 11.4, 14.6);
  const heading = m => { const a = at(Math.max(0, m - v * .8)), b = at(Math.min(end, m + v * 2.2)), k = Math.cos(a[0] * Math.PI / 180); return Math.atan2((b[1] - a[1]) * k, b[0] - a[0]) * 180 / Math.PI; };
  const shape = to => { const out = [], put = p => { const l = out[out.length - 1]; if (!l || l.piece !== p[4]) { const n = [[p[1], p[0]]]; n.piece = p[4]; out.push(n); } else l.push([p[1], p[0]]); }; for (const p of P) { if (p[3] > to) break; put(p); } if (to < end) put(at(to)); return { type: "Feature", properties: {}, geometry: { type: "MultiLineString", coordinates: out.filter(l => l.length > 1) } }; };
  try {
    if (!document.querySelector("#maplibre-css")) document.head.append(el("link", { id: "maplibre-css", rel: "stylesheet", href: "/maplibre/maplibre-gl.css" }));
    ML = await import("/maplibre/maplibre-gl.mjs");
    if (gone) return;
    ML.setWorkerUrl(new URL("/maplibre/maplibre-gl-worker.mjs", location.href).href);
    map = new ML.Map({ container: ground, interactive: false, attributionControl: false, pixelRatio: Math.min(devicePixelRatio || 1, 1.5), fadeDuration: 150, maxPitch: 75, center: [middle[1], middle[0]], zoom: zoom - 1.2, pitch: 45, bearing: heading(0),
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
    map.on("error", () => {});                                                  // a missing tile is no reason to stop
    here = new ML.Marker({ element: el("div", { className: "rider" }) }).setLngLat([middle[1], middle[0]]).addTo(map);
    for (const s of stops) { const p = s.lat == null ? at(s.d) : [s.lat, s.lon], q = at(s.d), near = meters(p, q) < 400 ? p : q, e = el("button", { type: "button", className: "post", tabIndex: -1 }, el("img", { src: s.small, alt: "" })); e.onclick = () => { d = s.d; seen = stops.indexOf(s) - 1; meet(); }; s.post = new ML.Marker({ element: e, anchor: "bottom" }).setLngLat([near[1], near[0]]).addTo(map); }
    await Promise.race([new Promise(r => map.once("idle", r)), new Promise(r => setTimeout(r, 9000))]);
  } catch { if (map) { try { map.remove(); } catch {} } map = null; ground.classList.add("none"); }
  if (gone) return;
  begin.disabled = false; begin.textContent = stops.length || map ? "Start riding" : "Start"; begin.focus();
  look(0, true);

  function look(dt, now) {                 // moves the camera to where the ride is
    const p = at(d), to = heading(d);
    if (!spot || now) { spot = [p[0], p[1]]; turn = to; }
    const near = 1 - Math.exp(-dt * 3.2), ease = 1 - Math.exp(-dt * .9);
    spot = [spot[0] + (p[0] - spot[0]) * near, spot[1] + (p[1] - spot[1]) * near];
    turn += (((to - turn) % 360 + 540) % 360 - 180) * ease + (on ? dt * 2.5 : 0);
    if (!map) return;
    here.setLngLat([p[1], p[0]]);
    stops.forEach((s, i) => { if (s.post) s.post.getElement().hidden = i > seen + 5 || i < seen - 1; });    // the next few, so they don't pile up
    map.jumpTo({ center: [spot[1], spot[0]], bearing: turn, pitch: 70, zoom, padding: { top: Math.round(innerHeight * .28), bottom: 0, left: 0, right: 0 } });
    if (performance.now() - drawn > 110) { drawn = performance.now(); const s = map.getSource("done"); if (s) s.setData(shape(d)); }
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
    said.textContent = [far(d) + " in", p[2] == null ? "" : "at " + high(p[2]), tools.say ? tools.say(d) : ""].filter(Boolean).join(", ");
    const x = d / end * 100; line.style.setProperty("--at", x + "%"); track.style.setProperty("--at", x + "%"); track.setAttribute("aria-valuenow", Math.round(x)); track.setAttribute("aria-valuetext", said.textContent);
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
    card.hidden = true; hud.hidden = false;
    if (by > 0) { if (!stops[seen + 1]) { d = end; leave(true); look(0, true); tell(); return finish(); } d = stops[seen + 1].d; }
    else { const k = Math.max(-1, seen - (on ? 2 : 1)); if (!stops[k + 1]) return; seen = k; d = stops[k + 1].d; }
    look(0, true); meet();
  }
  function seek(m) { leave(true); d = clamp(m, 0, end); seen = stops.filter(s => s.d < d).length - 1; card.hidden = true; look(0, true); tell(); }
  function finish() {
    play(false); leave(true); hud.hidden = true;
    const again = button("Ride it again", () => { d = 0; seen = -1; for (const s of stops) if (s.post) s.post.getElement().classList.remove("met"); card.hidden = true; hud.hidden = false; look(0, true); play(true); go.focus(); }, tools.next ? "" : "main-button");
    card.replaceChildren(el("h2", { textContent: "That's the whole ride" }), el("p", { textContent: far(end) + climb + "." }), el("div", { className: "acts" }, tools.next ? button("Next: " + tools.next.name, tools.next.go, "main-button") : "", again, button("Close", close)));
    card.hidden = false; card.querySelector(".main-button").focus();
  }

  // ---- the profile, for finding your place
  function profile() {
    const W = track.clientWidth, H = track.clientHeight; if (!W) return;
    mine.style.setProperty("--hud", hud.offsetHeight + 44 + "px");
    line.replaceChildren(); let lo = Infinity, hi = -Infinity; const flat = P[0][2] == null;
    for (const p of P) { lo = Math.min(lo, p[2]); hi = Math.max(hi, p[2]); }
    const Y = a => flat ? H * .6 : H - 6 - (a - lo) / Math.max(hi - lo, 80) * (H - 16), n = Math.max(2, Math.floor(W / 3)); let path = `M0 ${H}`;
    for (let i = 0; i <= n; i++) path += `L${(i / n * W).toFixed(1)} ${Y(at(end * i / n)[2]).toFixed(1)}`;
    line.append(svg("path", { d: path + `L${W} ${H}Z`, class: "all" }), svg("path", { d: path + `L${W} ${H}Z`, class: "been" }));
    for (const s of stops) line.append(svg("circle", { cx: s.d / end * W, cy: Y(at(s.d)[2]), r: 3.2 }));
    tell();
  }
  track.onclick = e => { const r = track.getBoundingClientRect(); seek((e.clientX - r.left) / r.width * end); };
  mine.addEventListener("keydown", e => {
    if (e.target.closest("button, a") && (e.key === " " || e.key === "Enter")) return;
    if (e.key === " " && !hud.hidden) { e.preventDefault(); play(!playing); }
    else if (e.key === "ArrowRight" && !hud.hidden) { e.preventDefault(); hop(1); } else if (e.key === "ArrowLeft" && !hud.hidden) { e.preventDefault(); hop(-1); }
  });
}
