// The owner's window for sharing a country: choose rides, look at a preview, publish, stop.
let box = null, country, t, state, timer, kept, added, shots, picks, films = new Set(), compare = () => {};
// shots: { ride: [photo or clip] } once loaded. films: which of them are clips. picks: the ones to put on the page.
const FILMS = 150;                         // the most clips on one page

export function close() { clearTimeout(timer); if (box) { box.remove(); box = null; } }

export async function open(where, helpers) {
  close();
  country = where; t = helpers; kept = null; added = new Set(); shots = null; picks = null;
  box = t.el("dialog", { id: "sharing" }); box.setAttribute("aria-label", "Share your rides");
  box.addEventListener("close", close);
  document.body.append(box);
  box.append(t.el("form", {}, head(), t.el("p", { textContent: "Looking for your rides" })));
  box.showModal();
  try { state = await t.api("/api/share?country=" + encodeURIComponent(country)); draw(); }
  catch (e) { if (box) box.querySelector("p").textContent = e.message; return; }
  if (state.rides.some(r => r.file)) findShots();
}

async function findShots() {
  const mine = box;
  try {
    const d = await t.api("/api/share/photos?country=" + encodeURIComponent(country));
    shots = {}; films = new Set(); for (const r in d) shots[r] = d[r].map(([x, film]) => { if (film) films.add(x); return x; });
  } catch { shots = null; }
  if (box === mine && box) { const old = box.querySelector("#shots"); if (old) old.replaceWith(photos()); compare(); }
}

// Up to n clips in all, spread evenly over the rides
const some = (list, n) => list.length <= n ? list : Array.from({ length: n }, (_, k) => list[Math.floor((k + .5) * list.length / n)]);
// Photos and clips to put on the page, by ride. None are chosen until you choose them.
function photos() {
  const { el, num } = t, all = el("div", { id: "shots" }), title = el("span", { className: "name", textContent: "Photos and clips" }), tally = el("span", { className: "quiet" });
  if (!shots) { all.append(title, el("p", { className: "quiet", textContent: "Looking for your photos" })); return all; }
  const ticked = new Set([...box.querySelectorAll("input[name=ride]:checked")].map(b => b.value)), rides = state.rides.filter(r => (shots[r.id] || []).length && ticked.has(String(r.id)));
  const open_ = new Set([...box.querySelectorAll("#shots details[open]")].map(d => d.dataset.ride)), marks = [], size = el("p", { className: "quiet", hidden: true });
  const count = () => { let n = 0, of = 0; for (const f of marks) { const [a, b] = f(); n += a; of += b; } const f = rides.reduce((s, r) => s + shots[r.id].filter(x => films.has(x) && picks.has(x)).length, 0), mb = (n - f) * .4 + f * 9;
    tally.textContent = num(n) + " of " + num(of) + " chosen" + (f ? ", " + num(f) + (f === 1 ? " clip" : " clips") : ""); size.hidden = n < 300 && f < 10;
    size.textContent = f > FILMS ? `A page can have up to ${FILMS} clips. You've chosen ${num(f)}, so untick ${num(f - FILMS)}.` : `The first preview with ${num(n - f)} photos${f ? ` and ${num(f)} ${f === 1 ? "clip" : "clips"}` : ""} takes ${f > 30 ? "up to an hour" : "a few minutes"} and about ${mb < 950 ? num(Math.ceil(mb / 50) * 50) + " MB" : num(mb / 1000, 1) + " GB"} on this dashboard's drive. You can close this window while it works.`; if (all.isConnected) compare(); };
  all.append(el("div", { className: "row" }, title, tally,
    rides.length ? el("button", { type: "button", className: "link", textContent: "Pick all", onclick: () => { for (const r of rides) shots[r.id].forEach(x => films.has(x) ? picks.delete(x) : picks.add(x)); some(rides.flatMap(r => shots[r.id].filter(x => films.has(x))), FILMS).forEach(x => picks.add(x)); redo(); } }) : "",
    rides.length ? el("button", { type: "button", className: "link", textContent: "5 from each ride", onclick: () => { for (const r of rides) { const p = shots[r.id]; p.forEach(x => picks.delete(x)); some(p.filter(x => !films.has(x)), 5).forEach(x => picks.add(x)); } redo(); } }) : "",
    rides.length ? el("button", { type: "button", className: "link", textContent: "None", onclick: () => { for (const r of rides) shots[r.id].forEach(x => picks.delete(x)); redo(); } }) : ""));
  const redo = () => { compare(); const top = all.querySelector(".shot-rides").scrollTop, next = photos(); all.replaceWith(next); next.querySelector(".shot-rides").scrollTop = top; };
  if (!rides.length) all.append(el("p", { className: "quiet", textContent: "The rides you've ticked have no photos or clips in Immich." }));
  const list = el("div", { className: "shot-rides" });
  for (const r of rides) {
    const p = shots[r.id], said = el("span", { className: "quiet" }), grid = el("div", { className: "grid" }), every = el("button", { type: "button", className: "link", textContent: "All or none of these", onclick: () => { const on = p.some(x => !picks.has(x)); p.forEach(x => on ? picks.add(x) : picks.delete(x)); redo(); } }), d = el("details", {}, el("summary", {}, r.name + "  ", said), every, grid);
    d.dataset.ride = r.id;
    marks.push(() => { const n = p.filter(x => picks.has(x)).length; said.textContent = num(n) + " of " + num(p.length); return [n, p.length]; });
    const fill = () => { if (grid.children.length) return; p.forEach((x, k) => grid.append(el("label", {}, el("input", { type: "checkbox", checked: picks.has(x), onchange: e => { e.target.checked ? picks.add(x) : picks.delete(x); count(); } }), el("img", { src: "/api/photo/" + x + "/thumbnail", alt: (films.has(x) ? "Clip " : "Photo ") + (k + 1) + " from " + r.name, loading: "lazy" }), films.has(x) ? el("span", { className: "film", textContent: "Clip" }) : ""))); };
    d.ontoggle = () => { if (d.open) fill(); };
    if (open_.has(String(r.id))) { d.open = true; fill(); }
    list.append(d);
  }
  if (rides.length) all.append(list, el("p", { className: "quiet", textContent: "Photos and clips taken where a ride is hidden are left out. The copies on the page don't say when they were taken, but check what they show and say, like house numbers and people who may not want to be on a public page. Clips are cut to one minute." }), size);
  count();
  return all;
}

