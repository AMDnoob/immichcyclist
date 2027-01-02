"""immichcyclist: your Strava rides on a map, with the photos you took along the way.

Photos come from Immich, an Apple Photos library, or both. With Immich, sign-in uses your Immich account,
and only the Immich user whose rides these are, and friends they invite, can open the dashboard. Friends get their own (see riders.py).
Without Immich, there's one password.
"""
import base64, bisect, gzip, hashlib, hmac, html, http.client, io, json, math, os, re, secrets, shutil, threading, time
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlencode, urlsplit
import numpy as np
import requests
from PIL import Image, ImageOps
import apple, comments, copying, landcover, friends, landmarks, prints, riders, shares, stories

IMMICH = os.environ.get("IMMICH_URL", "http://immich-server:2283").strip().rstrip("/")
IMMICH = IMMICH and IMMICH + "/api"                                       # empty when only Apple Photos is used
RIDER = os.environ.get("RIDER", "")                                       # set when this process belongs to one of the friends in riders.py
SYNC = os.environ.get("SYNC_URL", "").rstrip("/")                         # the container that gets rides from Strava
PASSWORD = os.environ.get("DASHBOARD_PASSWORD", "") if not IMMICH else ""  # for signing in without Immich
STATE = os.environ.get("STATE_DIR", "/state")
WEB = os.environ.get("WEB_DIR", "/web")
PORT = int(os.environ.get("PORT", "3033"))
PUBLIC_SITE = os.environ.get("DASHBOARD_PUBLIC_URL", "").rstrip("/")      # used in the links you share
PUBLIC_IMMICH = os.environ.get("IMMICH_PUBLIC_URL", "").rstrip("/")      # used for "Open in Immich" when visiting over https
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
RAW = {".orf", ".arw", ".cr2", ".cr3", ".nef", ".raf", ".dng", ".rw2"}
MIME = {".html": "text/html; charset=utf-8", ".css": "text/css", ".js": "text/javascript", ".woff2": "font/woff2", ".png": "image/png", ".mjs": "text/javascript", ".svg": "image/svg+xml"}
CSP = ("default-src 'self'; img-src 'self' data: blob: https://tile.openstreetmap.org; media-src 'self' blob:; worker-src 'self' blob:; "
       "connect-src 'self' data: blob: https://tiles.mapterhorn.com https://tiles.maps.eox.at; style-src 'self' 'unsafe-inline'; "
       "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
lock = threading.Lock()
sessions, failures = {}, []      # failures: (time, email)
places = {}                       # ride id -> country
photos = {"at": 0, "list": [], "all": [], "busy": False}
pending = {}                      # waiting for Strava: state -> (who, until)
merged = {"key": None, "list": []}


def load(name, default):
    try:
        with open(os.path.join(STATE, name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def load_track(id):
    try:
        with gzip.open(os.path.join(STATE, f"tracks/{id}.json.gz"), "rt") as f:
            return json.load(f)
    except (OSError, ValueError, EOFError):
        return load(f"tracks/{id}.json", None)


def utc(s):
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def meters(a, b):
    p = math.radians((a[0] + b[0]) / 2)
    return 111200 * math.hypot(a[0] - b[0], ((a[1] - b[1] + 180) % 360 - 180) * math.cos(p))


def auth(token):
    return {"Authorization": "Bearer " + token}


def sealed(until):
    """Proof that this dashboard gave out a sign-in. Changing the password ends every sign-in."""
    return hmac.new(hashlib.sha256(shares.secret() + PASSWORD.encode()).digest(), until.encode(), hashlib.sha256).hexdigest()


def right(a, b):
    """A photo's time, corrected for a camera whose clock was off."""
    when = a["when"]
    for model, start, end, add in b:
        if a["camera"].strip() == model.strip() and start <= when < end:
            return when + add
    return when


def allowed(token):
    """True only for a working Immich sign-in that belongs to the owner of these rides."""
    if not token:
        return False
    if not IMMICH:
        until, _, mark = token.partition(".")
        return bool(PASSWORD) and until.isdigit() and int(until) > time.time() and hmac.compare_digest(mark, sealed(until))
    who, owner = whose(token), load("dashboard.json", {}).get("owner")
    return bool(who) and who == (RIDER or owner)


def whose(token):
    """The Immich user a sign-in belongs to, or None."""
    if not token or not IMMICH:
        return None
    with lock:
        until, who = sessions.get(token, (0, None))
    if until > time.time():
        return who
    r = requests.get(IMMICH + "/users/me", headers=auth(token), timeout=15)
    who = r.json().get("id") if r.status_code == 200 else None
    if not who or not re.fullmatch(UUID, who):
        return None
    with lock:
        if len(sessions) > 1000:
            sessions.clear()
        sessions[token] = (time.time() + 300, who)
    return who


def guest(token):
    """The Immich user id of an invited friend, or None. The owner isn't a guest."""
    if RIDER:
        return None
    who = whose(token)
    return who if who and who != load("dashboard.json", {}).get("owner") and who in riders.load() else None


def tell_sync(what, **data):
    """Talks to the part that knows the Strava keys. Returns (worked, answer)."""
    try:
        with open(os.environ.get("SYNC_KEY_FILE") or os.path.join(STATE, "key.json")) as f:
            key = json.load(f)
    except (OSError, ValueError):
        raise requests.RequestException("the Strava part isn't ready")
    r = requests.post(f"{SYNC}/{what}", json=data, headers={"X-Key": key}, timeout=60)
    try:
        d = r.json()
    except ValueError:
        d = {}
    return r.status_code == 200, d


def immich_items(token, trash=False):
    """Everything in Immich that isn't hidden, as Immich describes it."""
    page = 1
    while page:
        want = {"withExif": True, "withPeople": True, "size": 1000, "page": page, **({"withDeleted": True} if trash else {})}
        r = requests.post(IMMICH + "/search/metadata", headers=auth(token), json=want, timeout=120)
        r.raise_for_status()
        a = r.json()["assets"]
        for x in a["items"]:
            if x.get("visibility") not in ("hidden", "locked") and (trash or not x.get("isTrashed")):
                yield x
        page = int(a["nextPage"]) if a.get("nextPage") else None


def fetch_photos(token, trash=False, plain=False):
    """Immich's photos, in this dashboard's own words. plain: with the times as they are, even where a camera's clock was off."""
    clocks, out = [] if plain else load("dashboard.json", {}).get("clocks", []), []
    for x in immich_items(token, trash):
        e = x.get("exifInfo") or {}
        when = right({"when": utc(x["fileCreatedAt"]), "camera": e.get("model") or ""}, clocks)
        base, ext = os.path.splitext(x["originalFileName"])
        out.append({"id": x["id"], "when": when, "lat": e.get("latitude"), "lon": e.get("longitude"), "video": x["type"] == "VIDEO", "edited": x.get("updatedAt"),
                    "base": base.lower(), "raw": ext.lower() in RAW, "camera": e.get("model") or "", "w": e.get("exifImageWidth") or 0, "h": e.get("exifImageHeight") or 0, "size": e.get("fileSizeInByte") or 0,
                    "people": sorted({friends.tidy(q["name"]) for q in x.get("people") or [] if q.get("name") and not q.get("isHidden")})})
    return out


def without_raw(out):
    """Leaves out a raw file that has a finished picture beside it."""
    jpgs = {}
    for p in out:
        if not p["raw"]:
            jpgs.setdefault(p["base"], []).append(p["when"])
    out = [p for p in out if not (p["raw"] and any(abs(t - p["when"]) < 3 for t in jpgs.get(p["base"], [])))]
    return sorted(out, key=lambda p: p["when"])


def all_photos(token):
    """Every photo, from Immich, Apple Photos or both. One that's in both counts once."""
    own = apple.photos()
    seen = immich_photos(token) if IMMICH else []
    if not own:
        return seen
    clocks, times = load("dashboard.json", {}).get("clocks", []), [(r["start"], r["end"]) for r in rides_sorted()]
    key = (id(seen), id(own), json.dumps(clocks), len(times))
    with lock:
        if merged["key"] == key:
            return merged["list"]
    with lock:
        every = photos["all"]
    mine = apple.on_time([dict(p, when=right(p, clocks)) for p in own], every, times)
    out = apple.merge(seen, without_raw(mine))
    with lock:
        merged.update(key=key, list=out, of=(seen, own))                       # "of" keeps both lists alive, so their ids stay theirs
    return out


def photo_of(token, id, small=False):
    """A photo as a JPEG or WebP, wherever it's from. None if there isn't one."""
    if apple.find(id):
        return apple.picture(id, small)
    if not IMMICH:
        return None
    r = requests.get(f"{IMMICH}/assets/{id}/thumbnail?size={'thumbnail' if small else 'preview'}", headers=auth(token), timeout=60)
    return r.content if r.status_code == 200 else None


def immich_photos(token):
    """The list from Immich, kept for 10 minutes. An older list is used while a new one loads."""
    with lock:
        fresh, have = time.time() - photos["at"] < 600, bool(photos["at"])
        mine = not fresh and not photos["busy"]
        if mine:
            photos["busy"] = True

    def work():
        try:
            new = fetch_photos(token)
            with lock:
                photos.update(at=time.time(), list=without_raw(new), all=new)
        finally:
            with lock:
                photos["busy"] = False
    if mine:
        if have:
            threading.Thread(target=work, daemon=True).start()
        else:
            work()
    elif not have:
        for _ in range(240):
            time.sleep(0.5)
            with lock:
                if photos["at"] or not photos["busy"]:
                    break
    with lock:
        return photos["list"]


def to_copy(token):
    """What copying.py would copy: (photos only in Apple Photos, photos whose raw file isn't in Immich, all Apple photos)"""
    there = fetch_photos(token, trash=True, plain=True)
    own = apple.on_time(apple.photos(), there, [(r["start"], r["end"]) for r in rides_sorted()])
    return (*copying.missing(own, there), own)


counted = {"at": 0}


def copy_status(token, look=True):
    if RIDER or not IMMICH or not apple.photos():
        return {"can": False}
    out = {"can": True, "unchecked": copying.unchecked(), **{k: copying.state[k] for k in ("running", "phase", "done", "total", "failed", "error")}}
    if look and not out["running"]:
        with lock:
            old = time.time() - counted["at"] > 60
        if old:
            new, pairs, _ = to_copy(token)
            r = requests.get(IMMICH + "/server/storage", headers=auth(token), timeout=20)
            with lock:
                counted.update(at=time.time(), new=len(new), videos=sum(p["video"] for p in new), pairs=len(pairs), pairsize=len(pairs) * 20_000_000,
                               size=sum(p["size"] * 1.15 for p in new), free=r.json().get("diskAvailableRaw") if r.status_code == 200 else None)
        out.update({k: counted.get(k) for k in ("new", "videos", "pairs", "pairsize", "size", "free")})
    return out


def copy_start(token, raws):
    new, pairs, own = to_copy(token)

    def done(id, ids):                         # a caption moves along with its photo
        text = stories.load()["photos"].get(id)
        if text:
            for x in ids:
                stories.change("photos", x, text)
        counted["at"] = 0
        with lock:
            if photos["at"] and time.time() - photos["at"] > 300:
                photos["at"] = 1
    if SYNC and not tell_sync("hold", on=True)[0]:                             # places come from a photo's time, so they wait until that's right
        raise requests.RequestException
    copying.start(IMMICH, token, new, pairs if raws else [], lambda: immich_items(token), own, done, lambda: SYNC and tell_sync("hold", on=False))


def shapes(name="countries.json"):
    """Country outlines (Natural Earth, as TopoJSON): [(name, box, rings)]"""
    with open(os.path.join(WEB, name)) as f:
        topo = json.load(f)
    (sx, sy), (tx, ty) = topo["transform"]["scale"], topo["transform"]["translate"]
    arcs = []
    for arc in topo["arcs"]:
        x = y = 0
        pts = []
        for dx, dy in arc:
            x += dx; y += dy
            pts.append((x * sx + tx, y * sy + ty))
        arcs.append(pts)
    out = []
    for g in topo["objects"]["countries"]["geometries"]:
        polygons = [g["arcs"]] if g["type"] == "Polygon" else g["arcs"] if g["type"] == "MultiPolygon" else []
        for polygon in polygons:
            rings = []
            for ring in polygon:
                pts = []
                for i in ring:
                    pts += arcs[i] if i >= 0 else arcs[~i][::-1]
                rings.append(pts)
            xs, ys = [p[0] for p in rings[0]], [p[1] for p in rings[0]]
            out.append((NAMES.get(g["properties"]["name"], g["properties"]["name"]), (min(xs), min(ys), max(xs), max(ys)), rings))
    return out


NAMES = {"United States of America": "United States", "Czechia": "Czech Republic", "Dominican Rep.": "Dominican Republic", "Bosnia and Herz.": "Bosnia and Herzegovina",
         "Macedonia": "North Macedonia", "Faeroe Is.": "Faroe Islands", "Solomon Is.": "Solomon Islands", "Cayman Is.": "Cayman Islands", "Marshall Is.": "Marshall Islands"}


def country(lat, lon, world):
    near = (1.0, None)
    for name, (x0, y0, x1, y1), rings in world:
        if not (x0 - 1 <= lon <= x1 + 1 and y0 - 1 <= lat <= y1 + 1):
            continue
        inside = False
        for ring in rings:
            for (ax, ay), (bx, by) in zip(ring, ring[1:]):
                if (ay > lat) != (by > lat) and lon < (bx - ax) * (lat - ay) / (by - ay) + ax:
                    inside = not inside
        if inside:
            return name
        d = min(math.hypot((x - lon) * math.cos(math.radians(lat)), y - lat) for x, y in rings[0])      # just off a simplified coast
        near = min(near, (d, name), key=lambda n: n[0])
    return near[1] or "Elsewhere"


def decode(s, want=400):
    """The first points of an encoded polyline."""
    out, i, lat, lon = [], 0, 0, 0
    while i < len(s) and len(out) < want:
        for k in (0, 1):
            shift = value = 0
            while True:
                c = ord(s[i]) - 63
                i += 1
                value |= (c & 31) << shift
                shift += 5
                if c < 32:
                    break
            value = ~(value >> 1) if value & 1 else value >> 1
            if k:
                lon += value
            else:
                lat += value
        out.append((lat / 1e5, lon / 1e5))
    return out


def place_rides():
    """Works out each ride's country, in the background. The middle of the ride decides."""
    world = None
    while True:
        for r in rides_sorted():
            if r["id"] in places:
                continue
            p = decode(r.get("line") or "")
            if r.get("type", "").startswith("Virtual"):
                places[r["id"]] = "Virtual rides"
            elif p:
                world = world or shapes()
                places[r["id"]] = country(*p[len(p) // 2], world)
        world = None
        time.sleep(60)


def rides_sorted():
    return sorted(load("activities-0.json", {}).values(), key=lambda a: a["start"])


def ride_list(token):
    rides, count, seen, saved = rides_sorted(), {}, {}, friends.load()
    starts = [r["start"] for r in rides]
    for p in all_photos(token):
        k = bisect.bisect_right(starts, p["when"])
        for r in reversed(rides[max(0, k - 4):k]):
            if p["when"] <= r["end"]:
                count[r["id"]] = count.get(r["id"], 0) + 1
                for name in p["people"]:
                    faces = seen.setdefault(r["id"], {})
                    faces[name] = faces.get(name, 0) + 1
                break
    return [{"id": r["id"], "name": r["name"], "type": r["type"], "local": r.get("local"), "dist": r.get("dist", 0), "climb": r.get("climb", 0),
             "moving": r.get("moving", 0), "line": r.get("line", ""), "photos": count.get(r["id"], 0), "country": places.get(r["id"], ""),
             "with": friends.on_ride(saved, r["id"], seen.get(r["id"], {}))} for r in reversed(rides)]


def everyone(token):
    """Names to suggest: people named in Immich, and friends added here."""
    names, saved = {}, friends.load()
    try:
        if not IMMICH:
            raise ValueError
        r = requests.get(IMMICH + "/people", headers=auth(token), params={"size": 1000}, timeout=15)
        found = [p.get("name") for p in r.json().get("people", []) if not p.get("isHidden")] if r.status_code == 200 else []
    except (requests.RequestException, ValueError):
        found = []
    for name in found + sorted({n for p in apple.photos() for n in p["people"]}) + [n for x in saved["rides"].values() for n in x.get("with", [])]:
        if name and friends.tidy(name):
            names.setdefault(friends.tidy(name).casefold(), friends.tidy(name))
    mine = {n.casefold() for n in saved["me"]}
    return {"names": sorted((n for k, n in names.items() if k not in mine), key=str.casefold), "me": saved["me"]}


def smooth(a, d, reach=40):
    """Average altitude over the surrounding meters, so GPS jitter doesn't look like steep hills."""
    out, lo, hi, total = [], 0, 0, 0.0
    for i in range(len(a)):
        while hi < len(a) and d[hi] <= d[i] + reach:
            total += a[hi]; hi += 1
        while d[lo] < d[i] - reach:
            total -= a[lo]; lo += 1
        out.append(total / (hi - lo))
    return out


STATS = {"v": "speed", "w": "power", "h": "heart", "c": "cadence", "m": "temp"}


def ride_stats(r, T, D, keep):
    """Numbers and series for the ride page. The series line up with the points of the profile. For the owner only: public pages never get these."""
    try:
        with gzip.open(os.path.join(STATE, f"stats/{int(r['id'])}.json.gz"), "rt") as f:
            s = json.load(f)
    except (OSError, ValueError, EOFError):
        s = None
    out, starts = {}, np.arange(0, len(T), keep)
    got = {k: np.array([np.nan if x is None else x for x in s[k]], float) for k in STATS if s and s.get(k)}
    if len(T) > 1:
        at = np.array(T, float)
        for k, v in got.items():
            ok = ~np.isnan(v)
            if ok.sum() < 2:
                continue
            on = np.interp(at, np.array(s["t"], float)[ok], v[ok])
            out[STATS[k]] = np.add.reduceat(on, starts) / np.diff(np.append(starts, len(at)))
        if "speed" not in out:                                                 # from the route itself, until Strava's own is here
            ends = np.minimum(starts + keep, len(at) - 1)
            took = np.maximum(at[ends] - at[starts], 1)
            v = (np.array(D)[ends] - np.array(D)[starts]) / took
            v[-1] = v[-2] if len(v) > 1 else v[-1]
            out["speed"] = v
        if (len(T) - 1) % keep:                                                # the profile ends with an extra point
            out = {k: np.append(v, v[-1]) for k, v in out.items()}
    most = lambda k, a: a if a is not None else float(np.nanmax(got[k])) if k in got else None
    mean = lambda k, a: a if a is not None else float(np.nanmean(got[k])) if k in got else None
    meter = bool(r.get("meter"))
    sums = {"speed": {"avg": r.get("dist", 0) / r["moving"] if r.get("moving") else None, "max": most("v", r.get("vmax"))},
            "power": {"avg": mean("w", r.get("watts")), "np": r.get("np"), "max": most("w", r.get("wmax")), "kj": r.get("kj"), "meter": meter},
            "heart": {"avg": mean("h", r.get("hr")), "max": most("h", r.get("hrmax"))},
            "cadence": {"avg": r.get("cad"), "max": most("c", None)},
            "temp": {"avg": mean("m", r.get("temp")), "max": most("m", None), "min": float(np.nanmin(got["m"])) if "m" in got else None}}
    if meter and "w" in got:
        sums["power"]["best"] = efforts(np.array(s["t"], float), np.nan_to_num(got["w"]))
    return {"series": {k: [round(float(x), 2 if k == "speed" else 0) for x in v] for k, v in out.items()},
            "sums": {k: v for k, v in sums.items() if v["avg"] is not None}, "waiting": s is None and any(r.get(k) for k in ("watts", "hr", "cad"))}


def efforts(t, w):
    """The highest average power held for some lengths of time: [[seconds, watts]]. Pauses count as 0 watts."""
    n = int(t[-1] - t[0]) + 1
    if len(t) < 2 or n > 400000:
        return []
    every = np.arange(n) + t[0]
    k = np.searchsorted(t, every, side="right") - 1
    power = np.where(every - t[k] < 10, w[k], 0)
    total = np.concatenate([[0], np.cumsum(power)])
    return [[s, round(float((total[s:] - total[:-s]).max() / s))] for s in (5, 60, 300, 1200, 3600) if n > s]


def ride_detail(token, id):
    rides = rides_sorted()
    r = next((x for x in rides if x["id"] == id), None)
    if not r:
        return None
    t = load_track(id) or {"t": [], "p": []}
    T, P, A = t["t"], t["p"], t.get("a") or []
    D = [0.0]
    for i in range(1, len(P)):
        D.append(D[-1] + meters(P[i - 1], P[i]))
    if D[-1] and 0.9 < r.get("dist", 0) / D[-1] < 1.1:        # agree with the distance Strava shows
        D = [x * r["dist"] / D[-1] for x in D]
    if len(A) == len(P) and P:
        A = smooth(A, D)
    else:
        A = []
    offset = utc(r["local"].replace("Z", "") + "+00:00") - r["start"] if r.get("local") else 0
    shown = []
    starts = [x["start"] for x in rides]
    for p in all_photos(token):
        if not r["start"] <= p["when"] <= r["end"]:
            continue
        k = bisect.bisect_right(starts, p["when"])       # overlapping activities: same choice as in the list
        if next((x["id"] for x in reversed(rides[max(0, k - 4):k]) if p["when"] <= x["end"]), id) != id:
            continue
        s = p["when"] - r["start"]
        d = None
        if T:
            i = min(max(bisect.bisect_left(T, s), 1), len(T) - 1) if len(T) > 1 else 0
            f = min(max((s - T[i - 1]) / ((T[i] - T[i - 1]) or 1), 0), 1) if i else 0
            d = D[i - 1] + f * (D[i] - D[i - 1]) if i else 0
        shown.append({"id": p["id"], "s": round(s), "d": None if d is None else round(d), "lat": p["lat"], "lon": p["lon"], "video": p["video"], "camera": p["camera"], "from": p.get("from", "immich")})
    said = stories.load()
    for p in shown:
        p["caption"] = said["photos"].get(p["id"], "")
    keep, points = max(1, len(P) // 1600), []
    for i in range(0, len(P), keep):
        points.append([round(D[i]), round(A[i], 1) if A else None, P[i][0], P[i][1], T[i]])
    if P and (len(P) - 1) % keep:
        points.append([round(D[-1]), round(A[-1], 1) if A else None, P[-1][0], P[-1][1], T[-1]])
    return {"id": id, "name": r["name"], "type": r["type"], "local": r.get("local"), "clock": (r["start"] + offset) % 86400, "dist": r.get("dist", 0),
            "climb": r.get("climb", 0), "moving": r.get("moving", 0), "line": r.get("line", ""), "points": points, "photos": shown, "story": said["rides"].get(str(id), ""), "stats": ride_stats(r, T, D, keep)}


try:
    BED = tuple(float(n) for n in os.environ.get("PRINTER_BED", "256x256").lower().split("x"))      # mm, when there's no printer.3mf
    assert len(BED) == 2 and min(BED) >= 100
except (ValueError, AssertionError):
    BED = (256.0, 256.0)
signins = {"at": 0, "is": None}
printing = threading.Lock()
detailed = []            # the finer outlines, loaded for the first print


def full_routes(rides):
    """Routes for a print: every point for a few rides, Strava's shorter version for many. [(ride id, points)]"""
    out = []
    for r in rides:
        p = (load_track(r["id"]) or {}).get("p") if len(rides) <= 60 else None
        p = p or decode(r.get("line") or "", 100000)
        if len(p) > 1:
            out.append((r["id"], p[::max(1, len(p) // 4000)] + [p[-1]]))
    return out


def close_to(lats, lons):
    """Outlines of the countries on or near a map."""
    w, e, s, n = min(lons) - 1, max(lons) + 1, min(lats) - 1, max(lats) + 1
    return [rings for _, b, rings in detailed if b[0] < e and b[2] > w and b[1] < n and b[3] > s]


def by_day(ids, rides):
    """Which day each ride belongs to, for routes in a color for each day: [(name, [ride id])], oldest first"""
    days = {}
    for r in sorted((r for r in rides if r["id"] in ids), key=lambda r: r["start"]):
        days.setdefault((r.get("local") or datetime.fromtimestamp(r["start"], timezone.utc).isoformat())[:10], []).append(r["id"])
    if len(days) > 40:
        raise prints.PrintError(f"These rides are from {len(days)} different days. A color for each day works for up to 40.")
    if len(days) < 2:
        raise prints.PrintError("These rides are all from one day, so there's nothing to tell apart by color.")
    return [(f"Day {k + 1}, {datetime.fromisoformat(d):%b} {int(d[8:])}", v) for k, (d, v) in enumerate(days.items())]


def by_ride(page, ids):
    """A shared page doesn't say which day a ride was, so there each ride gets its own color."""
    if len(ids) > 40:
        raise prints.PrintError(f"There are {len(ids)} rides here. A color for each ride works for up to 40.")
    return [(prints.clean(page["rides"][n]["name"], 60) or f"Ride {n + 1}", [n]) for n in sorted(ids)]


def climbs(rides, limit, scale):
    """The stretches ridden uphill at limit % or more, long enough to print as their own piece. rides: [{"p": points, "a": altitudes}]. scale: mm per meter on the ground."""
    out = []
    for t in rides:
        P, A = t.get("p") or [], t.get("a") or []
        if len(P) < 3 or len(A) != len(P):
            continue
        D = [0.0]
        for a, b in zip(P, P[1:]):
            D.append(D[-1] + meters(a, b) + 1e-6)
        A, step = smooth(A, D), max(50, 1 / scale)
        reach, count = max(150, 2.5 / scale), int(D[-1] / step)
        if count < 8:
            continue
        at = [k * step for k in range(count)]
        lat, lon, high = (np.interp(at, D, v) for v in ([p[0] for p in P], [p[1] for p in P], A))
        ahead, behind = np.minimum(np.array(at) + reach, D[-1]), np.maximum(np.array(at) - reach, 0)
        steep = (np.interp(ahead, D, A) - np.interp(behind, D, A)) / (ahead - behind) * 100 >= limit
        runs, k = [], 0
        while k < count:                                                       # stretches, joined over gaps too short to see
            if steep[k]:
                e = k
                while e + 1 < count and steep[e + 1]:
                    e += 1
                if runs and (k - runs[-1][1]) * step * scale < 5:
                    runs[-1][1] = e
                else:
                    runs.append([k, e])
                k = e
            k += 1
        out += [list(zip(lat[a:b + 1].tolist(), lon[a:b + 1].tolist())) for a, b in runs if (b - a) * step * scale >= 7]
    return out


down = {}                # terrain source -> when it last failed


def public_rides(id, want, draft):
    """What a shared page's visitors can print: only what's in the page's finished files, so never the hidden parts."""
    data = shares.page(id, "index.json", draft)
    data = data and json.loads(gzip.decompress(data))
    if not data or not data.get("prints"):
        return None
    wanted, rides = [int(want["id"])] if want.get("kind") == "ride" else range(len(data["rides"])), {}
    for n in wanted:
        file = shares.page(id, f"r/{n}.json", draft) if 0 <= n < len(data["rides"]) else None
        if file:
            pieces = [{"p": [list(q) for q in decode(p["line"], 100000)], "a": p.get("alt") or []} for p in json.loads(gzip.decompress(file))["pieces"]]
            rides[n] = {"name": data["rides"][n]["name"], "pieces": pieces, "photos": [{"id": p[0], "lat": p[1], "lon": p[2], "d": p[3]} for p in data["rides"][n].get("photos", [])]}
    return {"country": data["country"], "rides": rides, "photo": lambda name: shares.page(id, f"p/{name}.jpg", draft)}


def public_ride(r):
    """A shared ride the way ride_detail gives it."""
    points, d = [], 0.0
    for piece in r["pieces"]:
        P, A = piece["p"], piece["a"]
        for k, q in enumerate(P):
            d += meters(P[k - 1], q) if k else 0
            points.append([d, A[k] if len(A) == len(P) else None, *q])
    if any(p[1] is None for p in points):
        points = [[p[0], None, *p[2:]] for p in points]
    return {"points": points, "photos": r["photos"]}


class Turns:
    """Keeps visitors from tying up the computer: a limit each, a limit for everyone together, and recent previews kept to hand out again."""
    def __init__(self):
        self.lock, self.asked, self.waiting, self.kept = threading.Lock(), {}, 0, {}

    def take(self, who, big):
        now = time.time()
        with self.lock:
            for k in [k for k, v in self.asked.items() if v[-1][0] < now - 3600]:
                del self.asked[k]
            mine, every = self.asked.get(who, []), [x for v in self.asked.values() for x in v]
            count = lambda list_, b: sum(t > now - 3600 and x == b for t, x in list_)
            if count(mine, big) >= (8 if big else 90) or count(every, big) >= (40 if big else 400) or self.waiting >= 4:
                return False
            self.asked.setdefault(who, []).append((now, big))
            self.waiting += 1
            return True

    def done(self):
        with self.lock:
            self.waiting -= 1

    def keep(self, key, value):
        with self.lock:
            self.kept[key] = value
            while len(self.kept) > 1 and (len(self.kept) > 30 or sum(len(v[0]) for v in self.kept.values()) > 80_000_000):
                self.kept.pop(next(iter(self.kept)))


turns = Turns()


def make_print(token, want, page=None):
    """The print from the best terrain source that answers. A map never mixes sources, since their heights differ a little."""
    for k in range(len(prints.SOURCES)):
        if time.time() - down.get(k, 0) < 600 and k + 1 < len(prints.SOURCES):
            continue
        try:
            return build_print(token, want, k, page)
        except prints.SourceDown:
            down[k] = time.time()
            print("terrain source", prints.SOURCES[k][1].split("/")[2], "isn't answering", flush=True)
    raise prints.PrintError("The terrain couldn't be downloaded. Check the internet connection and try again.")


def build_print(token, want, source, page=None):
    """Builds a print from the page's choices. page: a shared page's rides, for its visitors. Returns (file, content type, name)."""
    def number(name, low, high, default=None):
        v = want.get(name)
        if v in (None, ""):
            return default
        v = float(v)
        if not math.isfinite(v):
            raise ValueError
        return min(high, max(low, v))
    kind, form, cut = want.get("kind"), want.get("form"), want.get("layout")
    cut = cut if cut in ("hex", "square") and want.get("style") != "profile" else None
    keys = bool(cut and want.get("keys"))
    most = 1500.0 if cut else 600.0
    width, depth = number("width", 40, most), number("depth", 40, most)
    long, hill, tile = number("long", 60, most, 400 if cut else 180), number("hill", 1, 150), number("tile", 40, 400, 100)
    mount, magnet = want.get("mount"), (number("magnet", 2, 15, 6), number("deep", .5, 6, 3))
    mount = mount if mount in ("magnets", "wall") and want.get("style") != "profile" else None
    glue = want.get("color") == "glue" and want.get("style") != "profile"      # four-color terrain, with the route and title made to glue in
    base = max(number("base", 1.2, 20, prints.BASE), 5 if keys else 1.6 if cut else 1.2, {"magnets": magnet[1] + (1.8 if glue else 1), "wall": 6.2}.get(mount, 0))
    fixed = .01 / number("km", .05, 500, 5) if want.get("by") == "scale" and want.get("style") != "profile" else None      # km on the ground for each cm of print -> mm for each meter
    if fixed:
        long, width, depth, hill = most, None, None, None
    sized = {"fixed": fixed, "stretch": number("stretch", 1, 20) if fixed else None}
    look = want.get("look") if glue and want.get("look") in ("cover", "lines", "steps") else "height"
    if page:
        long, width, depth = min(long, 800), width and min(width, 800), depth and min(depth, 800)
    printer = None if page else prints.settings(os.path.join(STATE, "printer.3mf"))      # its settings are the owner's
    bed = printer[2] if printer else (number("bedx", 100, 1000, BED[0]), number("bedy", 100, 1000, BED[1]))
    colors = want.get("colors")
    colors = colors if isinstance(colors, list) and len(colors) == 17 and all(re.fullmatch(r"#[0-9a-fA-F]{6}", str(c)) for c in colors) else None
    layer = "0.12" if glue and want.get("smooth") else None
    if form not in ("preview", "3mf", "stl"):
        raise ValueError
    title, detail, fine = prints.clean(want.get("title", ""), 90), prints.clean(want.get("detail", ""), 90), form != "preview"
    with lock:
        if not detailed:
            detailed.extend(shapes("countries-10m.json"))
    days, steep, info, rides = glue and want.get("route") == "days", glue and want.get("route") == "steep", {}, []
    extra = (0, 0) if cut else (2 * prints.FRAME, 2 * prints.FRAME + ((prints.STRIP if glue else 17) if title or detail else 0))
    scene = None
    if kind == "ride":
        d = ride_detail(token, int(want["id"])) if not page else public_ride(page["rides"][int(want["id"])]) if int(want["id"]) in page["rides"] else None
        if not d:
            raise prints.PrintError("That ride isn't here anymore.")
        spots = d["photos"] if want.get("photos") else []
        if want.get("style") == "profile":
            pieces, info = prints.profile([p[:2] for p in d["points"]], [p["d"] for p in spots if p["d"] is not None], title, detail, width or long, number("height", 35, 400), number("thick", 3, 60, 11), fine)
        else:
            routes = full_routes([d]) if not page else [(int(want["id"]), p["p"]) for p in page["rides"][int(want["id"])]["pieces"]]
            tracks, days = [t for _, t in routes], False
            lats, lons = [p[0] for t in tracks for p in t] or [0], [p[1] for t in tracks for p in t] or [0]
            near = close_to(lats, lons)
            scene = prints.Scene(tracks, [(p["lat"], p["lon"]) for p in spots if p["lat"] is not None], long, width, depth, hill, base, None, near, extra=extra, source=source, **sized)
    elif kind == "country":
        where = page["country"] if page else str(want["country"])
        ids = {r["id"] for r in ride_list(token) if r["photos"]} if want.get("show") == "photos" and not page else None
        rides = [] if page else [r for r in rides_sorted() if places.get(r["id"]) == where and not r.get("type", "").startswith("Virtual") and (ids is None or r["id"] in ids)]
        routes = [(n, p["p"]) for n, r in page["rides"].items() for p in r["pieces"]] if page else full_routes(rides)
        tracks = [t for _, t in routes]
        if not tracks:
            raise prints.PrintError("There are no routes to print here.")
        outline = near = None
        if want.get("area") == "whole":
            outline = prints.main_land([rings for name, _, rings in detailed if name == where], tracks, bool(want.get("every")))
        else:
            tracks = prints.busiest(tracks)
        spots = []
        if want.get("photos") and page:
            spots = [(p["lat"], p["lon"]) for r in page["rides"].values() for p in r["photos"]]
        elif want.get("photos"):
            wanted = {r["id"] for r in rides}
            first, last = min(r["start"] for r in rides), max(r["end"] for r in rides)
            spans = sorted((r["start"], r["end"]) for r in rides if r["id"] in wanted)
            starts = [a for a, _ in spans]
            for p in all_photos(token):
                if p["lat"] is None or not first <= p["when"] <= last:
                    continue
                k = bisect.bisect_right(starts, p["when"]) - 1
                if k >= 0 and p["when"] <= spans[k][1]:
                    spots.append((p["lat"], p["lon"]))
        lats, lons = [p[0] for t in tracks for p in t], [p[1] for t in tracks for p in t]
        near = close_to(lats, lons)
        scene = prints.Scene(tracks, spots, long, width, depth, hill, base, outline, near, extra=extra, source=source, rim=number("rim", 0, 60, 8) if outline and want.get("every") else None, **sized)
        shown = {id(t) for t in tracks}
        routes = [(k, t) for k, t in routes if id(t) in shown]
    elif kind == "test":
        pieces, info, glue = prints.fit_test(magnet), {"test": True}, False
        title = "Fit test"
    else:
        raise ValueError
    if scene:
        scene.gap = number("gap", .05, .6, prints.GAP)
        scene.look, scene.peaks, scene.every = look, want.get("peaks") is not False, (number("step", 1, 5000), bool(want.get("metric")))
        if glue:
            dress(scene, want, routes, rides, days, steep, info, form, page)
            style = add_pictures(token, scene, want, page)
        for again in (False, True):
            try:
                if cut:
                    pieces, more = prints.tiled(scene, cut, tile, keys, title, detail, fine, bed, glue, mount, magnet)
                    info.update(more)
                else:
                    pieces = (prints.glued if glue else prints.one_piece)(scene, title, detail, fine, mount, magnet)
                break
            except landcover.CoverDown:
                if form != "preview" or again:
                    raise prints.PrintError("The map of forests and fields couldn't be downloaded. Try again in a few minutes, or choose another look.")
                scene.look, info["uncovered"] = "height", True                 # the preview still shows the shape
        info.update(look=scene.look, meters=round(1 / scene.scale, 3), bed=[round(v) for v in bed])
        if scene.look in ("lines", "steps"):
            info["step"] = scene.levels()[1]
        info.update(hill=round(scene.hill, 1), stretch=scene.stretch, base=base, rides=len(tracks), sea=scene.sea, source="Mapterhorn" if prints.SOURCES[source][0] else "Terrain Tiles")
        if glue and want.get("qr"):
            address = str(want.get("address", "")).strip()
            if not re.fullmatch(r"https?://[!-~]{3,190}", address):
                raise prints.PrintError("The QR code needs a web address that starts with https://")
            pieces.append(prints.qr_tag(address, (0, min(p["at"][1] for p in pieces if p["at"]) - 45)))
        if style:
            hung = [f["picture"] for f in scene.frames if "picture" in f]
            info.update(pictures=hung, unhung=min(12, len(want["pictures"]["ids"])) - len(hung), frames=style)
    info["glue"] = glue
    # One file for each set of filaments: (what's in it, its pieces, how far its slot numbers are from 1)
    sets = {"terrain": 0, "route and title": 4, "lakes": 8, "days": 9, "picture frames": 13}
    groups = {k: [] for k in sets}
    for p in pieces:
        slot = p["parts"][0][1]
        groups["terrain" if not p.get("glue") else "picture frames" if slot > 13 else "days" if slot > 9 else "lakes" if slot > 8 else "route and title"].append(p)
    groups = [(k, g) for k, g in groups.items() if g]
    busy = not glue and kind != "test" or bool(scene and scene.look == "cover")    # level color changes don't need a prime tower. Forests and fields change on nearly every layer

    def plated(g):
        """Loose pieces go on a plate for each color, so nothing swaps filament but the lettering."""
        if not g[0].get("glue"):
            return prints.pack(g, bed, prints.TOWER if busy else 0)
        color = lambda p: 6 if p["parts"][0][1] == 7 else p["parts"][0][1]
        return [x for c in sorted(set(map(color, g))) for x in prints.pack([p for p in g if color(p) == c], bed, 0)]
    name = re.sub(r"[^\w\- ]+", "", title or "ride").strip()[:60] or "ride"
    if form == "preview":
        try:
            plates = [(g[0].get("glue"), *p) for _, g in groups for p in plated(g)]
            info.update(plates=len(plates), tower=not busy or all(t for glued, _, t in plates if not glued))
        except prints.PrintError as e:
            info["problem"] = str(e)
        return prints.as_preview(pieces, info), "application/octet-stream", name
    if form == "stl":
        if len(pieces) == 1:
            return prints.as_stl(pieces[0]["parts"]), "model/stl", name + ".stl"
        return prints.bundle([(f"{p['name']}.stl", prints.as_stl(p["parts"])) for p in pieces]), "application/zip", name + " STL.zip"
    files = []
    for what, g in groups:
        label, less = name + (f", {'title' if days and what == 'route and title' else 'rides' if page and what == 'days' else what}" if len(groups) > 1 else ""), sets[what]
        plates = [([({**p, "parts": [(a, b - less, c) for a, b, c in p["parts"]]}, x, y) for p, x, y in items], t) for items, t in plated(g)]
        tints = colors and ((colors[8:9] if what == "lakes" else colors[less:less + 4]) + ["#9b9ea0"] * 3)[:4]
        if printer or len(plates) == 1:
            files.append((label + ".3mf", prints.as_3mf(plates, label, bed, printer, tints, layer)))
        else:
            files += [(f"{label}, plate {k + 1} of {len(plates)}.3mf", prints.as_3mf([p], label, bed)) for k, p in enumerate(plates)]
    if glue and scene.frames and scene.frame[1] == "paper":
        files.append(("Photos to cut out.pdf", prints.picture_sheet(scene, scene.frame[0], not want.get("metric"))))
    if len(files) == 1:
        return files[0][1], "model/3mf", files[0][0]
    return prints.bundle(files), "application/zip", name + " 3MF.zip"


def dress(scene, want, routes, rides, days, steep, info, form, page=None):
    """Adds what the page asked for to a glued map: route colors, lakes and rivers, and flags on the passes."""
    if days:
        paths = {}
        for k, t in routes:
            paths.setdefault(k, []).append(scene.mm(t))
        scene.days = [(name, [t for k in ids for t in paths[k]]) for name, ids in (by_day(set(paths), rides) if not page else by_ride(page, set(paths)))]
    if steep:
        if len(dict(routes)) > 60:
            raise prints.PrintError("Steep climbs can be shown for up to 60 rides at a time.")
        scene.steep = [scene.mm(t) for t in climbs((p for k in dict(routes) for p in page["rides"][k]["pieces"]) if page else (load_track(k) or {} for k, _ in routes), number_or(want.get("limit"), 3, 20, 6), scene.scale)]
        info["steep"] = len(scene.steep)
    if want.get("water") or want.get("flags"):
        x, y = np.meshgrid(scene.x0 + np.linspace(0, scene.W, 9) / scene.scale, scene.y0 + np.linspace(0, scene.D, 9) / scene.scale)
        lat, lon = scene.proj.to_latlon(x, y)
        try:
            found = landmarks.near((lat.min(), lon.min(), lat.max(), lon.max()))
        except (requests.RequestException, ValueError, KeyError, OSError) as e:
            print("lakes and rivers:", type(e).__name__, flush=True)
            if form != "preview":
                raise prints.PrintError("The lakes, rivers and passes couldn't be downloaded. Try again in a few minutes, or untick them.")
            found = {"lakes": [], "rivers": [], "passes": []}
            info["missing"] = True
        if not want.get("water"):
            found["lakes"] = found["rivers"] = []
        scene.add_places(found, bool(want.get("metric")), bool(want.get("flags")))
        if want.get("flags") and want.get("kind") == "ride":                   # the top of the ride, unless a pass is right there
            trail = np.concatenate(scene.route)
            high = scene.altitude(trail)
            k = int(np.argmax(high))
            if all(math.hypot(*(trail[k] - w[0])) > 10 for w in scene.wants):
                scene.wants.append((trail[k], "High point", float(high[k]), bool(want.get("metric"))))
        info.update(lakes=len(scene.lakes), rivers=len(scene.rivers), passes=len(scene.wants))


recent = {}              # photo -> decoded image, for the last few prints


def add_pictures(token, scene, want, page=None):
    """Loads the photos chosen for picture frames, and where each was taken. Returns the kind of frame, or None."""
    p = want.get("pictures")
    if not isinstance(p, dict) or p.get("style") not in ("print", "paper") or not p.get("ids"):
        return None
    ids, where = [str(x) for x in p["ids"]][:12], {}
    scene.frame, scene.facing = (number_or(p.get("size"), 18, 70, 30), p["style"]), "out" if p.get("facing") == "out" else "up"
    if page:
        where = {q["id"]: (q["lat"], q["lon"]) for r in page["rides"].values() for q in r["photos"] if q["id"] in ids}
    else:
        rides = rides_sorted()
        starts = [r["start"] for r in rides]
        for q in all_photos(token):
            if q["id"] in ids:
                k = bisect.bisect_right(starts, q["when"])
                t = next((load_track(x["id"]) for x in reversed(rides[max(0, k - 4):k]) if q["when"] <= x["end"]), None)
                if t and len(t.get("p") or []) > 1:                            # on the road at that moment, so frames line the route
                    T, s = t["t"], q["when"] - next(x["start"] for x in reversed(rides[max(0, k - 4):k]) if q["when"] <= x["end"])
                    where[q["id"]] = tuple(t["p"][min(len(T) - 1, bisect.bisect_left(T, s))])
                elif q["lat"] is not None:
                    where[q["id"]] = (q["lat"], q["lon"])

    def picture(id):
        if id not in recent:
            if page:
                data = page["photo"](id)
            else:
                data = photo_of(token, id)
            if not data:
                return None
            try:
                im = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
            except (OSError, ValueError):
                return None
            im.thumbnail((1200, 1200))
            recent[id] = im
            while len(recent) > 40:
                recent.pop(next(iter(recent)))
        return recent[id]
    for id in ids:
        im = where.get(id) and re.fullmatch(r"[0-9a-f-]{12,36}", id) and picture(id)
        if im:
            at = scene.mm([where[id]])[0]
            if 0 < at[0] < scene.W and 0 < at[1] < scene.D:
                scene.pictures.append((at, id, im))
    if not scene.pictures and want.get("form") != "preview":
        raise prints.PrintError("The chosen photos couldn't be loaded, or were taken outside this map. Pick others, or turn off picture frames.")
    return p["style"]


def number_or(v, low, high, default):
    return default if v in (None, "") else min(high, max(low, float(v)))


def ride_starts():
    """When and where each ride began, for telling which ride a file is."""
    out = []
    for r in rides_sorted():
        p = decode(r.get("line") or "", 100000)
        if p:
            out.append((r["id"], r["start"], r["end"], p[0]))
    return out


def watch_inbox():
    while True:
        try:
            if os.path.isdir(os.path.join(shares.HOME, "inbox")):
                n = shares.empty_inbox(ride_starts())
                if n:
                    print(f"added {n} ride files for sharing", flush=True)
        except Exception as e:
            print("inbox:", type(e).__name__, e, flush=True)
        time.sleep(20)


def share_status(country):
    """Everything the sharing window needs to know about a country."""
    files, listed = shares.exported(), []
    for r in reversed(rides_sorted()):
        if places.get(r["id"]) == country and "Ride" in r.get("type", "") and not r["type"].startswith("Virtual"):
            listed.append({"id": r["id"], "name": r["name"], "local": r.get("local"), "dist": r.get("dist", 0), "who": r.get("who"), "file": r["id"] in files})
    id, share = shares.find(country)
    job = shares.jobs.get(country)
    return {"rides": listed, "words": words_mark([x["id"] for x in listed]), **told([x["id"] for x in listed]), "id": id, "public": bool(share and share.get("public")),
            "live": share and share.get("live"), "draft": share and share.get("draft"), "job": job}


def ride_photos(token, country, every=False):
    """The photos and clips taken on each ride that can be shared, or on every ride there: {ride id: [photo]}"""
    rides, mine = rides_sorted(), {r["id"] for r in share_status(country)["rides"] if r["file"] or every}
    starts, out = [r["start"] for r in rides], {}
    for p in all_photos(token):
        k = bisect.bisect_right(starts, p["when"])                             # overlapping activities: same choice as in the list
        id = next((x["id"] for x in reversed(rides[max(0, k - 4):k]) if p["when"] <= x["end"]), None)
        if id in mine:
            out.setdefault(id, []).append(p)
    return out


def told(ids):
    d = stories.load()
    return {"stories": [i for i in ids if d["rides"].get(str(i))], "captions": list(d["photos"])}


def words_mark(ids):
    """Changes whenever a story or caption does, so the sharing window can tell that a preview is out of date."""
    d = stories.load()
    return hashlib.sha256(json.dumps([[d["rides"].get(str(i)) for i in ids], sorted(d["photos"].items())]).encode()).hexdigest()[:16]


def share_do(token, want):
    country, do = str(want["country"]), want.get("do")
    if do == "build":
        mine = {r["id"] for r in share_status(country)["rides"] if r["file"]}
        ids = [int(i) for i in want["ids"] if int(i) in mine]
        if not ids:
            raise shares.ShareError("Pick at least one ride.")
        ends = {}
        for r in rides_sorted():
            p = decode(r.get("line") or "", 100000) if not r.get("type", "").startswith("Virtual") else []
            if p:
                ends[r["id"]] = [p[0], p[-1]]
        trim = min(5000, max(0, int(want.get("trim", 500))))
        chosen, photos = {str(x) for x in want.get("photos") or []}, {}
        if len(chosen) > shares.PHOTOS:
            raise shares.ShareError(f"A page can have up to {shares.PHOTOS} photos. You've chosen {len(chosen)}.")
        if chosen:
            photos = {id: [p for p in v if p["id"] in chosen] for id, v in ride_photos(token, country).items() if id in ids}

        clips = sum(p["video"] for v in photos.values() for p in v)
        if clips > shares.CLIPS:
            raise shares.ShareError(f"A page can have up to {shares.CLIPS} video clips. You've chosen {clips}.")
        said = stories.load()

        def video(id, path):
            if apple.find(id):
                source = apple.movie(id)
                if not source:
                    raise OSError("only in iCloud")
                return shutil.copyfile(source, path)
            with requests.get(f"{IMMICH}/assets/{id}/video/playback", headers=auth(token), stream=True, timeout=120) as r:
                r.raise_for_status()
                with open(path, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
        extra = {"about": stories.tidy("rides", want.get("about") or ""), "rides": said["rides"], "photos": said["photos"], "sound": bool(want.get("sound")), "video": video, "words": share_status(country)["words"],
                 "stats": [k for k in shares.KINDS if k in (want.get("stats") or [])], "comments": bool(want.get("comments"))}

        def fetch(id):
            data = photo_of(token, id)
            if not data:
                raise OSError("no picture")
            return data
        shares.start(country, ids, prints.clean(want.get("title", ""), 90) or country, bool(want.get("names")), trim, ends, photos, fetch, bool(want.get("prints")), extra)
    elif do == "publish":
        shares.publish(country)
    elif do == "stop":
        shares.stop(country)
    else:
        raise ValueError
    return share_status(country)


def signin():
    """Which ways to sign in Immich offers."""
    if not IMMICH:
        return {"oauth": False, "password": True, "immich": False}
    with lock:
        if signins["at"] > time.time() - 60:
            return signins["is"]
    f = requests.get(IMMICH + "/server/features", timeout=10)
    c = requests.get(IMMICH + "/server/config", timeout=10)
    f.raise_for_status(); c.raise_for_status()
    f, c = f.json(), c.json()
    found = {"oauth": bool(f.get("oauth")), "password": bool(f.get("passwordLogin", True)), "immich": True, "button": c.get("oauthButtonText") or "Sign in with OAuth"}
    with lock:
        signins.update({"at": time.time(), "is": found})
    return found


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def send(self, body, code=200, kind="application/json", extra=(), packed=False):
        if not isinstance(body, bytes):
            body = json.dumps(body, separators=(",", ":")).encode()
        zipped = not packed and len(body) > 1500 and kind.split(";")[0] in ("application/octet-stream", "application/json", "text/html", "text/css", "text/javascript") and "gzip" in self.headers.get("Accept-Encoding", "")
        if zipped:
            body = gzip.compress(body, 5 if len(body) < 1_000_000 else 2)
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        if zipped or packed:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Robots-Tag", "noindex")
        self.send_header("Content-Security-Policy", CSP)
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def cookie(self, name):
        try:
            c = SimpleCookie(self.headers.get("Cookie", "")).get(name)
        except Exception:
            return None
        return c.value if c and re.fullmatch(r"[\w\-+/=.]{10,300}", c.value) else None

    def token(self):
        return self.cookie("immichcyclist")

    def session(self, token):
        return ("Set-Cookie", f"immichcyclist={token}; Path=/; Max-Age=7776000; HttpOnly; SameSite=Strict{self.secure()}")

    def here(self):
        """This page's own address, as the browser sees it."""
        host = self.headers.get("Host", "")
        if not re.fullmatch(r"[\w.\-]+(:\d+)?|\[[0-9a-fA-F:]+\](:\d+)?", host):
            raise ValueError
        return ("https://" if self.headers.get("X-Forwarded-Proto") == "https" else "http://") + host

    def oauth_start(self):
        """Asks Immich for its provider's sign-in address. The state and verifier stay in this browser until it comes back."""
        if "application/json" not in self.headers.get("Content-Type", ""):
            return self.send({"error": "not found"}, 404)
        if not IMMICH:
            return self.send({"error": "not found"}, 404)
        try:
            state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
            r = requests.post(IMMICH + "/oauth/authorize", json={"redirectUri": self.here() + "/oauth", "state": state, "codeChallenge": challenge}, timeout=20)
            url = r.json().get("url", "") if r.status_code in (200, 201) else ""
            if not re.match(r"https?://", url):
                return self.send({"error": "Immich couldn't reach the sign-in service. Check its OAuth settings."}, 502)
        except requests.RequestException:
            return self.send({"error": "Immich isn't answering. Check that it's running."}, 502)
        except (ValueError, AttributeError):
            return self.send({"error": "That sign-in didn't work. Try again."}, 400)
        self.send({"url": url}, extra=[("Set-Cookie", f"immichcyclist_oauth={state}.{verifier}; Path=/oauth; Max-Age=600; HttpOnly; SameSite=Lax{self.secure()}")])

    def oauth_finish(self):
        """The provider sends the browser back here. Immich checks the answer and signs the person in."""
        def back(problem="", extra=()):
            self.send(b"", 302, "text/plain", [("Location", "/" + (f"?signin={problem}" if problem else "")), ("Cache-Control", "no-store"),
                      ("Set-Cookie", "immichcyclist_oauth=; Path=/oauth; Max-Age=0; HttpOnly; SameSite=Lax"), *extra])
        state, _, verifier = (self.cookie("immichcyclist_oauth") or "").partition(".")
        given = parse_qs(urlsplit(self.path).query)
        if not state or not hmac.compare_digest(state.encode(), given.get("state", [""])[0].encode()):
            return back("expired")
        if "code" not in given:
            return back("canceled")
        try:
            r = requests.post(IMMICH + "/oauth/callback", json={"url": self.here() + self.path, "state": state, "codeVerifier": verifier}, timeout=30)
            token = r.json().get("accessToken") if r.status_code in (200, 201) else None
            if not token:
                return back("refused")
            if not load("dashboard.json", {}).get("owner"):
                return back("empty")
            if not allowed(token) and not guest(token):
                requests.post(IMMICH + "/auth/logout", headers=auth(token), timeout=10)
                return back("other")
        except requests.RequestException:
            return back("down")
        except (ValueError, AttributeError):
            return back("refused")
        back(extra=[self.session(token)])

    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        if urlsplit(self.path).path == "/api/share/file" and not RIDER:
            return self.add_ride(size)
        if not 0 <= size < 500000:
            self.close_connection = True
            return self.send({"error": "That's too big."}, 413)
        body = self.rfile.read(size)
        if self.path == "/api/logout":
            token = self.token()
            if token and IMMICH:
                with lock:
                    sessions.pop(token, None)
                try:
                    requests.post(IMMICH + "/auth/logout", headers=auth(token), timeout=10)
                except requests.RequestException:
                    pass
            return self.send({}, extra=[("Set-Cookie", "immichcyclist=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict")])
        if RIDER and (self.path.startswith(("/share/", "/api/share", "/api/comments", "/api/oauth")) or self.path == "/api/login"):
            return self.send({"error": "not found"}, 404)
        if self.path in ("/api/riders", "/api/copy", "/api/strava/start", "/api/strava/leave") and not RIDER:
            return self.manage(body)
        if self.path in ("/api/print", "/api/sync", "/api/words", "/api/friends", "/api/share", "/api/comments"):
            try:
                who = guest(self.token())
            except requests.RequestException:
                return self.send({"error": "Immich isn't answering. Check that it's running."}, 502)
            if who:
                return self.for_guest(who, self.path, body)
        if self.path == "/api/print":
            return self.make(body)
        m = re.fullmatch(rf"/share/({shares.ID})/print(\?draft)?", self.path)
        if m:
            return self.make_shared(m[1], bool(m[2]), body)
        m = re.fullmatch(rf"/share/({shares.ID})/comment", self.path)
        if m:
            return self.comment(m[1], body)
        if self.path == "/api/comments":
            return self.comments(body)
        if self.path == "/api/share":
            return self.share(body)
        if self.path == "/api/sync":
            return self.sync(True)
        if self.path == "/api/words":
            return self.words(body)
        if self.path == "/api/friends":
            return self.friend(body)
        if self.path == "/api/oauth/start":
            return self.oauth_start()
        if self.path != "/api/login" or "application/json" not in self.headers.get("Content-Type", ""):
            return self.send({"error": "not found"}, 404)
        try:
            d = json.loads(body)
            email, password = str(d["email"]).strip().lower() if IMMICH else "", str(d["password"])
        except (ValueError, KeyError, TypeError):
            return self.send({"error": "Enter your email and password." if IMMICH else "Enter the password."}, 400)
        with lock:
            failures[:] = [f for f in failures if f[0] > time.time() - 300]
            if sum(f[1] == email for f in failures) >= 10 or len(failures) >= 200:
                return self.send({"error": "Too many tries. Wait 5 minutes, then try again."}, 429)
        if not IMMICH:
            if len(PASSWORD) < 10:
                return self.send({"error": "Set DASHBOARD_PASSWORD in .env to at least 10 characters, then start the dashboard again."}, 503)
            if not hmac.compare_digest(password.encode(), PASSWORD.encode()):
                with lock:
                    failures.append((time.time(), email))
                return self.send({"error": "That password isn't right."}, 401)
            if not load("activities-0.json", {}):
                return self.send({"error": "Your rides aren't here yet. Run the dashboard setup again to fetch them from Strava."}, 503)
            until = str(int(time.time()) + 90 * 86400)
            return self.send({}, extra=[self.session(until + "." + sealed(until))])
        try:
            r = requests.post(IMMICH + "/auth/login", json={"email": email, "password": password}, timeout=20)
        except requests.RequestException:
            return self.send({"error": "Immich isn't answering. Check that it's running."}, 502)
        if r.status_code not in (200, 201):
            with lock:
                failures.append((time.time(), email))
            return self.send({"error": "That email and password don't match an Immich account."}, 401)
        token = r.json()["accessToken"]
        if not load("dashboard.json", {}).get("owner"):
            return self.send({"error": "Your rides aren't here yet. Run the dashboard setup again to fetch them from Strava."}, 503)
        try:
            if not allowed(token) and not guest(token):
                requests.post(IMMICH + "/auth/logout", headers=auth(token), timeout=10)
                return self.send({"error": "This account can't use this dashboard. Ask its owner to invite you."}, 403)
        except requests.RequestException:
            return self.send({"error": "Immich isn't answering. Check that it's running."}, 502)
        self.send({}, extra=[self.session(token)])

    def for_guest(self, who, path, body):
        """An invited friend's request goes to their own process. Everything that isn't on the list is refused."""
        if not riders.MAY.fullmatch(path):
            return self.send({"error": "not found"}, 404)
        if not riders.connected(who):
            return self.send({"error": "Connect your Strava first."}, 409)
        try:
            riders.pass_on(self, riders.door(who, os.path.abspath(__file__), os.path.join(STATE, "key.json")), body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except (OSError, http.client.HTTPException) as e:
            print("rider:", type(e).__name__, e, flush=True)
            self.close_connection = True
            try:
                self.send({"error": "Your rides can't be opened right now. Try again in a minute."}, 502)
            except OSError:
                pass

    def riders_list(self, token):
        """People with an account on this Immich, and whether they can use this dashboard."""
        if not IMMICH:
            return {"people": [], "can": False}
        r = requests.get(IMMICH + "/users", headers=auth(token), timeout=20)
        r.raise_for_status()
        in_, me = riders.load(), whose(token)
        return {"can": bool(SYNC), "client": load("strava.json", {}).get("client"), "most": riders.MOST, "here": self.here(),
                "people": [{"id": u["id"], "name": friends.tidy(u.get("name") or u.get("email") or ""), "email": u.get("email", ""), "invited": u["id"] in in_, "connected": riders.connected(u["id"])} for u in r.json() if u["id"] != me]}

    def manage(self, body):
        """Invites, copying to Immich, and connecting or disconnecting Strava."""
        try:
            if "application/json" not in self.headers.get("Content-Type", ""):
                return self.send({"error": "not found"}, 404)
            token = self.token()
            who, owner = guest(token), allowed(token)
            if not who and not owner:
                return self.send({"error": "sign in"}, 401)
            want = json.loads(body)
            if self.path == "/api/strava/start":
                client = load("strava.json", {}).get("client")
                if not client or not SYNC:
                    return self.send({"error": "Strava isn't set up on this dashboard."}, 503)
                state = secrets.token_urlsafe(32)
                with lock:
                    for k in [k for k, v in pending.items() if v[1] < time.time()]:
                        del pending[k]
                    pending[state] = (who or "owner", time.time() + 900)
                url = "https://www.strava.com/oauth/authorize?" + urlencode({"client_id": client, "response_type": "code", "redirect_uri": self.here() + "/strava", "approval_prompt": "auto", "scope": "read,activity:read_all", "state": state})
                return self.send({"url": url}, extra=[("Set-Cookie", f"immichcyclist_strava={state}; Path=/strava; Max-Age=900; HttpOnly; SameSite=Lax{self.secure()}")])
            if self.path == "/api/strava/leave":
                if not who:
                    return self.send({"error": "not found"}, 404)
                ok, d = tell_sync("leave", rider=who)
                if not ok:
                    return self.send({"error": d.get("error") or "That didn't work. Try again."}, 502)
                riders.forget(who)
                return self.send({})
            if not owner:
                return self.send({"error": "not found"}, 404)
            if self.path == "/api/copy":
                if want["do"] == "stop":
                    copying.state["stop"] = True
                elif want["do"] == "start" and copy_status(token, False)["can"] and not copying.state["running"]:
                    copy_start(token, bool(want.get("raws")))
                return self.send(copy_status(token, False))
            found = next(p for p in self.riders_list(token)["people"] if p["id"] == want["id"])
            if not want["on"] and found["connected"]:                           # their Strava data doesn't stay behind
                ok, d = tell_sync("leave", rider=found["id"])
                if not ok:
                    return self.send({"error": d.get("error") or "That didn't work. Try again."}, 502)
            riders.invite(found["id"], found["name"], bool(want["on"]))
            if not want["on"]:
                riders.forget(found["id"])
            self.send(self.riders_list(token))
        except StopIteration:
            self.send({"error": "That person doesn't have an account on your Immich."}, 404)
        except requests.RequestException:
            self.send({"error": "Immich or the Strava part isn't answering. Check that both are running."}, 502)
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            self.send({"error": str(e) if type(e) is ValueError and str(e).startswith("Strava allows") else "That didn't work. Close this and try again."}, 400)

    def strava_finish(self):
        """Strava sends the browser back here. The person was known when they left, and it has to be the same browser."""
        def back(problem=""):
            self.send(b"", 302, "text/plain", [("Location", "/" + (f"?strava={problem}" if problem else "")), ("Cache-Control", "no-store"), ("Set-Cookie", "immichcyclist_strava=; Path=/strava; Max-Age=0; HttpOnly; SameSite=Lax")])
        given, state = parse_qs(urlsplit(self.path).query), self.cookie("immichcyclist_strava") or ""
        with lock:
            who, until = pending.pop(state, (None, 0)) if state and hmac.compare_digest(state.encode(), given.get("state", [""])[0].encode()) else (None, 0)
        if not who or until < time.time():
            return back("expired")
        if "code" not in given:
            return back("canceled")
        if not {"activity:read", "activity:read_all"} & set(given.get("scope", [""])[0].split(",")):
            return back("scope")
        if who != "owner" and who not in riders.load():
            return back("refused")
        try:
            ok, d = tell_sync("join", rider=who, code=given["code"][0])
        except requests.RequestException:
            return back("down")
        if ok and who != "owner":
            riders.stop(who)
        back("" if ok else d.get("why") or "refused")

    def friend(self, body):
        try:
            token = self.token()
            if "application/json" not in self.headers.get("Content-Type", ""):
                return self.send({"error": "not found"}, 404)
            if not allowed(token):
                return self.send({"error": "sign in"}, 401)
            want = json.loads(body)
            if want["do"] in ("add", "remove") and int(want["ride"]) not in {r["id"] for r in rides_sorted()}:
                raise ValueError
            friends.change(want.get("ride"), want["do"], want["name"])
            self.send({r["id"]: r["with"] for r in ride_list(token)} if want["do"] in ("me", "notme") else next(r["with"] for r in ride_list(token) if r["id"] == int(want["ride"])))
        except (ValueError, KeyError, TypeError, AttributeError):
            self.send({"error": "That name didn't work. Try again."}, 400)
        except requests.RequestException:
            self.send({"error": "Immich isn't answering. Check that it's running."}, 502)

    def share(self, body):
        try:
            if "application/json" not in self.headers.get("Content-Type", ""):
                return self.send({"error": "not found"}, 404)
            token = self.token()
            if not allowed(token):
                return self.send({"error": "sign in"}, 401)
            self.send(share_do(token, json.loads(body)))
        except shares.ShareError as e:
            self.send({"error": str(e)}, 422)
        except (ValueError, KeyError, TypeError, AttributeError):
            self.send({"error": "That didn't work. Close this and try again."}, 400)
        except requests.RequestException:
            self.send({"error": "Immich isn't answering. Check that it's running."}, 502)

    def add_ride(self, size):
        """One ride file from the sharing window. Nothing is read until the person is known."""
        self.close_connection = True
        try:
            if self.headers.get("Content-Type") != "application/octet-stream":
                return self.send({"error": "not found"}, 404)
            if not allowed(self.token()):
                return self.send({"error": "sign in"}, 401)
            if not 0 < size <= shares.MOST:
                return self.send({"error": "That file is too big to be a ride."}, 413)
            data = self.rfile.read(size)
            name = parse_qs(urlsplit(self.path).query).get("name", ["ride"])[0]
            id = shares.add_file(data, name, ride_starts())
            self.send({"id": id, "country": places.get(id)})
        except shares.ShareError as e:
            self.send({"error": str(e)}, 422)
        except (ValueError, OSError, EOFError):
            self.send({"error": "That file couldn't be read. Download it again."}, 400)
        except requests.RequestException:
            self.send({"error": "Immich isn't answering. Check that it's running."}, 502)

    def shared(self, id, name):
        """A public page. Visitors aren't signed in, so this only ever hands out finished files. Drafts are for the owner."""
        draft = urlsplit(self.path).query == "draft"
        if draft and not allowed(self.token()):
            draft = False
        if name and name.endswith(".mp4"):
            return self.film(shares.page(id, name, draft, True))
        if name == "comments.json":
            said = comments.public(id, draft)
            return self.send({"error": "not found"}, 404) if said is None else self.send({"comments": said, "draft": draft}, extra=[("Cache-Control", "no-store")])
        data = shares.page(id, name or "index.json", draft)
        if name:
            if not data:
                return self.send({"error": "not found"}, 404)
            if name.endswith(".jpg"):
                return self.send(data, kind="image/jpeg", extra=[("Cache-Control", "private, max-age=86400")])
            packed = "gzip" in self.headers.get("Accept-Encoding", "")
            return self.send(data if packed else gzip.decompress(data), kind="application/json", packed=packed, extra=[("Cache-Control", "private, no-cache"), ("Vary", "Accept-Encoding")])
        with open(os.path.join(WEB, "share.html"), encoding="utf-8") as f:
            text = f.read()
        if data:
            text = text.replace("<title>Shared rides</title>", f"<title>{html.escape(json.loads(gzip.decompress(data))['title'])}</title>")
        self.send(text.encode(), 200 if data else 404, "text/html; charset=utf-8", [("Cache-Control", "no-cache"), ("Referrer-Policy", "strict-origin-when-cross-origin")])

    def comment(self, id, body):
        """A visitor's comment on a shared page. No sign-in, so it's short, limited, and waits for the owner."""
        try:
            if "application/json" not in self.headers.get("Content-Type", "") or len(body) > 12000 or self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
                return self.send({"error": "not found"}, 404)
            want = json.loads(body)
            if not isinstance(want, dict):
                raise ValueError
            comments.add(id, want, self.visitor())
            self.send({})
        except comments.CommentError as e:
            self.send({"error": str(e)}, 422)
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            self.send({"error": "That comment couldn't be sent. Reload the page and try again."}, 400)
        except OSError as e:
            print("comments:", type(e).__name__, e, flush=True)
            self.send({"error": "Comments can't be saved right now. Try again later."}, 503)

    def comments(self, body=None):
        """For the owner: reading, approving, deleting and answering."""
        try:
            if body is not None:
                if "application/json" not in self.headers.get("Content-Type", ""):
                    return self.send({"error": "not found"}, 404)
                if not allowed(self.token()):
                    return self.send({"error": "sign in"}, 401)
                want = json.loads(body)
                comments.change(str(want["country"]), str(want["id"]), want["do"], want.get("text"))
            self.send(comments.listed({r["id"]: r["name"] for r in rides_sorted()}), extra=[("Cache-Control", "no-store")])
        except comments.CommentError as e:
            self.send({"error": str(e)}, 422)
        except StopIteration:
            self.send({"error": "That comment isn't there anymore."}, 404)
        except (ValueError, KeyError, TypeError, AttributeError):
            self.send({"error": "That didn't work. Close this and try again."}, 400)
        except requests.RequestException:
            self.send({"error": "Immich isn't answering. Check that it's running."}, 502)

    def film(self, path):
        """A clip, or the part of it the browser asks for. Phones won't play video without that."""
        if not path:
            return self.send({"error": "not found"}, 404)
        with open(path, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
            a, b = 0, size - 1
            if m and (m[1] or m[2]):
                a, b = (int(m[1]), min(size - 1, int(m[2]) if m[2] else size - 1)) if m[1] else (max(0, size - int(m[2])), size - 1)
                if a > b:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    return self.end_headers()
            else:
                m = None
            self.send_response(206 if m else 200)
            for k, v in (("Content-Type", "video/mp4"), ("Content-Length", str(b - a + 1)), ("Accept-Ranges", "bytes"), ("Cache-Control", "private, max-age=86400"), ("X-Content-Type-Options", "nosniff"), ("X-Robots-Tag", "noindex")):
                self.send_header(k, v)
            if m:
                self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
            self.end_headers()
            f.seek(a)
            left = b - a + 1
            while left > 0:
                chunk = f.read(min(262144, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    def sync(self, ask):
        """When Strava was last checked, and whether there's a newer ride. ask: starts a check first."""
        if ask:
            if not SYNC or "application/json" not in self.headers.get("Content-Type", ""):
                return self.send({"error": "not found"}, 404)
            try:
                if not allowed(self.token()):
                    return self.send({"error": "sign in"}, 401)
                if not tell_sync("check")[0]:
                    raise requests.RequestException
            except requests.RequestException:
                return self.send({"error": "The part that gets rides from Strava isn't running."}, 502)
        s, rides = load("status.json", {}), rides_sorted()                      # left: routes still to come
        self.send({"can": bool(SYNC), "at": s.get("at"), "problem": s.get("problem", ""), "left": s.get("left", 0), "now": time.time(), "count": len(rides), "latest": rides[-1]["id"] if rides else None})

    def words(self, body):
        """Saves a story for a ride, or a caption for a photo."""
        try:
            if "application/json" not in self.headers.get("Content-Type", ""):
                return self.send({"error": "not found"}, 404)
            if not allowed(self.token()):
                return self.send({"error": "sign in"}, 401)
            want = json.loads(body)
            if want.get("photo"):
                if not re.fullmatch(UUID, want["photo"]):
                    raise ValueError
                return self.send({"text": stories.change("photos", want["photo"], want["text"])})
            if int(want["ride"]) not in {r["id"] for r in rides_sorted()}:
                raise ValueError
            self.send({"text": stories.change("rides", int(want["ride"]), want["text"])})
        except (ValueError, KeyError, TypeError, AttributeError):
            self.send({"error": "That didn't save. Try again."}, 400)
        except OSError:
            self.send({"error": "That couldn't be saved. Check that the drive isn't full."}, 500)
        except requests.RequestException:
            self.send({"error": "Immich isn't answering. Check that it's running."}, 502)

    def make(self, body):
        token = self.token()
        try:
            if "application/json" not in self.headers.get("Content-Type", ""):
                return self.send({"error": "not found"}, 404)
            if not allowed(token):
                return self.send({"error": "sign in"}, 401)
            if not printing.acquire(timeout=90):
                return self.send({"error": "Another print is being made. Try again in a minute."}, 503)
            try:
                data, kind, name = make_print(token, json.loads(body))
            finally:
                printing.release()
            self.send(data, kind=kind, extra=[("Content-Disposition", "attachment; filename*=UTF-8''" + quote(name)), ("Cache-Control", "no-store")])
        except prints.PrintError as e:
            self.send({"error": str(e)}, 422)
        except (ValueError, KeyError, TypeError, AttributeError):
            self.send({"error": "Those print settings don't work. Close this and try again."}, 400)
        except requests.RequestException:
            self.send({"error": "Immich isn't answering. Check that it's running."}, 502)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def visitor(self):
        """Who's asking. Behind the web server on this network, that's the last address it adds."""
        near = self.client_address[0]
        sent = self.headers.get("X-Forwarded-For", "").split(",")[-1].strip()
        return sent if sent and re.match(r"(10\.|127\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|::1$|::ffff:|f[cd])", near) else near

    def make_shared(self, id, draft, body):
        """A print for a visitor of a shared page. No sign-in, so it's limited, and uses only the page's own files."""
        try:
            if "application/json" not in self.headers.get("Content-Type", "") or len(body) > 8000:
                return self.send({"error": "not found"}, 404)
            token = self.token()
            owner = bool(token) and allowed(token)
            want = json.loads(body)
            if want["kind"] == "test":
                want = {k: want.get(k) for k in ("kind", "form", "magnet", "deep", "colors", "bedx", "bedy")}
            page = public_rides(id, want, draft and owner)
            if not page:
                return self.send({"error": "This page isn't here anymore, or its rides can't be printed."}, 404)
            key = hashlib.sha256(json.dumps([id, draft and owner, (shares.index().get(id, {}).get("draft" if draft and owner else "live") or {}).get("at"), want], sort_keys=True).encode()).digest()
            got = turns.kept.get(key)
            if not got:
                if not owner and not turns.take(self.visitor(), want.get("form") != "preview"):
                    return self.send({"error": "Lots of prints are being made right now. Try again in a while."}, 429)
                try:
                    if not printing.acquire(timeout=60):
                        return self.send({"error": "Another print is being made. Try again in a minute."}, 503)
                    try:
                        got = make_print(None, want, page)
                    finally:
                        printing.release()
                finally:
                    if not owner:
                        turns.done()
                if want.get("form") == "preview":
                    turns.keep(key, got)
            data, kind, name = got
            self.send(data, kind=kind, extra=[("Content-Disposition", "attachment; filename*=UTF-8''" + quote(name)), ("Cache-Control", "no-store")])
        except prints.PrintError as e:
            self.send({"error": str(e)}, 422)
        except (ValueError, KeyError, TypeError, AttributeError, IndexError):
            self.send({"error": "Those print settings don't work. Close this and try again."}, 400)
        except requests.RequestException:
            self.send({"error": "The dashboard can't make prints right now. Try again later."}, 502)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def secure(self):
        return "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""

    def do_GET(self):
        path = self.path.split("?")[0]
        try:
            if path == "/strava" and not RIDER:
                return self.strava_finish()
            if path == "/oauth" and IMMICH and not RIDER:
                return self.oauth_finish()
            if path == "/api/signin":
                return self.send(signin(), extra=[("Cache-Control", "no-store")])
            m = re.fullmatch(rf"/share/({shares.ID})(?:/([\w/]+\.(?:json|jpg|mp4)))?", path)
            if m:
                return self.shared(m[1], m[2])
            if not path.startswith("/api/"):
                return self.static("index.html" if path == "/" else path.lstrip("/"))
            token = self.token()
            if RIDER and path.startswith(("/api/share", "/api/comments")):
                return self.send({"error": "not found"}, 404)
            who = guest(token)
            if path == "/api/me":
                if who or allowed(token):
                    return self.send({"owner": not who and not RIDER, "connected": not who or riders.connected(who), "can": bool(SYNC and load("strava.json", {}).get("client"))})
            elif who:
                return self.for_guest(who, path, None)
            if not allowed(token):
                return self.send({"error": "sign in"}, 401)
            if path == "/api/riders" and not RIDER:
                return self.send(self.riders_list(token))
            if path == "/api/copy" and not RIDER:
                return self.send(copy_status(token))
            if path == "/api/config":
                printer = prints.settings(os.path.join(STATE, "printer.3mf"))
                return self.send({"immich": PUBLIC_IMMICH, "bed": printer[2] if printer else BED, "project": bool(printer), "site": PUBLIC_SITE, "guest": bool(RIDER),
                                  "notice": apple.state["problem"] or ("Copying photos to Immich isn't finished. Open Settings to continue." if not RIDER and not copying.state["running"] and copying.unchecked() else "")})
            if path == "/api/sync":
                return self.sync(False)
            if path == "/api/rides":
                return self.send(ride_list(token))
            if path == "/api/friends":
                return self.send(everyone(token))
            if path == "/api/share":
                return self.send(share_status(parse_qs(urlsplit(self.path).query).get("country", [""])[0]))
            if path == "/api/comments":
                return self.comments()
            if path == "/api/share/photos":
                q = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                return self.send({k: [[p["id"], int(p["video"])] for p in v] for k, v in ride_photos(token, q.get("country", [""])[0], "every" in q).items()})
            m = re.fullmatch(r"/api/rides/(\d+)/places", path)
            if m:                                                              # names for Ride along, from OpenStreetMap
                t = load_track(int(m[1])) if any(r["id"] == int(m[1]) for r in rides_sorted()) else None
                P, A = (t or {}).get("p") or [], (t or {}).get("a") or []
                return self.send(landmarks.along([[[*q, A[i] if len(A) == len(P) and A[i] is not None else math.nan] for i, q in enumerate(P)]]))
            m = re.fullmatch(r"/api/rides/(\d+)", path)
            if m:
                d = ride_detail(token, int(m[1]))
                return self.send(d) if d else self.send({"error": "not found"}, 404)
            m = re.fullmatch(rf"/api/photo/({UUID})/(thumbnail|preview|video)", path)
            if m:
                return self.media(token, m[1], m[2])
            self.send({"error": "not found"}, 404)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except requests.RequestException:
            self.send({"error": "Immich isn't answering. Check that it's running."}, 502)

    def static(self, name):
        full = os.path.realpath(os.path.join(WEB, name))
        if not full.startswith(os.path.realpath(WEB) + os.sep) or not os.path.isfile(full):
            return self.send({"error": "not found"}, 404)
        with open(full, "rb") as f:
            body = f.read()
        ext = os.path.splitext(full)[1]
        self.send(body, kind=MIME.get(ext, "application/octet-stream"), extra=[("Cache-Control", "no-cache" if name in ("index.html", "app.js", "print.js", "print.css", "share.html", "share.js", "sharing.js", "along.js", "along.css", "settings.js", "comments.js") else "max-age=604800")])

    def media(self, token, id, size):
        if apple.find(id):
            if size == "video":
                return self.film(apple.plain_movie(id) if "plain" in urlsplit(self.path).query else apple.movie(id))
            data = apple.picture(id, size == "thumbnail")
            return self.send(data, kind="image/jpeg", extra=[("Cache-Control", "private, max-age=86400")]) if data else self.send({"error": "no picture"}, 404)
        if not IMMICH:
            return self.send({"error": "not found"}, 404)
        h = dict(auth(token), **{"Accept-Encoding": "identity"})
        if self.headers.get("Range"):
            h["Range"] = self.headers["Range"]
        url = f"{IMMICH}/assets/{id}/video/playback" if size == "video" else f"{IMMICH}/assets/{id}/thumbnail?size={size}"
        with requests.get(url, headers=h, stream=True, timeout=60) as r:
            if r.status_code not in (200, 206):
                return self.send({"error": "no picture"}, 404)
            length = r.headers.get("Content-Length")
            self.send_response(r.status_code)
            self.send_header("Content-Type", r.headers.get("Content-Type", "application/octet-stream"))
            for k in ("Content-Length", "Content-Range", "Accept-Ranges"):
                if r.headers.get(k):
                    self.send_header(k, r.headers[k])
            if not length:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.send_header("Cache-Control", "private, max-age=86400")
            self.end_headers()
            for chunk in r.iter_content(65536):
                self.wfile.write(chunk)


if __name__ == "__main__" and RIDER:
    threading.Thread(target=place_rides, daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
elif __name__ == "__main__":
    print(f"immichcyclist is running on port {PORT}", flush=True)
    threading.Thread(target=riders.tidy, daemon=True).start()
    threading.Thread(target=place_rides, daemon=True).start()
    threading.Thread(target=watch_inbox, daemon=True).start()
    threading.Thread(target=apple.watch, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
