// The 3D print page: choices on the right, a model you can turn on the left.
import * as THREE from "/three/three.module.js";

let opener_ = null, box = null, scene, camera, renderer, model, tools, subject, latest = 0, wait, turn = { a: -.5, b: .85, far: 330 }, setup = {}, chosen = new Set(), albums = null;
let hung = false, faced = false;           // whether the map hangs, and whether you chose how pictures face
const MOST = 12;                          // picture frames on one print
// Filaments by slot for each kind of print. 5 to 8 are the route and title pieces, 9 the lakes, 10 to 13 the days and 14 to 17 the four tones of printed pictures. Each group has a file of its own.
const glue = { 5: "#e2622a", 6: "#2b2b2b", 7: "#f1eee6", 8: "#b3202a", 9: "#3f86c4", 10: "#e2622a", 11: "#f2b632", 12: "#8a3ffc", 13: "#d6336c", 14: "#2b2b2b", 15: "#6b4a35", 16: "#c3a27c", 17: "#f1eee6" };
// Color themes. bands: the land from low to high. cover: open land, forest, towns and rock, highest peaks. lines: the land and its contour lines.
const THEMES = {
  alpine: { name: "Alpine: olive, dark green and gray", water: "#2f55b8", bands: ["#9a9f45", "#55683a", "#a8acae", "#f4f4f1"], cover: ["#9a9f45", "#4a5b32", "#b4b7b8", "#f4f4f1"], lines: ["#8d9a4a", "#f4f4f1"], route: "#d3262a", steep: "#f2b632", lake: "#2f55b8" },
  classic: { name: "Meadow: green, tan and white", water: "#2f5f8a", bands: ["#5f8f4a", "#c8a877", "#7a5743", "#f1eee6"], cover: ["#c8a877", "#5f8f4a", "#f1eee6", "#ffffff"], lines: ["#5f8f4a", "#f1eee6"], route: "#e2622a", steep: "#b3202a", lake: "#3f86c4" },
  desert: { name: "Desert: sand, clay and rust", water: "#3d8a94", bands: ["#e3c38f", "#c98f57", "#9b5a3a", "#f3e6cf"], cover: ["#dcb57d", "#8c8350", "#b26f48", "#f3e6cf"], lines: ["#d2a068", "#7b432b"], route: "#2b2b2b", steep: "#b3202a", lake: "#3d8a94" },
  winter: { name: "Winter: white, slate and pine", water: "#5d83a3", bands: ["#c3cdd2", "#e3e8ea", "#98a6ae", "#ffffff"], cover: ["#eef1f1", "#35503f", "#a3aeb4", "#ffffff"], lines: ["#eef1f1", "#35506b"], route: "#d3262a", steep: "#f2b632", lake: "#5d83a3" },
  night: { name: "Night: charcoal and gray, bright route", water: "#16191d", bands: ["#3b4046", "#666d74", "#9aa1a7", "#dfe2e4"], cover: ["#6c737a", "#3b4046", "#b9bec2", "#eceeef"], lines: ["#3b4046", "#c9cdd0"], route: "#f2b632", steep: "#e2622a", lake: "#16191d" } };
let mine_ = {}; try { mine_ = JSON.parse(localStorage.getItem("tints-by-theme") || "{}"); } catch {}
// The filaments for a kind of print: {slot: color}, with your own changes to them
function tintsFor(head, theme) {
  const T = THEMES[theme] || THEMES.alpine, C = T[head.look === "cover" ? "cover" : head.look === "lines" ? "lines" : "bands"], bands = head.look === "cover" || head.look === "lines" ? C : head.sea ? [C[0], C[1], C[3]] : C;
  const set = !head.glue ? { 1: "#2f5f8a", 2: "#84a35c", 3: "#e2622a", 4: "#ffffff" } : { ...glue, 5: T.route, 8: T.steep, 9: T.lake, ...Object.fromEntries((head.sea ? [T.water, ...bands] : bands).map((c, k) => [k + 1, c]).filter(([k]) => k < 5)) };
  tintKey = [head.glue ? theme : "plain", head.look, head.sea ? "sea" : "land"].join(" ");
  return { ...set, ...mine_[tintKey] };
}
let tintKey = "", tints = { 1: "#2f5f8a", 2: "#84a35c", 3: "#e2622a", 4: "#ffffff", ...glue }, last = null;
// Things everyone knows the size of, lying beside the map: width, depth, and how round the corners are, in mm
const THINGS = { paper: letter => letter ? ["A sheet of paper", 215.9, 279.4, 0] : ["A sheet of paper (A4)", 210, 297, 0], phone: () => ["A phone", 72, 148, 9], plate: () => ["A dinner plate", 270, 270, 135], wheel: () => ["A road bike wheel", 678, 678, 339] };

export function close() {
  if (!box) return;
  clearTimeout(wait); latest++;
  removeEventListener("resize", draw); removeEventListener("keydown", keys);
  clear(); renderer.dispose(); box.remove(); box = null;
  if (opener_ && opener_.isConnected) opener_.focus();
}

const keys = e => { if (e.key === "Escape") { e.stopImmediatePropagation(); close(); } };

