// The 3D print page: choices on the right, a model you can turn on the left.
import * as THREE from "/three/three.module.js";

let box = null, scene, camera, renderer, model, tools, subject, latest = 0, wait, turn = { a: -.5, b: .85, far: 330 };
let tints = { 1: "#2f5f8a", 2: "#84a35c", 3: "#e2622a", 4: "#ffffff" };
try { tints = { ...tints, ...JSON.parse(localStorage.getItem("tints") || "{}") }; } catch {}

export function close() {
  if (!box) return;
  clearTimeout(wait); latest++;
  removeEventListener("resize", draw); removeEventListener("keydown", keys);
  clear(); renderer.dispose(); box.remove(); box = null;
  document.querySelector("#make").focus();
}

const keys = e => { if (e.key === "Escape") { e.stopImmediatePropagation(); close(); } };

export function open(what, helpers) {
  close();
  subject = what; tools = helpers;
  const { el, num, far, high, day } = tools, r = subject.ride, land = subject.kind === "ride" && !r.type.startsWith("Virtual");
  const canProfile = subject.kind === "ride" && r.points.length > 1 && r.points[0][1] != null;
  const total = subject.kind === "country" ? subject.rides.reduce((a, x) => a + x.dist, 0) : 0;
  const pick = (name, value, text, checked) => el("label", { className: "pick" }, el("input", { type: "radio", name, value, checked }), text);

  const form = el("form", {});
  form.append(el("div", { className: "row" }, el("h2", { textContent: "Make a 3D print" }), el("button", { type: "button", className: "link", textContent: "Close", onclick: close })));
  if (subject.kind === "ride") {
    const f = el("fieldset", {}, el("legend", { textContent: "What to print" }));
    if (land) f.append(pick("style", "land", "The landscape, with your route on it", true));
    if (canProfile) f.append(pick("style", "profile", "The stage profile, as a standing plaque", !land));
    form.append(f);
  } else {
    form.append(el("fieldset", {}, el("legend", { textContent: "What to print" }),
      pick("area", "whole", "The whole country", true), pick("area", "rides", "Just the area with the most rides", false)));
  }
  form.append(el("label", {}, el("span", { className: "name", textContent: "Title" }), el("input", { type: "text", name: "title", maxLength: 90, value: subject.kind === "ride" ? r.name : subject.country })));
  form.append(el("label", {}, el("span", { className: "name", textContent: "Line below it" }), el("input", { type: "text", name: "detail", maxLength: 90,
    value: subject.kind === "ride" ? [day(r.local, { month: "long", day: "numeric", year: "numeric" }), far(r.dist), high(r.climb)].join("   ") : num(subject.rides.length) + (subject.rides.length === 1 ? " ride" : " rides") + "   " + (tools.metric ? num(total / 1000) + " km" : num(total / 1609.344) + " mi") })));
  const slide = (name, text, min, max, step, value, show) => {
    const out = el("span", { className: "quiet", textContent: show(value) }), i = el("input", { type: "range", name, min, max, step, value });
    i.addEventListener("input", () => { out.textContent = show(+i.value); });
    return el("label", {}, el("span", { className: "row" }, el("span", { className: "name", textContent: text }), out), i);
  };
  form.append(slide("size", "Longest side", 80, 240, 10, 180, v => v + " mm"), slide("hills", "Hill height", .5, 2, .1, 1, v => v === 1 ? "Normal" : Math.round(v * 100) + "%"));
  if (subject.kind === "country" || r.photos.length) form.append(el("label", { className: "pick" }, el("input", { type: "checkbox", name: "photos", checked: subject.kind === "ride" }), "Mark where you took photos"));
  form.append(el("fieldset", { id: "slots" }));
  form.append(el("div", { className: "get" },
    el("button", { className: "main-button", type: "submit", textContent: "Download 3MF, for color printing" }),
    el("button", { className: "second", type: "button", textContent: "Download STL, one color", onclick: () => save("stl") }),
    el("p", { className: "small", role: "status", id: "note" })));
  form.addEventListener("submit", e => { e.preventDefault(); save("3mf"); });
  form.addEventListener("input", e => { if (e.target.type !== "color") { clearTimeout(wait); wait = setTimeout(preview, e.target.type === "text" ? 700 : 250); } });

  const canvas = el("canvas", { tabIndex: 0 });
  canvas.setAttribute("role", "img"); canvas.setAttribute("aria-label", "Preview of the print. Drag to turn it.");
  box = el("div", { id: "print" }, el("div", { id: "view" }, canvas, el("div", { id: "state", role: "status" }), el("p", {})), form);
  box.setAttribute("role", "dialog"); box.setAttribute("aria-modal", "true"); box.setAttribute("aria-label", "Make a 3D print");
  document.body.append(box);

  renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
  scene = new THREE.Scene();
  camera = new THREE.PerspectiveCamera(32, 1, 10, 4000);
  scene.add(new THREE.HemisphereLight(0xffffff, 0x8a9aa6, 1.7));
  const sun = new THREE.DirectionalLight(0xffffff, 2.4); sun.position.set(-1.2, 1.1, .9); scene.add(sun);
  turn = { a: -.45, b: .8, far: 0 };
  hold(canvas);
  addEventListener("resize", draw); addEventListener("keydown", keys);
  canvas.focus({ preventScroll: true });
  preview();
}

