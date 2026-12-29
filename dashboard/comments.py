"""What visitors write on shared pages.

Nothing a visitor writes is public until the owner approves it. Only a name and the words are kept: no address, no email.
Comments are kept per country, by Strava's number for the ride, so they stay when a page is updated or shared again."""
import json, os, re, secrets, threading, time, unicodedata
import shares

NAME, TEXT = 40, 1000                    # letters, at most
AN_HOUR, A_DAY, WAITING, MOST = 6, 60, 200, 5000      # from one visitor, from everyone, unread on one page, and in all on one page
lock = threading.RLock()
asked = []                               # (when, visitor), only in memory


class CommentError(Exception):
    """Something to tell the person who wrote it."""


def path():
    return os.path.join(shares.HOME, "comments.json")


def load():
    try:
        with open(path(), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def store(d):
    os.makedirs(shares.HOME, exist_ok=True)
    with open(path() + ".new", "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(path() + ".new", path())


def tidy(text, most, lines=False):
    """Plain words: no control or direction-changing characters, and no walls of empty lines."""
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(c for c in unicodedata.normalize("NFC", text) if c == "\n" or c == "\u200d" or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"))
    text = re.sub(r"([\u0300-\u036f]{3})[\u0300-\u036f]+", r"\1", text)         # letters stacked with dozens of accents
    text = re.sub(r"[^\S\n]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", re.sub(r"\n{3,}", "\n\n", text)) if lines else text.replace("\n", " ")
    text = text.strip()
    if len(text) > most:
        raise CommentError(f"That's too long. Use up to {most} characters.")
    return text


def open_page(id, draft=False):
    """(country, what's on the page) if this page takes comments, or None."""
    share = shares.index().get(id)
    page = share and (share.get("draft") if draft else share.get("public") and share.get("live"))
    return (share["country"], page) if page and page.get("comments") and "order" in page else None


def public(id, draft=False):
    """The approved comments of a page, oldest first, with rides by their place in the page's list. None: comments are off."""
    at = open_page(id, draft)
    if not at:
        return None
    country, page = at
    spot, out = {ride: n for n, ride in enumerate(page["order"])}, []
    for c in load().get(country, []):
        if c["ok"] and (c["ride"] is None or c["ride"] in spot):                # a ride that's no longer on the page keeps its comments to itself
            out.append({"id": c["id"], "ride": spot.get(c["ride"]), "photo": c.get("photo"), "name": c["name"], "text": c["text"], "day": time.strftime("%Y-%m-%d", time.gmtime(c["at"])), "to": c.get("to"), "mine": bool(c.get("mine"))})
    return out


def add(id, want, visitor):
    """A visitor's comment. It waits for the owner."""
    at = open_page(id)
    if not at:
        raise CommentError("This page doesn't take comments anymore.")
    country, page = at
    if want.get("web"):                                                         # a field people never see. Only programs fill it in
        return
    name, text = tidy(want.get("name"), NAME), tidy(want.get("text"), TEXT, True)
    if not name or not text:
        raise CommentError("Write your name and a comment.")
    ride, photo = want.get("ride"), want.get("photo")
    if ride is not None:
        if type(ride) is not int or not 0 <= ride < len(page["order"]):
            raise ValueError
        ride = page["order"][ride]
    if photo is not None and (ride is None or not re.fullmatch(r"[0-9a-f]{12}", str(photo)) or not shares.page(id, f"p/{photo}s.jpg", False, True)):
        raise ValueError
    now = time.time()
    with lock:
        asked[:] = [a for a in asked if a[0] > now - 86400]
        d = load()
        mine = d.setdefault(country, [])
        if any(not c["ok"] and c["text"] == text and c["name"] == name and c["ride"] == ride for c in mine):      # sent twice by accident
            return
        if sum(w == visitor and t > now - 3600 for t, w in asked) >= AN_HOUR:
            raise CommentError("You've written a few already. Try again in an hour.")
        if len(asked) >= A_DAY or sum(not c["ok"] for c in mine) >= WAITING or len(mine) >= MOST:
            raise CommentError("Lots of comments are waiting to be read. Try again tomorrow.")
        asked.append((now, visitor))
        mine.append({"id": secrets.token_hex(6), "ride": ride, "photo": photo, "name": name, "text": text, "at": round(now), "ok": False})
        store(d)


def listed(names):
    """For the owner: every comment, by country, the newest first. names: {ride: name}"""
    pages, where, out = shares.index(), {}, []
    for id, s in pages.items():
        where[s["country"]] = id if s.get("public") else None
    for country, all_ in load().items():
        if all_:
            out.append({"country": country, "page": where.get(country), "comments": [{**c, "about": names.get(c["ride"], "")} for c in reversed(all_)]})
    return {"waiting": sum(not c["ok"] for p in out for c in p["comments"]), "pages": out}


def change(country, id, do, text=None):
    """The owner's answer to a comment: approve, delete, or reply, which also approves it."""
    with lock:
        d = load()
        mine = d.get(country, [])
        c = next(c for c in mine if c["id"] == id)
        if do == "delete":
            d[country] = [x for x in mine if x["id"] != id and x.get("to") != id]
        elif do == "approve":
            c["ok"] = True
        elif do == "reply":
            text = tidy(text, TEXT, True)
            if not text:
                raise CommentError("Write a reply first.")
            c["ok"] = True
            mine.append({"id": secrets.token_hex(6), "ride": c["ride"], "photo": c.get("photo"), "name": "", "text": text, "at": round(time.time()), "ok": True, "mine": True, "to": c.get("to") or c["id"]})
        else:
            raise ValueError
        store(d)