export function open(what, helpers) {
  close();
  opener_ = document.activeElement;
  subject = what; tools = helpers; chosen = new Set(); albums = null; hung = faced = false;
  setup = tools.config || {};
  const { el, num, far, high, day } = tools, r = subject.ride, land = subject.kind === "ride" && !r.type.startsWith("Virtual");
  const canProfile = subject.kind === "ride" && r.points.length > 1 && r.points[0][1] != null;
  const total = subject.kind === "country" ? subject.rides.reduce((a, x) => a + x.dist, 0) : 0;
  const pick = (name, value, text, checked) => el("label", { className: "pick" }, el("input", { type: "radio", name, value, checked }), text);

  const form = el("form", {});
  form.append(el("div", { className: "row" }, el("h2", { textContent: "Make a 3D print" }), el("button", { type: "button", className: "link", textContent: "Close", onclick: close })));
  // An empty box means "work it out": the preview fills in what that comes to
  const size = (name, text, min, max, value, hint = "") => el("label", { className: "mm" }, el("span", { textContent: text }),
    el("span", {}, el("input", { type: "number", name, min, max, step: "any", inputMode: "decimal", value: value ?? "", placeholder: hint }), " mm"));
  const group = (className, ...parts) => el("div", { className }, ...parts);
  if (subject.kind === "ride") {
    const f = el("fieldset", {}, el("legend", { textContent: "What to print" }));
    if (land) f.append(pick("style", "land", "The landscape, with the route on it", true));
    if (canProfile) f.append(pick("style", "profile", "The stage profile, as a standing plaque", !land));
    form.append(f);
  } else {
    form.append(el("fieldset", {}, el("legend", { textContent: "What to print" }),
      pick("area", "whole", "The whole country", true),
      group("whole", el("label", { className: "pick" }, el("input", { type: "checkbox", name: "every", checked: true }), "Leave no part out, and keep some water around it"), size("rim", "Water around it, at least", 0, 60, 8),
        el("p", { className: "small", textContent: "Takes in small islands near the coast too, and keeps every tile they need. Less water can mean fewer tiles. Far-off territories are left out." })),
      pick("area", "rides", "Just the area with the most rides", false)));
  }
  form.append(el("label", {}, el("span", { className: "name", textContent: "Title" }), el("input", { type: "text", name: "title", maxLength: 90, value: subject.kind === "ride" ? r.name : subject.country })));
  form.append(el("label", {}, el("span", { className: "name", textContent: "Line below it" }), el("input", { type: "text", name: "detail", maxLength: 90,
    value: subject.kind === "ride" ? [r.local ? day(r.local, { month: "long", day: "numeric", year: "numeric" }) : "", far(r.dist), r.climb ? high(r.climb) : ""].filter(Boolean).join("   ") : num(subject.rides.length) + (subject.rides.length === 1 ? " ride" : " rides") + "   " + (tools.metric ? num(total / 1000) + " km" : num(total / 1609.344) + " mi") })));
  const saved = (k, v) => { try { return localStorage.getItem(k) || v; } catch { return v; } };
  form.append(el("fieldset", { className: "map" }, el("legend", { textContent: "Layout" }),
    pick("layout", "one", "One piece", true), pick("layout", "hex", "Hexagon tiles", false), pick("layout", "square", "Square tiles", false),
    group("tiles", size("tile", "Tile width, flat to flat", 40, 400, 100),
      el("label", { className: "pick" }, el("input", { type: "checkbox", name: "keys", checked: true }), "Hidden keys to line up the tiles (plate at least 5 mm)"),
      el("p", { className: "small", textContent: "The keys are small bow ties that print with the tiles. Lay them on the table, then lower the tiles over them. Each one sits in pockets under two neighboring tiles, so nothing shows from above. Tile numbers are underneath too." }))));
  const big = tools.metric ? ["cm", "km", 1] : ["inch", "mi", 1.609344 / 2.54];       // the scale in your units, and how many km per cm one of them is
  form.append(el("fieldset", {}, el("legend", { textContent: "Size" }),
    group("map", pick("by", "size", "By length", true), pick("by", "scale", "By scale, so different rides match", false),
      group("byscale", el("label", { className: "mm" }, el("span", { textContent: `1 ${big[0]} on the print is` }), el("span", {}, el("input", { type: "number", name: "km", min: .05, max: 500, step: "any", inputMode: "decimal", value: saved("print-scale-" + big[0], 5) }), " " + big[1])),
        el("label", { className: "mm" }, el("span", { textContent: "Hills taller than life" }), el("span", {}, el("input", { type: "number", name: "stretch", min: 1, max: 20, step: "any", inputMode: "decimal", value: saved("print-stretch", "") }), " x")),
        el("p", { className: "small", textContent: (subject.kind === "country" ? "Print single rides with these same numbers, and they match this map." : "Use the same numbers for every ride, and they match like parts of one board. To have all your rides on a single board, print the whole country instead.") + " The numbers stay filled in for next time." }))),
    group("map bylength", size("long", "Longest side", 60, 1500, 180), size("width", "Width", 40, 1500, null), size("depth", "Depth", 40, 1500, null),
      size("hill", "Tallest hill", 1, 150, null)), group("map", size("base", "Plate under the land", 1.2, 20, null),
      el("p", { className: "small", id: "auto" })),
    group("plaque", size("pwidth", "Width", 60, 600, 180), size("height", "Height", 35, 400, null), size("thick", "Thickness", 3, 60, 11))));
  const tick = (name, text, checked) => el("label", { className: "pick" }, el("input", { type: "checkbox", name, checked }), text);
  form.append(el("fieldset", { className: "map" }, el("legend", { textContent: "Color" }),
    pick("color", "glue", "Four-color terrain, with the route and title as pieces to glue in", true),
    pick("color", "plain", "One-color terrain, with the route and title printed in", false),
    group("looks", el("span", { className: "name also", textContent: "How the land looks" }),
      pick("look", "cover", "Forests, fields and towns", true), pick("look", "height", "Bands of color by height", false), pick("look", "lines", "Contour lines, like a hiking map", false), pick("look", "steps", "Flat steps, like stacked cardboard", false),
      el("label", { className: "pick", id: "peaks" }, el("input", { type: "checkbox", name: "peaks", checked: true }), "Show the highest land as bare peaks"),
      el("label", { className: "mm", id: "step" }, el("span", {}), el("span", {}, el("input", { type: "number", name: "step", min: 1, max: 5000, step: "any", inputMode: "decimal", value: "" }), tools.metric ? " m" : " ft")),
      el("p", { className: "small", id: "look-say" }),
      el("label", {}, el("span", { className: "name also", textContent: "Colors" }), el("select", { name: "theme" }, ...Object.entries(THEMES).map(([k, t]) => el("option", { value: k, textContent: t.name }))))),
    setup.project ? el("label", { className: "pick", id: "smooth" }, el("input", { type: "checkbox", name: "smooth", checked: true }), "Fine 0.12 mm layers: smoother hills, slower print") : ""));
  // Shared pages don't say which day a ride was, so there it's a color for each ride
  const dates = subject.kind !== "country" ? 1 : tools.shared ? subject.rides.length : new Set(subject.rides.map(x => (x.local || "").slice(0, 10))).size;
  form.append(el("fieldset", { className: "map glued" }, el("legend", { textContent: "Route pieces" }),
    pick("route", "one", "One color", true),
    dates > 1 && dates <= 40 ? pick("route", "days", tools.shared ? "A color for each ride" : "A color for each day", false) : "",
    pick("route", "steep", "Steep climbs in their own color", false),
    group("steep", el("label", { className: "mm" }, el("span", { textContent: "Steep means at least" }), el("span", {}, el("input", { type: "number", name: "limit", min: 3, max: 20, step: "any", inputMode: "decimal", value: 6 }), " %")))));
  form.append(el("fieldset", { className: "map glued" }, el("legend", { textContent: "Extras" }),
    tick("water", "Lakes and rivers", true), tick("flags", subject.kind === "ride" ? "Flags on the passes and the high point" : "Flags on the passes along the way", true), tick("qr", "QR code tag", false),
    group("qr", el("label", {}, el("span", { className: "name", textContent: "Address it opens" }), el("input", { type: "url", name: "address", maxLength: 190, placeholder: "https://", value: "" })),
      el("p", { className: "small", id: "qr-note" }))));
  form.append(el("fieldset", { className: "map glued", id: "frames", hidden: true }, el("legend", { textContent: "Picture frames" }),
    pick("frames", "none", "None", true), pick("frames", "print", "Your photos, printed in four tones", false), pick("frames", "paper", "Frames for paper photos", false),
    group("pictures", el("p", { className: "small", id: "frames-say" }), el("label", {}, el("span", { className: "name", textContent: "The map will" }), el("select", { name: "facing" }, el("option", { value: "up", textContent: "Lie on a table: pictures stand up" }), el("option", { value: "out", textContent: "Hang on a wall: pictures face out" }))),
      size("psize", "Picture width", 18, 70, 30), el("div", { id: "album" }))));
  form.append(el("fieldset", { className: "map" }, el("legend", { textContent: "Mounting" }),
    pick("mount", "none", "None", true), pick("mount", "magnets", "Holes for magnets underneath", false), pick("mount", "wall", "Slots for hanging on screws", false),
    group("magnets", size("magnet", "Magnet diameter", 2, 15, saved("magnet", 6)), size("deep", "Magnet thickness", .5, 6, saved("deep", 3)))));
  form.append(el("fieldset", { className: "map glued" }, el("legend", { textContent: "Fit" }),
    size("gap", "Space around glued-in pieces", .05, .6, saved("gap", .2)),
    el("p", { className: "small", textContent: "Not sure what your printer needs? Print the fit test first. It has one strip and five slots, each marked with its space. Enter the one that fits snugly." }),
    el("button", { className: "second", type: "button", textContent: "Download the fit test", onclick: () => save("3mf", "test") })));
  if (setup.bed && !setup.project) form.append(el("fieldset", {}, el("legend", { textContent: "Your printer bed" }),
    size("bedx", "Width", 100, 1000, saved("bedx", setup.bed[0])), size("bedy", "Depth", 100, 1000, saved("bedy", setup.bed[1]))));
  if (subject.kind === "country" || r.photos.length) form.append(el("label", { className: "pick" }, el("input", { type: "checkbox", name: "photos", checked: subject.kind === "ride" }), tools.shared ? "Mark where photos were taken" : "Mark where you took photos"));
  form.elements.theme.value = THEMES[saved("print-theme", "")] ? saved("print-theme", "") : "alpine";
  form.append(el("fieldset", { id: "slots" }));
  form.append(el("div", { className: "get" },
    el("button", { className: "main-button", type: "submit", textContent: "Download 3MF, for color printing" }),
    el("button", { className: "second", type: "button", textContent: "Download STL, one color", onclick: () => save("stl") }),
    el("p", { className: "small", role: "status", id: "note" }), el("p", { className: "small", id: "credit", hidden: true })));
  form.addEventListener("submit", e => { e.preventDefault(); save("3mf"); });
  form.noValidate = true;
  const place = subject.kind === "country" ? subject.country : tools.country, hint = form.querySelector("#qr-note");
  if (tools.shared) { form.elements.address.value = tools.shared.page; hint.textContent = "This is the page these rides are on."; }
  else hint.textContent = "Share " + (place ? tools.the(place) : "a country") + " first to have its public page filled in here, or type any address.";
  if (place && !tools.shared) fetch("/api/share?country=" + encodeURIComponent(place)).then(x => x.ok ? x.json() : {}).then(x => {
    if (!x.public || !x.live || !x.id || form.elements.address.value) return;
    form.elements.address.value = (setup.site || location.origin) + "/share/" + x.id;
    hint.textContent = "This is your public page for " + tools.the(place) + ".";
    if (form.elements.qr.checked && box) preview();
  }).catch(() => {});
  form.addEventListener("input", e => { if (e.target.name === "facing") faced = true;
    const f = form.elements, n = e.target.name;
    if (e.target.type === "color") return;
    if (n === "theme") {                                                       // only the colors change, so the model can stay
      try { localStorage.setItem("print-theme", e.target.value); } catch {}
      return paint();
    }
    if (n === "km" || n === "stretch") try { localStorage.setItem(n === "km" ? "print-scale-" + big[0] : "print-stretch", e.target.value); } catch {}
    if (n === "layout") {                                                      // tiles are for bigger maps, so start them bigger
      if (f.long.value === "180" && f.layout.value !== "one") f.long.value = 400;
      else if (f.long.value === "400" && f.layout.value === "one") f.long.value = 180;
    }
    if (/^(bedx|bedy|magnet|deep|gap)$/.test(n)) try { localStorage.setItem(n, e.target.value); } catch {}
    show();
    clearTimeout(wait); wait = setTimeout(preview, /text|number/.test(e.target.type) ? 700 : 250);
  });

  const canvas = el("canvas", { tabIndex: 0 });
  canvas.setAttribute("role", "img"); canvas.setAttribute("aria-label", "Preview of the print. Drag to turn it.");
  box = el("div", { id: "print" }, el("div", { id: "view" }, canvas, el("label", { id: "beside-box" }, el("span", { textContent: "Beside it" }), el("select", { id: "beside", onchange: () => { try { localStorage.setItem("print-beside", box.querySelector("#beside").value); } catch {} if (model && last && !model.userData.stands) { measure(last, last.size[0], last.size[1]); turn.far = 0; draw(); } } },
    ...[["auto", "Something familiar"], ["paper", "A sheet of paper"], ["phone", "A phone"], ["plate", "A dinner plate"], ["wheel", "A road bike wheel"], ["none", "Nothing"]].map(([value, textContent]) => el("option", { value, textContent })))),
    el("div", { id: "state", role: "status" }), el("div", { id: "about" }, el("strong", { id: "space" }), el("p", {}))), form);
  box.querySelector("#beside").value = ["paper", "phone", "plate", "wheel", "none"].includes(saved("print-beside", "")) ? saved("print-beside", "") : "auto";
  box.setAttribute("role", "dialog"); box.setAttribute("aria-modal", "true"); box.setAttribute("aria-label", "Make a 3D print");
  document.body.append(box);
  show(); findAlbums();

  renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
  scene = new THREE.Scene();
  camera = new THREE.PerspectiveCamera(32, 1, 10, 12000);
  scene.add(new THREE.HemisphereLight(0xffffff, 0x8a9aa6, 1.7));
  const sun = new THREE.DirectionalLight(0xffffff, 2.4); sun.position.set(-1.2, 1.1, .9); scene.add(sun);
  turn = { a: -.45, b: .8, far: 0 };
  hold(canvas);
  addEventListener("resize", draw); addEventListener("keydown", keys);
  canvas.focus({ preventScroll: true });
  preview();
}

