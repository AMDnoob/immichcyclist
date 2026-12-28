// The owner's window for sharing a country: choose rides, look at a preview, publish, stop.
let box = null, country, t, state, timer, kept, added;

export function close() { clearTimeout(timer); if (box) { box.remove(); box = null; } }

export async function open(where, helpers) {
  close();
  country = where; t = helpers; kept = null; added = new Set();
  box = t.el("dialog", { id: "sharing" }); box.setAttribute("aria-label", "Share your rides");
  box.addEventListener("close", close);
  document.body.append(box);
  box.append(t.el("form", {}, head(), t.el("p", { textContent: "Looking for your rides" })));
  box.showModal();
  try { state = await t.api("/api/share?country=" + encodeURIComponent(country)); draw(); }
  catch (e) { if (box) box.querySelector("p").textContent = e.message; }
}

const head = () => t.el("div", { className: "row" }, t.el("h2", { textContent: "Share your rides in " + t.the(country) }), t.el("button", { type: "button", className: "link", textContent: "Close", onclick: close }));
// The link to share is the dashboard's public address. A preview stays at this address, where you're signed in.
const link = draft => (!draft && t.site || location.origin) + "/share/" + state.id + (draft ? "?draft" : "");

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
    form.append(el("div", { className: "live" }, el("strong", { textContent: `Public now, with ${num(state.live.rides)} ${state.live.rides === 1 ? "ride" : "rides"}` }), input,
      el("div", { className: "acts" },
        el("button", { type: "button", className: "main-button", textContent: "Copy link", onclick: async e => { try { await navigator.clipboard.writeText(link()); e.target.textContent = "Copied"; } catch { input.select(); } } }),
        el("a", { className: "second", href: link(), target: "_blank", rel: "noopener", textContent: "Open" }),
        el("button", { type: "button", className: "link", textContent: "Stop sharing", onclick: () => act("stop") })),
      !t.site && /^(localhost$|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|\[)|\.local$/.test(location.hostname) ? el("p", { textContent: "This link only works at home. To share it, open the dashboard at its web address, or set DASHBOARD_PUBLIC_URL." }) : ""));
  }

  const last = kept || state.draft || state.live, chosen = last ? new Set(last.ids) : null;
  form.append(el("label", {}, el("span", { className: "name", textContent: "Page title" }), el("input", { type: "text", name: "title", maxLength: 90, value: last ? last.title : "Cycling in " + t.the(country) })));

  // Rides that aren't public on Strava start unticked
  const open_ = r => r.who === "everyone", list = el("div", { className: "rides" });
  for (const r of ready) list.append(el("label", {}, el("input", { type: "checkbox", name: "ride", value: r.id, checked: chosen ? chosen.has(r.id) || added.has(r.id) && open_(r) : open_(r) }),
    el("span", {}, r.name, el("span", { className: "quiet", textContent: "  " + t.day(r.local, { month: "short", day: "numeric", year: "numeric" }) + (open_(r) ? "" : r.who === "followers_only" ? ", followers only on Strava" : r.who === "only_me" ? ", private on Strava" : ", check that it's public") })),
    el("span", { className: "quiet", textContent: t.far(r.dist) })));
  const tally = el("span", { className: "quiet" }), boxes = () => [...list.querySelectorAll("input")];
  const count = () => { tally.textContent = num(boxes().filter(b => b.checked).length) + " of " + num(ready.length) + " chosen"; };
  list.addEventListener("change", count); count();
  const missing = state.rides.length - ready.length;
  form.append(el("div", {}, el("div", { className: "row" }, el("span", { className: "name", textContent: "Rides" }), tally,
      el("button", { type: "button", className: "link", textContent: "All or none", onclick: () => { const on = boxes().some(b => !b.checked); boxes().forEach(b => { b.checked = on; }); count(); } })), list,
    missing ? el("details", { open: added.size > 0 }, el("summary", { textContent: `Add ${num(missing)} more ${missing === 1 ? "ride" : "rides"}` }), ...adding()) : ""));

  const trim = el("select", { name: "trim" }, ...[[0, "Nothing"], [200, "At least 200 meters"], [500, "At least 500 meters"], [1000, "At least 1 kilometer"], [2000, "At least 2 kilometers"]].map(([v, x]) => el("option", { value: v, textContent: x })));
  trim.value = String(last ? last.trim : 500);
  form.append(el("label", {}, el("span", { className: "name", textContent: "Hide around each ride's start and finish" }), trim),
    el("label", { className: "pick" }, el("input", { type: "checkbox", name: "names", checked: last ? last.names : true }), "Show ride names"),
    el("p", { className: "quiet", textContent: "Places where your rides often start or finish, like home, are always hidden for at least 1 kilometer around, on every ride. Dates, times, speeds, photos and heart rate are never on the page." }));

  const make = el("button", { type: "button", className: state.draft ? "second" : "main-button", textContent: state.draft ? "Update the preview" : "Make a preview", onclick: () => act("build", {
    title: form.elements.title.value, ids: boxes().filter(b => b.checked).map(b => +b.value), names: form.elements.names.checked, trim: +trim.value }) });
  if (state.draft) form.append(el("div", { className: "live" }, el("strong", { textContent: "Your preview is ready. Only you can see it." }),
    el("p", { textContent: `It has ${num(state.draft.rides)} ${state.draft.rides === 1 ? "ride" : "rides"}. Check that your home and anywhere else private is hidden. Once published, anyone with the link can see and download these routes, and copies they save can't be taken back.` }),
    el("div", { className: "acts" }, el("a", { className: "second", href: link(true), target: "_blank", rel: "noopener", textContent: "Open the preview" }),
      el("button", { type: "button", className: "main-button", textContent: state.public ? "Publish the changes" : "Publish", onclick: () => act("publish") }))));
  form.append(el("div", { className: "acts" }, make), said);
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
  if (f.title) kept = { title: f.title.value, names: f.names.checked, trim: +f.trim.value, ids: [...box.querySelectorAll("input[name=ride]:checked")].map(b => +b.value) };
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
  draw();
  const rides = n => n === 1 ? "1 ride" : n + " rides", said = box.querySelector("#said");
  said.textContent = [good ? `Added ${rides(good)}.` : "", elsewhere ? `Added ${rides(elsewhere)} from another country.` : "", ...bad].filter(Boolean).join(" ");
  said.scrollIntoView({ block: "nearest" });
}

function lock(text) {
  for (const b of box.querySelectorAll("button:not(.link), input, select")) b.disabled = true;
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
  lock(j.roads ? "Joining the roads" : `Reading your rides: ${t.num(j.done)} of ${t.num(j.total)}`);
  timer = setTimeout(async () => {
    try { state = await t.api("/api/share?country=" + encodeURIComponent(country)); } catch { return box && watch(); }
    if (!box) return;
    if (state.job && !state.job.over) watch(); else { draw(); if (box) box.querySelector("#said").scrollIntoView({ block: "nearest" }); }
  }, 1000);
}
