// Comments on your shared pages: read them, approve or delete them, and answer.
let box = null;
export function close() { if (box) { const b = box; box = null; b.remove(); } }

export function open(state, t) {
  close();
  const { el, num, post, the, changed } = t, body = el("div");
  box = el("dialog", { id: "options" }, el("header", {}, el("h2", { textContent: "Comments" }), el("button", { type: "button", className: "link", textContent: "Close", onclick: close })), body);
  const mine = box; let answering = null, deleting = null;
  box.addEventListener("close", () => { if (box === mine) close(); });
  document.body.append(box); box.showModal();
  const button = (text, act, className = "") => el("button", { type: "button", textContent: text, className, onclick: act }), bad = el("p", { role: "alert", hidden: true });
  const day = at => new Date(at * 1000).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });

  async function act(country, c, what, text) {
    for (const b of body.querySelectorAll("button, textarea")) b.disabled = true;
    try { state = await post("/api/comments", { country, id: c.id, do: what, text }); answering = deleting = null; bad.hidden = true; changed(state); } catch (x) { bad.textContent = x.message; bad.hidden = false; }
    if (box === mine) draw();
  }
  function one(page, c) {
    const li = el("li", { className: c.ok ? "" : "new" }, c.photo && page.page ? el("img", { src: `/share/${page.page}/p/${c.photo}s.jpg`, alt: "The photo this is about", loading: "lazy", onerror: e => e.target.remove() }) : "",
      el("p", {}, el("strong", { textContent: c.mine ? "You" : c.name }), el("span", { textContent: `  ${day(c.at)}, ${c.about ? "about " + c.about : "about the whole page"}` })), el("p", { className: "words", textContent: c.text }));
    if (answering === c.id) {
      const words = el("textarea", { rows: 3, maxLength: 1000 }); words.setAttribute("aria-label", "Your reply");
      li.append(words, el("div", { className: "acts" }, button(c.ok ? "Send reply" : "Approve and reply", () => act(page.country, c, "reply", words.value), "main-button"), button("Cancel", () => { answering = null; draw(); }, "link")));
      setTimeout(() => words.focus());
    } else if (deleting === c.id) li.append(el("p", { textContent: "Delete this comment for good? Replies to it go too." }), el("div", { className: "acts" }, button("Delete", () => act(page.country, c, "delete"), "main-button"), button("Keep it", () => { deleting = null; draw(); }, "link")));
    else li.append(el("div", { className: "acts" }, c.ok ? "" : button("Approve", () => act(page.country, c, "approve"), "main-button"), c.mine ? "" : button("Reply", () => { answering = c.id; deleting = null; draw(); }), button("Delete", () => { deleting = c.id; answering = null; draw(); }, "link")));
    return li;
  }
  function draw() {
    const all = state.pages.flatMap(p => p.comments.map(c => [p, c])), fresh = all.filter(([, c]) => !c.ok);
    body.replaceChildren(bad, ...(all.length ? [] : [el("p", { textContent: "Nobody has written anything yet." })]),
      ...(fresh.length ? [el("h3", { textContent: "Waiting for you" }), el("p", { textContent: "Only you can see these until you approve them." }), el("ul", { className: "talk" }, ...fresh.map(([p, c]) => one(p, c)))] : []),
      ...state.pages.filter(p => p.comments.some(c => c.ok)).flatMap(p => [el("h3", { textContent: "Rides in " + the(p.country) }), p.page ? "" : el("p", { textContent: "This page isn't shared right now. Its comments come back if you share it again." }), el("ul", { className: "talk" }, ...p.comments.filter(c => c.ok).map(c => one(p, c)))]));
  }
  draw();
}