// The photos that can go in frames: [{ name, ids }]
async function findAlbums() {
  const mine = box, list = p => p.filter(x => !x.video).map(x => x.id);
  if (subject.kind === "ride") albums = [{ name: subject.ride.name, ids: tools.shared ? subject.ride.photos.filter(p => !(p[6] || {}).v).map(p => p[0]) : list(subject.ride.photos) }];
  else if (tools.shared) albums = subject.rides.map(r => ({ name: r.name, ids: (r.photos || []).filter(p => !(p[6] || {}).v).map(p => p[0]) }));
  else {
    const all = await fetch("/api/share/photos?every&country=" + encodeURIComponent(subject.country)).then(x => x.ok ? x.json() : {}).catch(() => ({}));
    if (box !== mine) return;
    albums = subject.rides.map(r => ({ name: r.name, ids: (all[r.id] || []).filter(p => !p[1]).map(p => p[0]) }));
  }
  albums = albums.filter(a => a.ids.length);
  box.querySelector("#frames").hidden = !albums.length;
  show();
}
function suggest() {                       // a few to start with, spread over the ride or the rides
  if (albums.length === 1) { const p = albums[0].ids, n = Math.min(4, p.length); for (let k = 0; k < n; k++) chosen.add(p[Math.floor((k + .5) * p.length / n)]); }
  else for (const a of albums.slice(0, 6)) chosen.add(a.ids[a.ids.length >> 1]);
  album();
}
function album() {
  const { el, num } = tools, say = el("span", { className: "quiet" }), count = () => { say.textContent = num(chosen.size) + " chosen, up to " + MOST; };
  count();
  box.querySelector("#album").replaceChildren(el("div", { className: "row" }, el("span", { className: "name", textContent: "Photos" }), say), ...albums.map(a => {
    const grid = el("div", { className: "grid" }), d = el("details", {}, el("summary", { textContent: a.name }), grid);
    const fill = () => { if (!grid.children.length) a.ids.forEach((id, k) => grid.append(el("label", {}, el("input", { type: "checkbox", checked: chosen.has(id), onchange: e => {
      e.stopPropagation();
      if (e.target.checked && chosen.size >= MOST) { e.target.checked = false; return; }
      e.target.checked ? chosen.add(id) : chosen.delete(id); count(); clearTimeout(wait); wait = setTimeout(preview, 700);
    } }), el("img", { src: tools.picture(id, true), alt: "Photo " + (k + 1) + " from " + a.name, loading: "lazy" })))); };
    d.ontoggle = () => { if (d.open) fill(); };
    if (albums.length === 1) { d.open = true; fill(); }
    return d;
  }));
}

