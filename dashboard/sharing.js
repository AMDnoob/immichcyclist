// The owner's window for sharing a country: choose rides, look at a preview, publish, stop.
let box = null, country, t, state, timer;

export function close() { clearTimeout(timer); if (box) { box.remove(); box = null; } }

export async function open(where, helpers) {
  close();
  country = where; t = helpers;
  box = t.el("dialog", { id: "sharing" }); box.setAttribute("aria-label", "Share your rides");
  box.addEventListener("close", close);
  document.body.append(box);
  box.append(t.el("form", {}, head(), t.el("p", { textContent: "Looking for your rides" })));
  box.showModal();
  try { state = await t.api("/api/share?country=" + encodeURIComponent(country)); draw(); }
  catch (e) { if (box) box.querySelector("p").textContent = e.message; }
}

const head = () => t.el("div", { className: "row" }, t.el("h2", { textContent: "Share your rides in " + t.the(country) }), t.el("button", { type: "button", className: "link", textContent: "Close", onclick: close }));
const link = draft => location.origin + "/share/" + state.id + (draft ? "?draft" : "");

function draw() {
  if (!box) return;
  const { el, num } = t, ready = state.rides.filter(r => r.file), form = el("form", {}, head());
  form.addEventListener("submit", e => e.preventDefault());
  box.replaceChildren(form);
  const said = el("p", { id: "said" }); said.setAttribute("role", "status");

  if (!ready.length) {
    form.append(el("p", { textContent: state.export ? "None of these rides are in your Strava download. If they're newer than the download, get a new one."
      : "Strava doesn't let apps show other people the rides they fetch for you. The files you download from Strava yourself are yours to share, so a public page is made from those." }),
      el("ol", {}, el("li", {}, "On the Strava website, open ", el("strong", { textContent: "Settings" }), ", then ", el("strong", { textContent: "My Account" }), "."),
        el("li", {}, "Under Download your account, choose ", el("strong", { textContent: "Get Started" }), ", then ", el("strong", { textContent: "Request download" }), ". Take care on that page: it can also delete your account."),
        el("li", { textContent: "Strava emails you a link, usually within a few hours. Download the file, then add it to the dashboard as described in the setup notes." })));
    return;
  }

  if (state.public) {
    const input = el("input", { type: "text", readOnly: true, value: link(), onclick: e => e.target.select() }); input.setAttribute("aria-label", "Link to the public page");
    form.append(el("div", { className: "live" }, el("strong", { textContent: `Public now, with ${num(state.live.rides)} ${state.live.rides === 1 ? "ride" : "rides"}` }), input,
      el("div", { className: "acts" },
        el("button", { type: "button", className: "main-button", textContent: "Copy link", onclick: async e => { try { await navigator.clipboard.writeText(link()); e.target.textContent = "Copied"; } catch { input.select(); } } }),
        el("a", { className: "second", href: link(), target: "_blank", rel: "noopener", textContent: "Open" }),
        el("button", { type: "button", className: "link", textContent: "Stop sharing", onclick: () => act("stop") }))));
  }

  const last = state.draft || state.live, chosen = last ? new Set(last.ids) : null;
  form.append(el("label", {}, el("span", { className: "name", textContent: "Page title" }), el("input", { type: "text", name: "title", maxLength: 90, value: last ? last.title : "Cycling in " + t.the(country) })));

  // Rides that aren't public on Strava start unticked
  const open_ = r => r.who === "everyone", list = el("div", { className: "rides" });
  for (const r of ready) list.append(el("label", {}, el("input", { type: "checkbox", name: "ride", value: r.id, checked: chosen ? chosen.has(r.id) : open_(r) }),
    el("span", {}, r.name, el("span", { className: "quiet", textContent: "  " + t.day(r.local, { month: "short", day: "numeric", year: "numeric" }) + (open_(r) ? "" : r.who === "followers_only" ? ", followers only on Strava" : r.who === "only_me" ? ", private on Strava" : ", check that it's public") })),
    el("span", { className: "quiet", textContent: t.far(r.dist) })));
  const tally = el("span", { className: "quiet" }), boxes = () => [...list.querySelectorAll("input")];
  const count = () => { tally.textContent = num(boxes().filter(b => b.checked).length) + " of " + num(ready.length) + " chosen"; };
  list.addEventListener("change", count); count();
  const missing = state.rides.length - ready.length;
  form.append(el("div", {}, el("div", { className: "row" }, el("span", { className: "name", textContent: "Rides" }), tally,
      el("button", { type: "button", className: "link", textContent: "All or none", onclick: () => { const on = boxes().some(b => !b.checked); boxes().forEach(b => { b.checked = on; }); count(); } })), list,
    missing ? el("p", { className: "quiet", textContent: `${num(missing)} more ${missing === 1 ? "ride isn't" : "rides aren't"} in your Strava download from ${t.day(state.export, { month: "long", day: "numeric", year: "numeric" })}.` }) : ""));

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

function lock(text) {
  for (const b of box.querySelectorAll("button:not(.link), input, select")) b.disabled = true;
  box.querySelector("#said").textContent = text;
}

async function act(what, more = {}) {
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