const head = () => t.el("div", { className: "row" }, t.el("h2", { textContent: "Share your rides in " + t.the(country) }), t.el("button", { type: "button", className: "link", textContent: "Close", onclick: close }));
// The link to share is the dashboard's public address. A preview stays at this address, where you're signed in.
const link = draft => (!draft && t.site || location.origin) + "/share/" + state.id + (draft ? "?draft" : "");

const shown = p => { const v = p.clips || 0, n = p.shown - v, s = (k, w) => k ? t.num(k) + " " + w + (k === 1 ? "" : "s") : ""; return [s(n, "photo"), s(v, "clip")].filter(Boolean).join(" and "); };

const STATS = [["speed", "Speed and riding time"], ["power", "Power"], ["heart", "Heart rate"], ["cadence", "Cadence"]];
const ticked = of => [...of.querySelectorAll("input[name=stat]:checked")].map(b => b.value);

function draw() {
  if (!box) return;
  const { el, num } = t, ready = state.rides.filter(r => r.file), form = el("form", {}, head());
  form.addEventListener("submit", e => e.preventDefault());
  box.replaceChildren(form);
  const said = el("p", { id: "said" }); said.setAttribute("role", "status");

  if (!ready.length) {
    form.append(el("p", { textContent: "Strava doesn't let apps show other people the rides they fetch for you. Files you download from Strava yourself are yours to share, so a public page is made from those." }), ...adding(), said);
    return;
  }

  if (state.public) {
    const input = el("input", { type: "text", readOnly: true, value: link(), onclick: e => e.target.select() }); input.setAttribute("aria-label", "Link to the public page");
    form.append(el("div", { className: "live" }, el("strong", { textContent: `Public now, with ${num(state.live.rides)} ${state.live.rides === 1 ? "ride" : "rides"} and ${state.live.shown ? shown(state.live) : "no photos"}` }), input,
      el("div", { className: "acts" },
        el("button", { type: "button", className: "main-button", textContent: "Copy link", onclick: async e => { try { await navigator.clipboard.writeText(link()); e.target.textContent = "Copied"; } catch { input.select(); } } }),
        el("a", { className: "second", href: link(), target: "_blank", rel: "noopener", textContent: "Open" }),
        el("button", { type: "button", className: "link", textContent: "Stop sharing", onclick: () => act("stop") })),
      !t.site && /^(localhost$|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|\[)|\.local$/.test(location.hostname) ? el("p", { textContent: "This link only works at home. To share it, open the dashboard at its web address, or set DASHBOARD_PUBLIC_URL." }) : ""));
  }

  const last = kept || state.draft || state.live, chosen = last ? new Set(last.ids) : null;
  picks ||= new Set(last && last.photos || []);
  form.append(el("label", {}, el("span", { className: "name", textContent: "Page title" }), el("input", { type: "text", name: "title", maxLength: 90, value: last ? last.title : "Cycling in " + t.the(country) })));

  form.append(el("label", {}, el("span", { className: "name", textContent: "Introduction" }), el("textarea", { name: "about", rows: 3, maxLength: 4000, value: last && last.about || "", placeholder: "What was this trip about?" })));

  // Rides that aren't public on Strava start unticked
  const open_ = r => r.who === "everyone", list = el("div", { className: "rides" });
  for (const r of ready) list.append(el("label", {}, el("input", { type: "checkbox", name: "ride", value: r.id, checked: chosen ? chosen.has(r.id) || added.has(r.id) && open_(r) : open_(r) }),
    el("span", {}, r.name, el("span", { className: "quiet", textContent: "  " + t.day(r.local, { month: "short", day: "numeric", year: "numeric" }) + (open_(r) ? "" : r.who === "followers_only" ? ", followers only on Strava" : r.who === "only_me" ? ", private on Strava" : ", check that it's public") })),
    el("span", { className: "quiet", textContent: t.far(r.dist) })));
  const tally = el("span", { className: "quiet" }), boxes = () => [...list.querySelectorAll("input")];
  const count = () => { tally.textContent = num(boxes().filter(b => b.checked).length) + " of " + num(ready.length) + " chosen"; const old = form.querySelector("#shots"); if (old) old.replaceWith(photos()); compare(); };
  list.addEventListener("change", count); count();
  const missing = state.rides.length - ready.length;
  form.append(el("div", {}, el("div", { className: "row" }, el("span", { className: "name", textContent: "Rides" }), tally,
      el("button", { type: "button", className: "link", textContent: "All or none", onclick: () => { const on = boxes().some(b => !b.checked); boxes().forEach(b => { b.checked = on; }); count(); } })), list,
    missing ? el("details", { open: added.size > 0 }, el("summary", { textContent: `Add ${num(missing)} more ${missing === 1 ? "ride" : "rides"}` }), ...adding()) : ""));

  form.append(photos());
  const told = el("p", { hidden: true });    // which of your own words will be on the page
  const trim = el("select", { name: "trim" }, ...[[0, "Nothing"], [200, "At least 200 meters"], [500, "At least 500 meters"], [1000, "At least 1 kilometer"], [2000, "At least 2 kilometers"]].map(([v, x]) => el("option", { value: v, textContent: x })));
  trim.value = String(last ? last.trim : 500);
  form.append(el("label", {}, el("span", { className: "name", textContent: "Hide around each ride's start and finish" }), trim),
    el("label", { className: "pick" }, el("input", { type: "checkbox", name: "names", checked: last ? last.names : true }), "Show ride names"),
    el("label", { className: "pick" }, el("input", { type: "checkbox", name: "sound", checked: last && last.sound != null ? last.sound : true }), "Keep the sound in clips"),
    el("label", { className: "pick" }, el("input", { type: "checkbox", name: "prints", checked: last && last.prints != null ? last.prints : true }), "Let visitors make 3D prints of these rides"),
    el("label", { className: "pick" }, el("input", { type: "checkbox", name: "comments", checked: last && last.comments != null ? last.comments : true }), "Let visitors write comments. You approve each one before anyone sees it"),
    el("div", {}, el("span", { className: "name", textContent: "Ride statistics on the page" }), ...STATS.map(([k, text]) => el("label", { className: "pick" }, el("input", { type: "checkbox", name: "stat", value: k, checked: last && last.stats ? last.stats.includes(k) : true }), text))),
    el("p", { className: "quiet", textContent: "Statistics come from your own ride files, and leave out the hidden parts. Places where your rides often start or finish, like home, are always hidden for at least 1 kilometer around, on every ride. The dates of your rides are never on the page. Heights are, and so is the temperature, if your ride files have it." }), told);

  const wants = () => ({ title: form.elements.title.value, about: form.elements.about.value, sound: form.elements.sound.checked, ids: boxes().filter(b => b.checked).map(b => +b.value), names: form.elements.names.checked, trim: +trim.value, prints: form.elements.prints.checked, comments: form.elements.comments.checked, stats: ticked(form),
    photos: shots ? Object.entries(shots).filter(([id]) => boxes().some(b => b.checked && b.value === id)).flatMap(([, p]) => p.filter(x => picks.has(x))) : [...picks] });
  const make = el("button", { type: "button", onclick: () => act("build", wants()) });
  // A preview that no longer matches your choices can't be published: that would put the old version online
  const publish = el("button", { type: "button", className: "main-button", textContent: state.public ? "Publish the changes" : "Publish", onclick: () => act("publish") });
  const stale = el("p", { hidden: true, textContent: "You've changed something since this preview, and it isn't in it yet. Update the preview below, then publish." });
  compare = () => {
    const now = wants(), d = state.draft, set = a => [...a || []].map(String).sort().join();
    const same = d && now.title.trim() === d.title && now.names === d.names && now.trim === d.trim && now.prints === !!d.prints && now.comments === !!d.comments && set(now.stats) === set(d.stats) && now.about.trim() === (d.about || "").trim() && now.sound === (d.sound ?? true) && state.words === d.words && set(now.ids) === set(d.ids) && set(now.photos) === set(d.photos);
    const a = now.ids.filter(i => state.stories.includes(i)).length, b = state.captions.filter(x => picks.has(x)).length, parts = [a && `${num(a)} ${a === 1 ? "story" : "stories"}`, b && `${num(b)} ${b === 1 ? "caption" : "captions"}`].filter(Boolean);
    told.hidden = !parts.length; told.textContent = `The page will also have the ${parts.join(" and ")} you wrote for these rides.`;
    publish.hidden = !same; stale.hidden = !d || same;
    make.className = d && same ? "second" : "main-button"; make.textContent = d ? "Update the preview" : state.public ? "Make a preview of the changes" : "Make a preview";
  };
  form.addEventListener("input", () => compare());
  if (state.draft) form.append(el("div", { className: "live" }, el("strong", { textContent: "Your preview is ready. Only you can see it." }),
    el("p", { textContent: `It has ${num(state.draft.rides)} ${state.draft.rides === 1 ? "ride" : "rides"}${state.draft.shown ? ` and ${shown(state.draft)}` : ""}.${state.draft.left ? ` ${num(state.draft.left)} of the photos you chose ${state.draft.left === 1 ? "was" : "were"} taken where a ride is hidden, so ${state.draft.left === 1 ? "it's" : "they're"} left out.` : ""}${state.draft.failed ? ` ${num(state.draft.failed)} didn't load from Immich. Update the preview to try again.` : ""} Check that your home and anywhere else private is hidden.${state.draft.clips && state.draft.sound ? " Listen to the clips too." : ""} Once published, anyone with the link can see and download these routes${state.draft.shown ? " and photos" : ""}, and copies they save can't be taken back.` }),
    el("div", { className: "acts" }, el("a", { className: "second", href: link(true), target: "_blank", rel: "noopener", textContent: "Open the preview" }),
      publish), stale));
  form.append(el("div", { className: "acts" }, make), said);
  compare();
  const job = state.job;
  if (job && !job.over) watch(); else if (job && job.error) said.textContent = job.error;
}

// Rides without a file yet, each with its download link, and a place to drop the files
function adding() {
  const { el } = t, list = el("div", { className: "rides" });
  for (const r of state.rides.filter(r => !r.file)) list.append(el("div", { className: "get-ride" },
    el("span", {}, r.name, el("span", { className: "quiet", textContent: "  " + t.day(r.local, { month: "short", day: "numeric", year: "numeric" }) + ", " + t.far(r.dist) })),
    el("a", { href: `https://www.strava.com/activities/${r.id}/export_gpx`, target: "_blank", rel: "noopener noreferrer", textContent: "Download", onclick: e => { e.target.textContent = "Download again"; } })));
  const input = el("input", { type: "file", multiple: true, onchange: () => send(input.files) });
  const drop = el("label", { className: "drop" }, el("strong", { textContent: "Add the files you downloaded" }), el("span", { className: "quiet", textContent: "Drop them here, or click to choose. You can add several at once." }), input);
  drop.ondragover = e => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = e => { e.preventDefault(); drop.classList.remove("over"); send(e.dataTransfer.files); };
  return [el("p", { textContent: "Download the rides you want to share. You need to be signed in to Strava in this browser." }), list, drop];
}

async function send(files) {
  files = [...files]; if (!files.length) return;
  const f = box.querySelector("form").elements;
  if (f.title) kept = { title: f.title.value, about: f.about.value, sound: f.sound.checked, names: f.names.checked, trim: +f.trim.value, prints: f.prints.checked, comments: f.comments.checked, stats: ticked(box), ids: [...box.querySelectorAll("input[name=ride]:checked")].map(b => +b.value) };
  const had = new Set(state.rides.filter(r => r.file).map(r => r.id)); added = new Set();      // only new rides get ticked, never one you unticked
  let good = 0, elsewhere = 0; const bad = [];
  for (const [i, file] of files.entries()) {
    lock(`Adding ${i + 1} of ${files.length}`);
    try {
      const a = await t.api("/api/share/file?name=" + encodeURIComponent(file.name), { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file });
      if (!had.has(a.id)) added.add(a.id);
      a.country === country ? good++ : elsewhere++;
    } catch (e) { bad.push(file.name + ": " + e.message); }
    if (!box) return;
  }
  try { state = await t.api("/api/share?country=" + encodeURIComponent(country)); } catch {}
  if (!box) return;
  draw(); findShots();
  const rides = n => n === 1 ? "1 ride" : n + " rides", said = box.querySelector("#said");
  said.textContent = [good ? `Added ${rides(good)}.` : "", elsewhere ? `Added ${rides(elsewhere)} from another country.` : "", ...bad].filter(Boolean).join(" ");
  said.scrollIntoView({ block: "nearest" });
}

function lock(text) {
  for (const b of box.querySelectorAll("button:not(.link), input, select, textarea")) b.disabled = true;
  box.querySelector("#said").textContent = text;
}

async function act(what, more = {}) {
  kept = null;
  lock(what === "build" ? "Starting" : "One moment");
  try { state = await t.api("/api/share", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ country, do: what, ...more }) }); draw(); }
  catch (e) { if (!box) return; const said = box.querySelector("#said"); for (const b of box.querySelectorAll(":disabled")) b.disabled = false; said.textContent = e.message; }
}

function watch() {
  const j = state.job;
  lock(j.roads ? "Joining the roads" : j.photos ? `Adding photos and clips: ${t.num(j.done)} of ${t.num(j.total)}` : `Reading your rides: ${t.num(j.done)} of ${t.num(j.total)}`);
  timer = setTimeout(async () => {
    try { state = await t.api("/api/share?country=" + encodeURIComponent(country)); } catch { return box && watch(); }
    if (!box) return;
    if (state.job && !state.job.over) watch(); else { if (state.draft && !(state.job && state.job.error)) picks = null; draw(); if (box) box.querySelector("#said").scrollIntoView({ block: "nearest" }); }
  }, 1000);
}