// Shows only the boxes that matter for the chosen kind of print
function show() {
  const f = box.querySelector("form"), flat = f.elements.style && f.elements.style.value === "profile", tiles = !flat && f.elements.layout.value !== "one";
  for (const x of f.querySelectorAll(".map")) x.hidden = flat;
  f.querySelector(".plaque").hidden = !flat;
  f.querySelector(".tiles").hidden = !tiles;
  f.querySelector(".tiles .mm span").textContent = f.elements.layout.value === "square" ? "Tile width, at most" : "Tile width, flat to flat";
  const e = f.elements, glued = e.color.value === "glue", s = f.querySelector("#smooth"); if (s) s.hidden = !glued;
  for (const x of f.querySelectorAll(".glued")) x.hidden = flat || !glued;
  const look = e.look.value, scaled = e.by.value === "scale";
  f.querySelector(".looks").hidden = !glued; f.querySelector("#peaks").hidden = look !== "cover"; f.querySelector("#step").hidden = look !== "lines" && look !== "steps";
  f.querySelector("#step span").textContent = look === "steps" ? "Each step is" : "A line every";
  f.querySelector("#look-say").textContent = look === "cover" ? "Colors change on nearly every layer. That's quick on a printer with several toolheads. With one nozzle that swaps filament, it's slow and wastes a lot, so bands by height suit it better."
    : look === "height" ? "Colors change only a few times in the whole print." : look === "lines" ? "Two colors for the land. Flat ground can show wide patches where a line runs through it." : "Flat tops print cleanly without fine layers. Colors change only a few times.";
  f.querySelector(".byscale").hidden = !scaled; f.querySelector(".bylength").hidden = flat || scaled;
  const whole = f.querySelector(".whole"); if (whole) { whole.hidden = e.area.value !== "whole"; e.rim.closest("label").hidden = !e.every.checked; }
  f.querySelector(".steep").hidden = e.route.value !== "steep";
  f.querySelector("div.qr").hidden = !e.qr.checked;
  const kind = e.frames.value; f.querySelector(".pictures").hidden = kind === "none";
  if (albums && !albums.length) f.querySelector("#frames").hidden = true;
  const hangs = e.mount.value !== "none";
  if (hangs !== hung) { hung = hangs; if (!faced) e.facing.value = hangs ? "out" : "up"; }       // follow the mounting, until you choose
  f.querySelector("#frames-say").textContent = e.facing.value === "out" ? (kind === "paper" ? "Each frame faces out on a short leg, just above the spot where the photo was taken, and right side up with north at the top. The download includes a PDF with your photos, to print, cut out and glue in. This looks sharpest."
    : "Each picture faces out on a short leg, just above the spot where the photo was taken, and right side up with north at the top. It's made of four filaments, so you'll see shapes and shadows rather than fine detail.") + " Glue each leg into its hole, then the picture with the same number on top."
    : kind === "paper" ? "Each frame stands where the photo was taken. The download includes a PDF with your photos at the right size, to print, cut out and glue in. This looks sharpest."
    : "Each picture stands where the photo was taken. It's made of four filaments, so you'll see shapes and shadows rather than fine detail. Photos with one clear subject work best.";
  if (kind !== "none" && !chosen.size && albums) suggest();
  f.querySelector(".magnets").hidden = e.mount.value !== "magnets";
  if (scaled) f.elements.long.disabled = false; else f.elements.long.disabled = !!(f.elements.width.value || f.elements.depth.value);
}

