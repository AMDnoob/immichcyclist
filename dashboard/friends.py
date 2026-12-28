"""Who you rode with. Names come from the faces Immich knows in a ride's photos, plus the ones you add yourself.

This stays between you and the dashboard: it isn't sent to Strava, and public pages never include it."""
import json, os, threading

FILE = os.path.join(os.environ.get("SHARES_DIR", "/shares"), "friends.json")
lock = threading.Lock()


def load():
    try:
        with open(FILE, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    return {"rides": d.get("rides", {}), "me": d.get("me", [])}


def tidy(name):
    return " ".join(str(name).split())[:60]


def on_ride(saved, id, seen):
    """[{name, photos, added}] for one ride. seen: {name: photos they're in}"""
    mine, r = {n.casefold() for n in saved["me"]}, saved["rides"].get(str(id), {})
    gone, out = {n.casefold() for n in r.get("gone", [])} | mine, {}
    for name, n in seen.items():
        if name.casefold() not in gone:
            out[name.casefold()] = {"name": name, "photos": n, "added": False}
    for name in r.get("with", []):
        if name.casefold() not in mine:
            out.setdefault(name.casefold(), {"name": name, "photos": 0, "added": True})["added"] = True
    return sorted(out.values(), key=lambda x: (-x["photos"], x["name"].casefold()))


def change(id, do, name):
    """do: add or remove a friend on a ride, or say that a name is you (me), or isn't (notme)."""
    name = tidy(name)
    if not name:
        raise ValueError
    same = lambda n: n.casefold() == name.casefold()
    with lock:
        d = load()
        if do in ("me", "notme"):
            d["me"] = [n for n in d["me"] if not same(n)] + ([name] if do == "me" else [])
        elif do in ("add", "remove"):
            r = d["rides"].setdefault(str(int(id)), {})
            r["with"] = [n for n in r.get("with", []) if not same(n)] + ([name] if do == "add" else [])
            r["gone"] = [n for n in r.get("gone", []) if not same(n)] + ([name] if do == "remove" else [])
            if not r["with"] and not r["gone"]:
                del d["rides"][str(int(id))]
        else:
            raise ValueError
        os.makedirs(os.path.dirname(FILE), exist_ok=True)
        with open(FILE + ".new", "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(FILE + ".new", FILE)
    return d
