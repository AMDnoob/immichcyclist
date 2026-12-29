// Settings: copying photos to Immich, inviting friends, and your connection to Strava.
let box = null;
export function close() { if (box) { const b = box; box = null; b.remove(); } }

export function open(t) {
  close();
  const { api, post, el, num, me } = t, body = el("div");
  box = el("dialog", { id: "options" }, el("header", {}, el("h2", { textContent: "Settings" }), el("button", { type: "button", className: "link", textContent: "Close", onclick: close })), body);
  const mine = box, gone = () => box !== mine;
  box.addEventListener("close", () => { if (!gone()) close(); });
  document.body.append(box); box.showModal();
  const button = (text, act, className = "") => el("button", { type: "button", textContent: text, className, onclick: act });
  const wrong = () => el("p", { role: "alert" });
  const size = n => n > 1e12 ? num(n / 1e12, 1) + " TB" : n > 1e9 ? num(n / 1e9) + " GB" : num(Math.max(1, n / 1e6)) + " MB";

  // ---- copying photos to Immich
  function copies() {
    const part = el("section", {}, el("h3", { textContent: "Photos missing from Immich" }), el("p", { textContent: "Comparing Apple Photos with Immich. This can take a minute." })), head = part.firstChild, bad = wrong();
    let raws = false;
    async function draw() {
      let c; try { c = await api("/api/copy"); } catch (x) { return part.replaceChildren(head, el("p", { textContent: x.message })); }
      if (gone()) return;
      if (!c.can) return part.remove();
      if (c.running) {
        const text = c.phase === "checking" ? "Everything is copied. Immich is still reading the new photos, and dates and places get checked when it's done." : `${num(c.done)} of ${num(c.total)} copied. You can close this window, but keep the dashboard running.`;
        part.replaceChildren(head, el("p", { role: "status", textContent: text }), el("progress", { max: c.total || 1, value: c.done }), el("div", { className: "acts" }, button("Stop", async () => { await post("/api/copy", { do: "stop" }).catch(() => {}); draw(); })));
        return setTimeout(() => { if (!gone()) draw(); }, 4000);
      }
      const need = c.size + (raws ? c.pairsize : 0), fits = c.free == null || need < c.free * .95, tick = el("input", { type: "checkbox", checked: raws, onchange: e => { raws = e.target.checked; draw(); } });
      const kept = [c.error ? el("p", { role: "alert", textContent: c.error }) : "", c.done ? el("p", { textContent: `${num(c.done)} copied last time${c.failed ? `, but ${num(c.failed)} couldn't be, usually because the original is only in iCloud` : ""}.` }) : ""];
      if (!c.new && c.unchecked) kept.push(el("p", { textContent: `${num(c.unchecked)} copied photos still need their dates and places checked.` }), el("div", { className: "acts" }, button("Finish checking", async () => { try { await post("/api/copy", { do: "start" }); draw(); } catch (x) { bad.textContent = x.message; } }, "main-button")), bad);
      if (!c.new && !c.pairs) return part.replaceChildren(head, ...kept, el("p", { textContent: "None. Immich has every photo and video from your Apple Photos library, apart from screenshots, hidden items and shared albums." }));
      part.replaceChildren(head, ...kept,
        el("p", { textContent: c.new ? `${num(c.new)} ${c.new === 1 ? "item is" : "items are"} only in Apple Photos, ${num(c.videos)} of them ${c.videos === 1 ? "a video" : "videos"}. Copying them needs about ${size(c.size)}${c.free == null ? "" : `, and Immich's drive has ${size(c.free)} free`}.` : "Every photo is in Immich." }),
        el("p", { textContent: "Nothing gets deleted, and Apple Photos doesn't change. Dates, places, favorites, live photos and your edits come along. Screenshots, hidden items and shared albums don't." }),
        c.pairs ? el("label", {}, tick, el("span", { textContent: `Also add raw files for ${num(c.pairs)} photos Immich already has (about ${size(c.pairsize)})` })) : "",
        fits ? "" : el("p", { role: "alert", textContent: "There isn't enough room on Immich's drive." }),
        el("div", { className: "acts" }, c.new || raws ? el("button", { type: "button", className: "main-button", textContent: "Copy to Immich", disabled: !fits, onclick: async e => { e.target.disabled = true; bad.textContent = "Getting ready…"; try { await post("/api/copy", { do: "start", raws }); bad.textContent = ""; draw(); } catch (x) { bad.textContent = x.message; e.target.disabled = false; } } }) : ""), bad);
    }
    draw(); return part;
  }

  // ---- friends
  function friends() {
    const part = el("section", {}, el("h3", { textContent: "Friends on this dashboard" }), el("p", { textContent: "Loading…" })), head = part.firstChild, bad = wrong();
    function draw(d) {
      if (gone()) return;
      if (!d.can) return part.remove();
      const site = t.site || d.here, host = site.replace(/^https?:\/\//, "").replace(/:\d+$/, ""), row = p => {
        const act = async (on, sure) => { if (sure && !confirm(sure)) return; bad.textContent = ""; try { draw(await post("/api/riders", { id: p.id, on })); } catch (x) { bad.textContent = x.message; } };
        return el("li", {}, el("div", {}, el("strong", { textContent: p.name }), el("span", { className: "quiet", textContent: p.invited ? p.connected ? "Connected to Strava" : "Invited, hasn't connected Strava yet" : p.email })),
          p.invited ? button("Remove", () => act(false, p.connected ? `Remove ${p.name}? This disconnects their Strava, and deletes their rides, stories and tags from this dashboard. Their photos in Immich stay.` : "")) : button("Invite", () => act(true)));
      };
      part.replaceChildren(head, el("p", { textContent: "Friends sign in with their own account on your Immich, connect their own Strava, and see only their own rides and photos. You don't see theirs." }),
        d.people.length ? el("ul", { className: "people" }, ...d.people.map(row)) : el("p", { textContent: "Nobody else has an account on your Immich yet. In Immich, open Administration, then Users, and create one for each friend." }),
        d.people.some(p => p.invited && !p.connected) ? el("p", {}, "Send them this link: ", el("a", { href: site, textContent: site })) : "", bad,
        el("details", {}, el("summary", { textContent: "Before your first friend can connect" }), el("ol", {},
          el("li", {}, "Open ", el("a", { href: "https://www.strava.com/settings/api", target: "_blank", rel: "noopener", textContent: "your Strava API settings" }), "."),
          el("li", { textContent: `Change “Authorization Callback Domain” to ${host}` }),
          el("li", { textContent: "Raise the athlete limit from 1 to 10. Strava lets you do that yourself. You need a paid Strava subscription, and your friends don't." }))));
    }
    api("/api/riders").then(draw).catch(x => part.replaceChildren(head, el("p", { textContent: x.message }))); return part;
  }

  // ---- Strava
  function strava() {
    const bad = wrong(), again = button(me.owner ? "Connect Strava again" : "Connect again", async e => { e.target.disabled = true; try { await t.strava(); } catch (x) { bad.textContent = x.message; e.target.disabled = false; } });
    const part = el("section", {}, el("h3", { textContent: "Strava" }), el("p", { textContent: "New rides come in by themselves every 15 minutes. Connect again only if the dashboard says Strava needs it." }));
    const acts = el("div", { className: "acts" }, again);
    if (!me.owner) acts.append(button("Disconnect and delete my rides", async () => {
      if (!confirm("Disconnect Strava? This deletes your rides, stories and tags from this dashboard. Your photos in Immich and your rides on Strava stay.")) return;
      try { await post("/api/strava/leave"); t.left(); } catch (x) { bad.textContent = x.message; }
    }));
    part.append(acts, bad); return part;
  }

  body.append(...(me.owner ? [copies(), friends()] : []), ...(me.can ? [strava()] : []), me.owner ? "" : el("p", { className: "quiet", textContent: "The dashboard's owner can't open your rides here, but they're stored on their computer." }));
}