function choices(form_) {
  const f = box.querySelector("form"), v = Object.fromEntries(new FormData(f)), flat = v.style === "profile";
  return { kind: subject.kind, id: subject.ride && subject.ride.id, country: subject.country, show: subject.show, style: v.style, area: v.area, every: !!v.every, rim: v.rim, look: v.look, peaks: !!v.peaks, step: v.step, by: v.by, km: v.km ? v.km * (tools.metric ? 1 : 1.609344 / 2.54) : "", stretch: v.stretch,
    title: v.title, detail: v.detail, photos: !!v.photos, form: form_, layout: v.layout, tile: v.tile, keys: !!v.keys, long: v.long,
    width: flat ? v.pwidth : v.width, depth: v.depth, hill: v.hill, base: v.base, height: v.height, thick: v.thick, bedx: v.bedx, bedy: v.bedy,
    color: v.color, smooth: !!v.smooth, route: v.route, limit: v.limit, water: !!v.water, flags: !!v.flags, qr: !!v.qr && (form_ !== "preview" || /^https?:\/\/\S{3,}$/.test(v.address)), address: v.address, metric: tools.metric,
    mount: v.mount, magnet: v.magnet, deep: v.deep, gap: v.gap, pictures: v.frames !== "none" && chosen.size ? { style: v.frames, size: v.psize, facing: v.facing, ids: [...chosen] } : null, colors: Array.from({ length: 17 }, (_, k) => tints[k + 1] || "#ffffff") };
}

async function ask(form_, kind) {
  const r = await fetch(tools.shared ? tools.shared.print : "/api/print", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...choices(form_), ...(kind && { kind }) }) });
  if (r.status === 401) { location.reload(); throw new Error("signed out"); }
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "That didn't work. Try again.");
  return r;
}

async function preview() {
  const mine = ++latest, state = box.querySelector("#state");
  state.textContent = model ? "" : "Shaping the hills";
  if (model) setTimeout(() => { if (mine === latest && box && busy) state.textContent = "Updating the preview"; }, 1500);
  let busy = true;
  let data;
  try { data = await (await ask("preview")).arrayBuffer(); }
  catch (e) { busy = false; if (mine === latest && box) { clear(); draw(); state.textContent = e.message; box.querySelector("#space").textContent = box.querySelector("#view p").textContent = ""; } return; }
  busy = false;
  if (mine !== latest || !box) return;
  state.textContent = "";
  const n = new DataView(data).getUint32(0, true), head = JSON.parse(new TextDecoder().decode(new Uint8Array(data, 4, n)));
  last = head; tints = tintsFor(head, box.querySelector("form").elements.theme.value);
  const before = model ? model.userData.key : null;
  clear();
  model = new THREE.Group();
  let at = 4 + n;
  for (const p of head.parts) {
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(new Float32Array(data, at, p.corners * 3), 3)); at += p.corners * 12;
    g.setIndex(new THREE.BufferAttribute(new Uint32Array(data, at, p.triangles * 3), 1)); at += p.triangles * 12;
    const m = new THREE.Mesh(soften(g), new THREE.MeshStandardMaterial({ color: tints[p.slot], roughness: .85 }));
    m.userData.slot = p.slot;
    model.add(m);
  }
  const [w, h, z] = head.size, stands = head.parts[0].name === "Plaque";
  const [left, front] = head.from;
  for (const m of model.children) m.position.set(-left - w / 2, -front - h / 2, 0);
  if (!stands) model.rotation.x = -Math.PI / 2;
  model.userData = { stands, key: stands + "", span: Math.hypot(w, h + (head.tiles ? 70 : 0) + (head.parts.some(p => p.name === "QR code") ? 80 : 0)) };
  model.userData.plain = model.userData.span; box.querySelector("#beside-box").hidden = stands;
  if (before !== model.userData.key) turn = stands ? { a: -.35, b: .18, far: 0 } : { a: -.45, b: .8, far: 0 };
  if (head.frames === "paper") for (const p of head.pictures) {                // show the photos in their frames
    const [a, b] = p.size, m = new THREE.Mesh(new THREE.PlaneGeometry(a, b), new THREE.MeshBasicMaterial({ color: 0xffffff }));
    if (p.flat) m.position.set(p.at[0] + a / 2 - left - w / 2, p.at[1] + b / 2 - front - h / 2, p.at[2] + .1);
    else { m.position.set(p.at[0] + a / 2 - left - w / 2, p.at[1] - .1 - front - h / 2, p.at[2] + b / 2); m.rotation.x = Math.PI / 2; }
    const now = model;
    new THREE.TextureLoader().load(tools.picture(p.key), t => {
      if (now !== model) return t.dispose();
      const k = t.image.width / t.image.height / (a / b); t.colorSpace = THREE.SRGBColorSpace;
      if (k > 1) { t.repeat.set(1 / k, 1); t.offset.set((1 - 1 / k) / 2, 0); } else { t.repeat.set(1, k); t.offset.set(0, (1 - k) / 2); }
      m.material.map = t; m.material.needsUpdate = true; draw();
    });
    model.add(m);
  }
  if (!stands) measure(head, w, h);
  for (const [text, x, y, z_] of head.labels) model.add(tag(text, x - left - w / 2, y - front - h / 2, z_ + 4, head));
  scene.add(model);
  slots(head.parts, head.glue);
  const inch = v => (v / 25.4).toFixed(1), across = (a, b) => tools.metric ? `${(a / 10).toFixed(1)} x ${(b / 10).toFixed(1)} cm` : `${inch(a)} x ${inch(b)} in`, one = v => tools.metric ? `${mm(v)} mm` : `${inch(v)} in`;
  const [ww, wh, wz] = head.whole || head.size, hangs = choices().mount !== "none", more = [];
  box.querySelector("#space").textContent = stands ? `${across(w, h)}, ${one(z)} deep` : `${across(w, h)}, ${hangs ? `sticks out ${one(wz)}` : `${one(wz)} tall`}`;
  let text = `${mm(w)} x ${mm(h)} mm${head.tiles ? " when the tiles are together" : ""}.`;
  if (stands) text += " Prints lying flat, then stands on its long edge.";
  else if (head.tiles && wh > h + 10) text += ` With the title plaque below it: ${across(w, wh)}.`;
  if (head.tiles) text += ` ${head.tiles} tiles`;
  if (head.plates) text += `${head.tiles ? "," : " Prints"} on ${head.plates === 1 ? "one plate" : head.plates + " plates"}${head.bed ? ` of ${head.bed.join(" x ")} mm` : ""}${head.tiles && (head.glue || head.keys) ? ", counting the extra pieces" : ""}.`; else if (head.tiles) text += ".";
  if (head.meters) text += tools.metric ? ` 1 cm is ${near(head.meters / 100)} km.` : ` 1 inch is ${near(head.meters * 25.4 / 1609.344)} miles.`;
  if (head.uncovered) text = "The map of forests and fields isn't answering, so this shows bands by height for now. " + text;
  if (head.stretch) text += head.stretch > 1.15 ? ` Hills are ${head.stretch} times taller than life, so you can feel them.` : " Hills are close to true height.";
  if (head.rides && choices().area === "rides") text += ` Shows ${tools.num(head.rides)} of ${tools.shared ? "these" : "your"} rides.`;
  const want = choices();
  if (want.route === "steep" && head.steep === 0) text += ` No climb here is ${want.limit || 6}% or more for long enough to show. Try a lower number.`;
  if (head.unhung) text += ` ${head.unhung === 1 ? "One picture is" : head.unhung + " pictures are"} left out, because ${head.unhung === 1 ? "it" : "they"} didn't fit or didn't load. Try a smaller size, a bigger map or other photos.`;
  if (head.missing) text += " The lakes, rivers and passes couldn't be loaded, so they aren't shown.";
  if (w / Math.max(1, choices().title.length) < 4) text += " A shorter title would print bigger and clearer.";
  const f = box.querySelector("form").elements;
  f.width.placeholder = mm(w); f.depth.placeholder = mm(h); f.height.placeholder = mm(h);
  if (!stands) { f.hill.placeholder = mm(head.hill); f.base.placeholder = mm(head.base); }
  f.stretch.placeholder = head.stretch || ""; f.step.placeholder = head.step || "";
  box.querySelector("#auto").textContent = f.by.value === "scale" ? "Leave a box empty to have it worked out for you." : f.width.value && f.depth.value ? "The map shows extra land where your sizes are wider than the route."
    : head.tiles && f.layout.value === "hex" ? "Hexagons reach a little past the map's edge. Leave a box empty to have it worked out for you." : "Leave a box empty to have it worked out for you.";
  box.querySelector("#view p").textContent = text;
  box.querySelector("#credit").replaceChildren("Heights: ", ...(head.source === "Mapterhorn" ? [tools.el("a", { href: "https://mapterhorn.com/attribution", target: "_blank", rel: "noopener", textContent: "© Mapterhorn" })] : [head.source || ""]), head.source ? ". Water and passes: " : "", ...(head.source ? [tools.el("a", { href: "https://www.openstreetmap.org/copyright", target: "_blank", rel: "noopener", textContent: "© OpenStreetMap contributors" }), "."] : []), ...(head.look === "cover" ? [" Land cover: ", tools.el("a", { href: "https://worldcover2021.esa.int", target: "_blank", rel: "noopener", textContent: "© ESA WorldCover project" }), " / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium."] : []));
  box.querySelector("#credit").hidden = !head.source;
  note(head.problem || (head.tower === false ? "This fills the bed, so there's no room for a prime tower. It's turned off in the file." : ""));
  draw();
}