function choices(form_) {
  const f = box.querySelector("form"), v = Object.fromEntries(new FormData(f));
  return { kind: subject.kind, id: subject.ride && subject.ride.id, country: subject.country, show: subject.show, style: v.style, area: v.area,
    title: v.title, detail: v.detail, size: +v.size, hills: +v.hills, photos: !!v.photos, form: form_ };
}

async function ask(form_) {
  const r = await fetch("/api/print", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(choices(form_)) });
  if (r.status === 401) { location.reload(); throw new Error("signed out"); }
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "That didn't work. Try again.");
  return r;
}

async function preview() {
  const mine = ++latest, state = box.querySelector("#state");
  state.textContent = model ? "" : "Shaping the hills";
  let data;
  try { data = await (await ask("preview")).arrayBuffer(); }
  catch (e) { if (mine === latest && box) { clear(); draw(); state.textContent = e.message; } return; }
  if (mine !== latest || !box) return;
  state.textContent = "";
  const n = new DataView(data).getUint32(0, true), head = JSON.parse(new TextDecoder().decode(new Uint8Array(data, 4, n)));
  const before = model ? model.userData.key : null;
  clear();
  model = new THREE.Group();
  let at = 4 + n;
  for (const p of head.parts) {
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(new Float32Array(data, at, p.corners * 3), 3)); at += p.corners * 12;
    g.setIndex(new THREE.BufferAttribute(new Uint32Array(data, at, p.triangles * 3), 1)); at += p.triangles * 12;
    const m = new THREE.Mesh(g, new THREE.MeshStandardMaterial({ color: tints[p.slot], roughness: .85, flatShading: true }));
    m.userData.slot = p.slot;
    model.add(m);
  }
  const [w, h, z] = head.size, stands = head.parts[0].name === "Plaque";
  for (const m of model.children) m.position.set(-w / 2, -h / 2, 0);
  if (!stands) model.rotation.x = -Math.PI / 2;
  model.userData = { key: stands + "", span: Math.hypot(w, h) };
  if (before !== model.userData.key) turn = stands ? { a: -.35, b: .18, far: 0 } : { a: -.45, b: .8, far: 0 };
  scene.add(model);
  slots(head.parts);
  const inch = v => tools.metric ? "" : " (" + [w, h].map(x => (x / 25.4).toFixed(1)).join(" x ") + " in)";
  let text = `${Math.round(w)} x ${Math.round(h)} mm${inch()}, ${Math.round(z)} mm ${stands ? "deep. Prints lying flat, then stands on its long edge." : "tall."}`;
  if (head.stretch) text += head.stretch > 1.15 ? ` Hills are ${head.stretch} times taller than life, so you can feel them.` : " Hills are close to true height.";
  if (head.rides && choices().area === "rides") text += ` Shows ${tools.num(head.rides)} of your rides.`;
  if (w / Math.max(1, choices().title.length) < 4) text += " A shorter title would print bigger and clearer.";
  box.querySelector("#view p").textContent = text;
  draw();
}

function slots(parts) {
  const { el } = tools, f = box.querySelector("#slots"), by = new Map();
  for (const p of parts) by.set(p.slot, [...(by.get(p.slot) || []), p.name]);
  f.replaceChildren(el("legend", { textContent: "Filament" }), ...[...by].sort().map(([slot, names]) => el("label", { className: "slot" },
    el("input", { type: "color", value: tints[slot], oninput: e => { tints[slot] = e.target.value; try { localStorage.setItem("tints", JSON.stringify(tints)); } catch {} for (const m of model.children) if (m.userData.slot === slot) m.material.color.set(tints[slot]); draw(); } }),
    names.join(", ").replace(/, ([A-Z])/g, (_, c) => ", " + c.toLowerCase()), el("span", { className: "quiet", textContent: "Slot " + slot }))));
}

async function save(form_) {
  const note = box.querySelector("#note"), buttons = box.querySelectorAll(".get button");
  buttons.forEach(b => { b.disabled = true; }); note.textContent = "Making the full-detail file. This can take a minute.";
  try {
    const r = await ask(form_), name = decodeURIComponent((r.headers.get("Content-Disposition") || "").split("''")[1] || "ride." + form_);
    const url = URL.createObjectURL(await r.blob()), a = tools.el("a", { href: url, download: name });
    document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 60000);
    if (box) note.textContent = form_ === "3mf" ? "Downloaded. Open it in your slicer: each color is already set to its slot number." : "Downloaded.";
  } catch (e) { if (box) note.textContent = e.message; }
  if (box) buttons.forEach(b => { b.disabled = false; });
}

function clear() {
  if (!model) return;
  for (const m of model.children) { m.geometry.dispose(); m.material.dispose(); }
  scene.remove(model); model = null;
}

function draw() {
  if (!box) return;
  const v = box.querySelector("#view"), w = v.clientWidth, h = v.clientHeight;
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2)); renderer.setSize(w, h, false);
  camera.aspect = w / h;
  const fit = (model ? model.userData.span : 250) / 2 / Math.sin(16 * Math.PI / 180) / Math.min(1, camera.aspect) * .92, d = turn.far || fit;
  camera.position.set(Math.sin(turn.a) * Math.cos(turn.b) * d, Math.sin(turn.b) * d, Math.cos(turn.a) * Math.cos(turn.b) * d);
  camera.lookAt(0, 0, 0); camera.updateProjectionMatrix();
  camera.userData.d = d;
  renderer.render(scene, camera);
}

function hold(c) {
  const touches = new Map(); let gap = 0;
  const zoom = k => { turn.far = Math.min(1500, Math.max(60, camera.userData.d * k)); draw(); };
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
