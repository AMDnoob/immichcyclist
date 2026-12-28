"""immichcyclist: your Strava rides on a map, with the photos you took along the way.

Sign-in uses your Immich account. Photos come straight from Immich with your own sign-in,
and only the Immich user whose rides these are can open the dashboard.
"""
import base64, bisect, gzip, hashlib, hmac, html, json, math, os, re, secrets, threading, time
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit
import requests
import friends, prints, shares

IMMICH = os.environ.get("IMMICH_URL", "http://immich-server:2283").rstrip("/") + "/api"
STATE = os.environ.get("STATE_DIR", "/state")
WEB = os.environ.get("WEB_DIR", "/web")
PORT = int(os.environ.get("PORT", "3033"))
PUBLIC_SITE = os.environ.get("DASHBOARD_PUBLIC_URL", "").rstrip("/")      # used in the links you share
PUBLIC_IMMICH = os.environ.get("IMMICH_PUBLIC_URL", "").rstrip("/")      # used for "Open in Immich" when visiting over https
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
RAW = {".orf", ".arw", ".cr2", ".cr3", ".nef", ".raf", ".dng", ".rw2"}
MIME = {".html": "text/html; charset=utf-8", ".css": "text/css", ".js": "text/javascript", ".woff2": "font/woff2", ".png": "image/png", ".svg": "image/svg+xml"}
CSP = ("default-src 'self'; img-src 'self' data: https://tile.openstreetmap.org; style-src 'self' 'unsafe-inline'; "
       "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
lock = threading.Lock()
sessions, failures = {}, []      # failures: (time, email)
places = {}                       # ride id -> country
photos = {"at": 0, "list": [], "busy": False}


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


def allowed(token):
    """True only for a working Immich sign-in that belongs to the owner of these rides."""
    if not token:
        return False
    with lock:
        if sessions.get(token, 0) > time.time():
            return True
    r = requests.get(IMMICH + "/users/me", headers=auth(token), timeout=15)
    owner = load("dashboard.json", {}).get("owner")
    if r.status_code != 200 or not owner or r.json().get("id") != owner:
        return False
    with lock:
        sessions[token] = time.time() + 300
    return True


def fetch_photos(token):
    clocks, out, page = load("dashboard.json", {}).get("clocks", []), [], 1
    while page:
        r = requests.post(IMMICH + "/search/metadata", headers=auth(token), json={"withExif": True, "withPeople": True, "size": 1000, "page": page}, timeout=120)
        r.raise_for_status()
        a = r.json()["assets"]
        for x in a["items"]:
            if x.get("visibility") in ("hidden", "locked") or x.get("isTrashed"):
                continue
            e = x.get("exifInfo") or {}
            when = utc(x["fileCreatedAt"])
            for model, start, end, add in clocks:
                if e.get("model") == model and start <= when < end:
                    when += add
            base, ext = os.path.splitext(x["originalFileName"])
            out.append({"id": x["id"], "when": when, "lat": e.get("latitude"), "lon": e.get("longitude"), "video": x["type"] == "VIDEO",
                        "base": base.lower(), "raw": ext.lower() in RAW, "camera": e.get("model") or "",
                        "people": sorted({friends.tidy(q["name"]) for q in x.get("people") or [] if q.get("name") and not q.get("isHidden")})})
        page = int(a["nextPage"]) if a.get("nextPage") else None
    jpgs = {}
    for p in out:
        if not p["raw"]:
            jpgs.setdefault(p["base"], []).append(p["when"])
    out = [p for p in out if not (p["raw"] and any(abs(t - p["when"]) < 3 for t in jpgs.get(p["base"], [])))]
    return sorted(out, key=lambda p: p["when"])


def all_photos(token):
    """Photo list, kept for 10 minutes. An older list is used while a new one loads."""
    with lock:
        fresh, have = time.time() - photos["at"] < 600, bool(photos["at"])
        mine = not fresh and not photos["busy"]
        if mine:
            photos["busy"] = True

    def work():
        try:
            new = fetch_photos(token)
            with lock:
                photos.update(at=time.time(), list=new)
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
        r = requests.get(IMMICH + "/people", headers=auth(token), params={"size": 1000}, timeout=15)
        found = [p.get("name") for p in r.json().get("people", []) if not p.get("isHidden")] if r.status_code == 200 else []
    except (requests.RequestException, ValueError):
        found = []
    for name in found + [n for x in saved["rides"].values() for n in x.get("with", [])]:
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
        shown.append({"id": p["id"], "s": round(s), "d": None if d is None else round(d), "lat": p["lat"], "lon": p["lon"], "video": p["video"], "camera": p["camera"]})
    keep, points = max(1, len(P) // 1600), []
    for i in range(0, len(P), keep):
        points.append([round(D[i]), round(A[i], 1) if A else None, P[i][0], P[i][1], T[i]])
    if P and (len(P) - 1) % keep:
        points.append([round(D[-1]), round(A[-1], 1) if A else None, P[-1][0], P[-1][1], T[-1]])
    return {"id": id, "name": r["name"], "type": r["type"], "local": r.get("local"), "clock": (r["start"] + offset) % 86400, "dist": r.get("dist", 0),
            "climb": r.get("climb", 0), "moving": r.get("moving", 0), "line": r.get("line", ""), "points": points, "photos": shown}


try:
    BED = tuple(float(n) for n in os.environ.get("PRINTER_BED", "256x256").lower().split("x"))      # mm, when there's no printer.3mf
    assert len(BED) == 2 and min(BED) >= 100
except (ValueError, AssertionError):
    BED = (256.0, 256.0)
signins = {"at": 0, "is": None}
printing = threading.Lock()
detailed = []            # the finer outlines, loaded for the first print


def full_routes(rides):
    """Routes for a print: every point for a few rides, Strava's shorter version for many."""
    out = []
    for r in rides:
        p = (load_track(r["id"]) or {}).get("p") if len(rides) <= 60 else None
        p = p or decode(r.get("line") or "", 100000)
        if len(p) > 1:
            out.append(p[::max(1, len(p) // 4000)] + [p[-1]])
    return out


def make_print(token, want):
    """Builds a print from the page's choices. Returns (file, content type, name)."""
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
    base = max(number("base", 1.2, 20, prints.BASE), 5 if keys else 1.6 if cut else 1.2)
    printer = prints.settings(os.path.join(STATE, "printer.3mf"))
    bed = printer[2] if printer else (number("bedx", 100, 1000, BED[0]), number("bedy", 100, 1000, BED[1]))
    colors = want.get("colors")
    colors = colors if isinstance(colors, list) and len(colors) == 7 and all(re.fullmatch(r"#[0-9a-fA-F]{6}", str(c)) for c in colors) else None
    glue = want.get("color") == "glue" and want.get("style") != "profile"      # four-color terrain, with the route and title made to glue in
    layer = "0.12" if glue and want.get("smooth") else None
    if form not in ("preview", "3mf", "stl"):
        raise ValueError
    title, detail, fine = prints.clean(want.get("title", ""), 90), prints.clean(want.get("detail", ""), 90), form != "preview"
    with lock:
        if not detailed:
            detailed.extend(shapes("countries-10m.json"))
    extra = (0, 0) if cut else (2 * prints.FRAME, 2 * prints.FRAME + ((prints.STRIP if glue else 17) if title or detail else 0))
    scene = None
    if kind == "ride":
        d = ride_detail(token, int(want["id"]))
        if not d:
            raise prints.PrintError("That ride isn't here anymore.")
        spots = d["photos"] if want.get("photos") else []
        if want.get("style") == "profile":
            pieces, info = prints.profile([p[:2] for p in d["points"]], [p["d"] for p in spots if p["d"] is not None], title, detail, width or long, number("height", 35, 400), number("thick", 3, 60, 11), fine)
        else:
            tracks = full_routes([d])
            lats, lons = [p[0] for t in tracks for p in t] or [0], [p[1] for t in tracks for p in t] or [0]
            near = [rings for _, b, rings in detailed if b[0] < max(lons) + 1 and b[2] > min(lons) - 1 and b[1] < max(lats) + 1 and b[3] > min(lats) - 1]
            scene = prints.Scene(tracks, [(p["lat"], p["lon"]) for p in spots if p["lat"] is not None], long, width, depth, hill, base, None, near, extra=extra)
    elif kind == "country":
        where = str(want["country"])
        ids = {r["id"] for r in ride_list(token) if r["photos"]} if want.get("show") == "photos" else None
        rides = [r for r in rides_sorted() if places.get(r["id"]) == where and not r.get("type", "").startswith("Virtual") and (ids is None or r["id"] in ids)]
        tracks = full_routes(rides)
        if not tracks:
            raise prints.PrintError("There are no routes to print here.")
        outline = near = None
        if want.get("area") == "whole":
            outline = prints.main_land([rings for name, _, rings in detailed if name == where], tracks)
        else:
            tracks = prints.busiest(tracks)
        spots = []
        if want.get("photos"):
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
        near = [rings for _, b, rings in detailed if b[0] < max(lons) + 1 and b[2] > min(lons) - 1 and b[1] < max(lats) + 1 and b[3] > min(lats) - 1]
        scene = prints.Scene(tracks, spots, long, width, depth, hill, base, outline, near, extra=extra)
    else:
        raise ValueError
    if scene:
        if cut:
            pieces, info = prints.tiled(scene, cut, tile, keys, title, detail, fine, bed, glue)
        else:
            pieces, info = (prints.glued if glue else prints.one_piece)(scene, title, detail, fine), {}
        info.update(hill=round(scene.hill, 1), stretch=scene.stretch, base=base, rides=len(tracks), sea=scene.sea)
    info["glue"] = glue
    groups = [[p for p in pieces if bool(p.get("glue")) == g] for g in (False, True)]
    groups, tower = [g for g in groups if g], 0 if glue else prints.TOWER     # level color changes don't need a prime tower
    name = re.sub(r"[^\w\- ]+", "", title or "ride").strip()[:60] or "ride"
    if form == "preview":
        try:
            plates = [p for g in groups for p in prints.pack(g, bed, tower)]
            info.update(plates=len(plates), tower=glue or all(t for _, t in plates))
        except prints.PrintError as e:
            info["problem"] = str(e)
        return prints.as_preview(pieces, info), "application/octet-stream", name
    if form == "stl":
        if len(pieces) == 1:
            return prints.as_stl(pieces[0]["parts"]), "model/stl", name + ".stl"
        return prints.bundle([(f"{p['name']}.stl", prints.as_stl(p["parts"])) for p in pieces]), "application/zip", name + " STL.zip"
    files = []
    for g in groups:
        glued = bool(g[0].get("glue"))
        label = name + (", route and title" if glued else ", terrain" if len(groups) > 1 else "")
        if glued:                                                              # these print with their own filaments, from slot 1
            g = [{**p, "parts": [(a, b - 4, c) for a, b, c in p["parts"]]} for p in g]
        tints = colors and (colors[4:7] + ["#9b9ea0"] if glued else colors[:4])
        plates = prints.pack(g, bed, tower)
        if printer or len(plates) == 1:
            files.append((label + ".3mf", prints.as_3mf(plates, label, bed, printer, tints, layer)))
        else:
            files += [(f"{label}, plate {k + 1} of {len(plates)}.3mf", prints.as_3mf([p], label, bed)) for k, p in enumerate(plates)]
    if len(files) == 1:
        return files[0][1], "model/3mf", files[0][0]
    return prints.bundle(files), "application/zip", name + " 3MF.zip"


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
    return {"rides": listed, "id": id, "public": bool(share and share.get("public")),
            "live": share and share.get("live"), "draft": share and share.get("draft"), "job": job}


def share_do(want):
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
        shares.start(country, ids, prints.clean(want.get("title", ""), 90) or country, bool(want.get("names")), trim, ends)
    elif do == "publish":
        shares.publish(country)
    elif do == "stop":
        shares.stop(country)
    else:
        raise ValueError
    return share_status(country)


def signin():
    """Which ways to sign in Immich offers."""
    with lock:
        if signins["at"] > time.time() - 60:
            return signins["is"]
    f = requests.get(IMMICH + "/server/features", timeout=10)
    c = requests.get(IMMICH + "/server/config", timeout=10)
    f.raise_for_status(); c.raise_for_status()
    f, c = f.json(), c.json()
    found = {"oauth": bool(f.get("oauth")), "password": bool(f.get("passwordLogin", True)), "button": c.get("oauthButtonText") or "Sign in with OAuth"}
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
        zipped = not packed and len(body) > 1500 and kind.split(";")[0] in ("application/json", "text/html", "text/css", "text/javascript") and "gzip" in self.headers.get("Accept-Encoding", "")
        if zipped:
            body = gzip.compress(body, 5)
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
            if not allowed(token):
                requests.post(IMMICH + "/auth/logout", headers=auth(token), timeout=10)
                return back("other")
        except requests.RequestException:
            return back("down")
        except (ValueError, AttributeError):
            return back("refused")
        back(extra=[self.session(token)])

    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        if urlsplit(self.path).path == "/api/share/file":
            return self.add_ride(size)
        if not 0 <= size < 200000:
            self.close_connection = True
            return self.send({"error": "That's too big."}, 413)
        body = self.rfile.read(size)
        if self.path == "/api/logout":
            token = self.token()
            if token:
                with lock:
                    sessions.pop(token, None)
                try:
                    requests.post(IMMICH + "/auth/logout", headers=auth(token), timeout=10)
                except requests.RequestException:
                    pass
            return self.send({}, extra=[("Set-Cookie", "immichcyclist=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict")])
        if self.path == "/api/print":
            return self.make(body)
        if self.path == "/api/share":
            return self.share(body)
        if self.path == "/api/friends":
            return self.friend(body)
        if self.path == "/api/oauth/start":
            return self.oauth_start()
        if self.path != "/api/login" or "application/json" not in self.headers.get("Content-Type", ""):
            return self.send({"error": "not found"}, 404)
        try:
            d = json.loads(body)
            email, password = str(d["email"]).strip().lower(), str(d["password"])
        except (ValueError, KeyError, TypeError):
            return self.send({"error": "Enter your email and password."}, 400)
        with lock:
            failures[:] = [f for f in failures if f[0] > time.time() - 300]
            if sum(f[1] == email for f in failures) >= 10 or len(failures) >= 200:
                return self.send({"error": "Too many tries. Wait 5 minutes, then try again."}, 429)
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
        if not allowed(token):
            return self.send({"error": "This account isn't the one these rides belong to."}, 403)
        self.send({}, extra=[self.session(token)])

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
            if not allowed(self.token()):
                return self.send({"error": "sign in"}, 401)
            self.send(share_do(json.loads(body)))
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
        data = shares.page(id, name or "index.json", draft)
        if name:
            if not data:
                return self.send({"error": "not found"}, 404)
            packed = "gzip" in self.headers.get("Accept-Encoding", "")
            return self.send(data if packed else gzip.decompress(data), kind="application/json", packed=packed, extra=[("Cache-Control", "private, no-cache"), ("Vary", "Accept-Encoding")])
        with open(os.path.join(WEB, "share.html"), encoding="utf-8") as f:
            text = f.read()
        if data:
            text = text.replace("<title>Shared rides</title>", f"<title>{html.escape(json.loads(gzip.decompress(data))['title'])}</title>")
        self.send(text.encode(), 200 if data else 404, "text/html; charset=utf-8", [("Cache-Control", "no-cache"), ("Referrer-Policy", "strict-origin-when-cross-origin")])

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

    def secure(self):
        return "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""

    def do_GET(self):
        path = self.path.split("?")[0]
        try:
            if path == "/oauth":
                return self.oauth_finish()
            if path == "/api/signin":
                return self.send(signin(), extra=[("Cache-Control", "no-store")])
            m = re.fullmatch(rf"/share/({shares.ID})(?:/([\w/]+\.json))?", path)
            if m:
                return self.shared(m[1], m[2])
            if not path.startswith("/api/"):
                return self.static("index.html" if path == "/" else path.lstrip("/"))
            token = self.token()
            if not allowed(token):
                return self.send({"error": "sign in"}, 401)
            if path == "/api/config":
                printer = prints.settings(os.path.join(STATE, "printer.3mf"))
                return self.send({"immich": PUBLIC_IMMICH, "bed": printer[2] if printer else BED, "project": bool(printer), "site": PUBLIC_SITE})
            if path == "/api/rides":
                return self.send(ride_list(token))
            if path == "/api/friends":
                return self.send(everyone(token))
            if path == "/api/share":
                return self.send(share_status(parse_qs(urlsplit(self.path).query).get("country", [""])[0]))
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
        self.send(body, kind=MIME.get(ext, "application/octet-stream"), extra=[("Cache-Control", "no-cache" if name in ("index.html", "app.js", "print.js", "share.html", "share.js", "sharing.js") else "max-age=604800")])

    def media(self, token, id, size):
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


if __name__ == "__main__":
    print(f"immichcyclist is running on port {PORT}", flush=True)
    threading.Thread(target=place_rides, daemon=True).start()
    threading.Thread(target=watch_inbox, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