// Smooth shading over gentle bends, with walls and edges kept crisp
function soften(g) {
  const P = g.attributes.position.array, I = g.index.array, n = I.length / 3, N = new Float32Array(n * 3), count = new Uint32Array(P.length / 3 + 1);
  for (let t = 0; t < n; t++) {
    const a = I[t * 3] * 3, b = I[t * 3 + 1] * 3, c = I[t * 3 + 2] * 3, ux = P[b] - P[a], uy = P[b + 1] - P[a + 1], uz = P[b + 2] - P[a + 2], vx = P[c] - P[a], vy = P[c + 1] - P[a + 1], vz = P[c + 2] - P[a + 2];
    N[t * 3] = uy * vz - uz * vy; N[t * 3 + 1] = uz * vx - ux * vz; N[t * 3 + 2] = ux * vy - uy * vx;      // longer for bigger triangles, so they count for more
    for (let k = 0; k < 3; k++) count[I[t * 3 + k] + 1]++;
  }
  for (let k = 1; k < count.length; k++) count[k] += count[k - 1];
  const faces = new Uint32Array(I.length), next = count.slice(), size = t => Math.hypot(N[t * 3], N[t * 3 + 1], N[t * 3 + 2]) || 1e-12, long = Float32Array.from({ length: n }, (_, t) => size(t));
  for (let t = 0; t < n; t++) for (let k = 0; k < 3; k++) faces[next[I[t * 3 + k]]++] = t;
  const at = new Float32Array(I.length * 3), out = new Float32Array(I.length * 3);
  for (let t = 0, w = 0; t < n; t++) for (let k = 0; k < 3; k++, w += 3) {
    const v = I[t * 3 + k]; let x = 0, y = 0, z = 0;
    for (let f = count[v]; f < count[v + 1]; f++) {
      const o = faces[f];
      if ((N[t * 3] * N[o * 3] + N[t * 3 + 1] * N[o * 3 + 1] + N[t * 3 + 2] * N[o * 3 + 2]) > .6 * long[t] * long[o]) { x += N[o * 3]; y += N[o * 3 + 1]; z += N[o * 3 + 2]; }
    }
    const l = Math.hypot(x, y, z) || 1;
    at[w] = P[v * 3]; at[w + 1] = P[v * 3 + 1]; at[w + 2] = P[v * 3 + 2]; out[w] = x / l; out[w + 1] = y / l; out[w + 2] = z / l;
  }
  const s = new THREE.BufferGeometry();
  s.setAttribute("position", new THREE.BufferAttribute(at, 3)); s.setAttribute("normal", new THREE.BufferAttribute(out, 3));
  return s;
}

// Repaints the model and the filament list in the chosen theme
function paint() {
  if (!last || !model) return;
  tints = tintsFor(last, box.querySelector("form").elements.theme.value);
  for (const m of model.children) if (m.userData.slot) m.material.color.set(tints[m.userData.slot]);
  slots(last.parts, last.glue); draw();
}

const near = v => String(v < 1 ? Math.round(v * 100) / 100 : v < 20 ? Math.round(v * 10) / 10 : Math.round(v));

// Arrows with sizes along two sides of the map, and something familiar beside it
function measure(head, w, h) {
  const old = model.userData.extra, G = model.userData.extra = new THREE.Group();
  if (old) { model.remove(old); old.traverse(m => { if (m.material) { if (m.material.map) m.material.map.dispose(); m.material.dispose(); } if (m.geometry && !m.isSprite) m.geometry.dispose(); }); }
  model.add(G); model.position.x = 0; model.userData.span = model.userData.plain;
  const ink = new THREE.LineBasicMaterial({ color: 0x14304a }), size = Math.max(w, h), off = size * .06, tip = size * .014, say = v => tools.metric ? (v / 10).toFixed(1) + " cm" : (v / 25.4).toFixed(1) + " in";
  const line = pts => { const l = new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(pts.map(p => new THREE.Vector3(...p, .3))), ink); G.add(l); };
  const x0 = -w / 2, x1 = w / 2, y0 = -h / 2, y1 = h / 2, bx = x1 + off, by = y1 + off;      // behind and to the right, clear of the title
  line([[x0, by], [x1, by], [x0, by], [x0 + tip, by + tip], [x0, by], [x0 + tip, by - tip], [x1, by], [x1 - tip, by + tip], [x1, by], [x1 - tip, by - tip], [x0, by - tip * 1.6], [x0, by + tip * 1.6], [x1, by - tip * 1.6], [x1, by + tip * 1.6]]);
  line([[bx, y0], [bx, y1], [bx, y0], [bx + tip, y0 + tip], [bx, y0], [bx - tip, y0 + tip], [bx, y1], [bx + tip, y1 - tip], [bx, y1], [bx - tip, y1 - tip], [bx - tip * 1.6, y0], [bx + tip * 1.6, y0], [bx - tip * 1.6, y1], [bx + tip * 1.6, y1]]);
  G.add(words(say(w), 0, by, size), words(say(h), bx, 0, size));
  const asked = box.querySelector("#beside").value, pickd = asked !== "auto" ? asked : size < 240 ? "phone" : size < 650 ? "paper" : "wheel", thing = THINGS[pickd] && THINGS[pickd](!tools.metric);
  if (!thing) return;
  const [name, a, b, r] = thing, s = new THREE.Shape(), X = x0 - off - a, Y = -b / 2, q = Math.max(.01, r);
  s.moveTo(X + q, Y); s.lineTo(X + a - q, Y); s.absarc(X + a - q, Y + q, q, -Math.PI / 2, 0); s.lineTo(X + a, Y + b - q); s.absarc(X + a - q, Y + b - q, q, 0, Math.PI / 2); s.lineTo(X + q, Y + b); s.absarc(X + q, Y + b - q, q, Math.PI / 2, Math.PI); s.lineTo(X, Y + q); s.absarc(X + q, Y + q, q, Math.PI, Math.PI * 1.5);
  if (pickd === "wheel") { const hole = new THREE.Path(); hole.absarc(X + r, Y + r, r - 26, 0, Math.PI * 2, true); s.holes.push(hole); }
  const flat = new THREE.Mesh(new THREE.ShapeGeometry(s, 40), new THREE.MeshBasicMaterial({ color: pickd === "phone" || pickd === "wheel" ? 0x3a4a57 : 0xffffff })); flat.position.z = .2; G.add(flat);
  G.add(words(name, X + a / 2, 0, Math.max(size, b)));
  model.userData.span = Math.hypot(w + (a + off) * 2, Math.max(h + (head.tiles ? 70 : 0), b)) * .78; model.position.x = (a + off) / 2;
}

// A line of text that always faces you
function words(text, x, y, size) {
  const c = document.createElement("canvas"), g = c.getContext("2d"), font = "700 40px Overpass, sans-serif"; g.font = font;
  const wide = Math.ceil(g.measureText(text).width) + 28; c.width = wide; c.height = 60;
  g.font = font; g.fillStyle = "rgba(255,255,255,.94)"; g.fillRect(0, 0, wide, 60); g.fillStyle = "#14304a"; g.textAlign = "center"; g.textBaseline = "middle"; g.fillText(text, wide / 2, 33);
  const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: new THREE.CanvasTexture(c), depthTest: false })); s.material.map.colorSpace = THREE.SRGBColorSpace;
  s.scale.set(size * .052 * wide / 60, size * .052, 1); const at = new THREE.Group(); at.add(s); s.position.set(x, y, 1); s.renderOrder = 2;
  return at;
}

const mm = v => String(Math.round(v * 10) / 10);
const note = t => { box.querySelector("#note").textContent = t; };

// A tile's number, floating above it and always facing you
function tag(text, x, y, z, head) {
  const c = document.createElement("canvas"); c.width = c.height = 96;
  const g = c.getContext("2d");
  g.fillStyle = "#14304a"; g.beginPath(); g.arc(48, 48, 44, 0, 7); g.fill();
  g.fillStyle = "#fff"; g.font = "700 50px Overpass, sans-serif"; g.textAlign = "center"; g.textBaseline = "middle"; g.fillText(text, 48, 53);
  const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: new THREE.CanvasTexture(c), depthTest: false }));
  s.material.map.colorSpace = THREE.SRGBColorSpace;
  s.scale.setScalar(Math.max(...head.size) * .045); s.center.set(.5, .5);
  const at = new THREE.Group(); at.add(s); s.position.set(x, y, z);
  return at;
}

function slots(parts, glued) {
  const { el } = tools, f = box.querySelector("#slots"), by = new Map();
  for (const p of parts) if (!(by.get(p.slot) || []).includes(p.name)) by.set(p.slot, [...(by.get(p.slot) || []), p.name]);
  const row = ([slot, names]) => el("label", { className: "slot" },
    el("input", { type: "color", value: tints[slot], oninput: e => { tints[slot] = e.target.value; (mine_[tintKey] ||= {})[slot] = e.target.value; try { localStorage.setItem("tints-by-theme", JSON.stringify(mine_)); } catch {} f.querySelector("#undo").hidden = false; for (const m of model ? model.children : []) if (m.userData.slot === slot) m.material.color.set(tints[slot]); draw(); } }),
    slot > 9 && slot < 14 ? names[0] : names.join(", ").replace(/, ([A-Z])(?=[a-z])/g, (_, c) => ", " + c.toLowerCase()), el("span", { className: "quiet", textContent: "Slot " + (slot > 13 ? slot - 13 : slot > 9 ? slot - 9 : slot > 8 ? 1 : slot > 4 ? slot - 4 : slot) }));
  // Days share four colors, so their names are too many to list
  for (const [slot, names] of by) if (slot > 9 && slot < 14) by.set(slot, [tools.shared ? (names.length > 2 ? names.slice(0, 2).join("; ") + `; and ${names.length - 2} more` : names.join("; ")) : names.length > 3 ? names.map(x => x.split(",")[0].replace("Day ", "")).join(", ").replace(/^/, "Days ") : names.join("; ")]);
  const all = [...by].sort((a, b) => a[0] - b[0]), part = (low, high, title) => { const some = all.filter(x => x[0] >= low && x[0] <= high); return some.length ? [el("span", { className: "name also", textContent: title }), ...some.map(row)] : []; };
  f.replaceChildren(el("legend", { textContent: glued ? "Filament for the terrain" : "Filament" }), ...all.filter(x => x[0] <= 4).map(row),
    ...part(10, 13, tools.shared ? "Filament for the rides" : "Filament for the days"), ...part(5, 8, glued && by.has(10) ? "Filament for the title" + ([...by.values()].flat().includes("Flags") ? " and flags" : "") : "Filament for the route and title"), ...part(9, 9, "Filament for the lakes"), ...part(14, 17, "Filament for the pictures"),
    el("button", { type: "button", className: "link", id: "undo", hidden: !mine_[tintKey], textContent: "Go back to this theme's own colors", onclick: () => { delete mine_[tintKey]; try { localStorage.setItem("tints-by-theme", JSON.stringify(mine_)); } catch {} paint(); } }));
}

async function save(form_, kind) {
  const buttons = box.querySelectorAll(".get button"), split = choices().color === "glue" && choices().style !== "profile", tiles = choices().layout !== "one" && choices().style !== "profile";
  buttons.forEach(b => { b.disabled = true; }); note(kind ? "Making the fit test." : tiles ? "Making every tile in full detail. This can take a few minutes." : "Making the full-detail file. This can take a minute.");
  try {
    const r = await ask(form_, kind), name = decodeURIComponent((r.headers.get("Content-Disposition") || "").split("''")[1] || "ride." + form_);
    const url = URL.createObjectURL(await r.blob()), a = tools.el("a", { href: url, download: name });
    document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 60000);
    if (box) note(kind ? "Downloaded. Push the strip into each slot, and enter the space of the one that fits snugly." : form_ === "stl" ? (name.endsWith(".zip") ? "Downloaded: a ZIP with one STL for each piece." : "Downloaded.") : split && name.endsWith(".zip") ? "Downloaded: a ZIP with " + (setup.project ? "a 3MF" : "one or more 3MFs") + " for each set of filaments. Open them one at a time."
      : name.endsWith(".zip") ? "Downloaded: a ZIP with one 3MF for each plate. Colors are already set to their slot numbers."
      : "Downloaded. Open it in your slicer" + (setup.project ? " as a project" : "") + ": each color is already set to its slot number.");
  } catch (e) { if (box) note(e.message); }
  if (box) buttons.forEach(b => { b.disabled = false; });
}

function clear() {
  if (!model) return;
  model.traverse(m => { if (m.material && m.material.map) m.material.map.dispose(); if (m.geometry && !m.isSprite) m.geometry.dispose(); if (m.material) m.material.dispose(); });
  scene.remove(model); model = null;
}

function draw() {
  if (!box) return;
  const v = box.querySelector("#view"), w = v.clientWidth, h = v.clientHeight;
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2)); renderer.setSize(w, h, false);
  camera.aspect = w / h;
  const fit = (model ? model.userData.span : 250) / 2 / Math.sin(16 * Math.PI / 180) / Math.min(1, camera.aspect), d = turn.far || fit;
  camera.position.set(Math.sin(turn.a) * Math.cos(turn.b) * d, Math.sin(turn.b) * d, Math.cos(turn.a) * Math.cos(turn.b) * d);
  camera.lookAt(0, 0, 0); camera.updateProjectionMatrix();
  camera.userData.d = d;
  renderer.render(scene, camera);
}

function hold(c) {
  const touches = new Map(); let gap = 0;
  const zoom = k => { turn.far = Math.min(8000, Math.max(60, camera.userData.d * k)); draw(); };
  c.addEventListener("pointerdown", e => { c.setPointerCapture(e.pointerId); touches.set(e.pointerId, [e.clientX, e.clientY]); gap = 0; });
  c.addEventListener("pointermove", e => {
    const p = touches.get(e.pointerId); if (!p) return;
    if (touches.size === 1) { turn.a -= (e.clientX - p[0]) * .008; turn.b = Math.min(1.55, Math.max(-.2, turn.b + (e.clientY - p[1]) * .008)); draw(); }
    touches.set(e.pointerId, [e.clientX, e.clientY]);
    if (touches.size === 2) { const [a, b] = [...touches.values()], g = Math.hypot(a[0] - b[0], a[1] - b[1]); if (gap) zoom(gap / g); gap = g; }
  });
  for (const k of ["pointerup", "pointercancel"]) c.addEventListener(k, e => { touches.delete(e.pointerId); gap = 0; });
  c.addEventListener("wheel", e => { e.preventDefault(); zoom(Math.exp(e.deltaY * .0012)); }, { passive: false });
  c.addEventListener("keydown", e => {
    const k = { ArrowLeft: [-.15, 0], ArrowRight: [.15, 0], ArrowUp: [0, .1], ArrowDown: [0, -.1] }[e.key];
    if (k) { e.preventDefault(); e.stopPropagation(); turn.a += k[0]; turn.b = Math.min(1.55, Math.max(-.2, turn.b + k[1])); draw(); }
    if (e.key === "+" || e.key === "-") zoom(e.key === "+" ? .9 : 1.1);
  });
}
