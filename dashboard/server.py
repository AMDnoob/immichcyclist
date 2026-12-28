"""immichcyclist: your Strava rides on a map, with the photos you took along the way.

Sign-in uses your Immich account. Photos come straight from Immich with your own sign-in,
and only the Immich user whose rides these are can open the dashboard.
"""
import bisect, gzip, json, math, os, re, threading, time
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote
import requests
import prints

IMMICH = os.environ.get("IMMICH_URL", "http://immich-server:2283").rstrip("/") + "/api"
STATE = os.environ.get("STATE_DIR", "/state")
WEB = os.environ.get("WEB_DIR", "/web")
PORT = int(os.environ.get("PORT", "3033"))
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
        r = requests.post(IMMICH + "/search/metadata", headers=auth(token), json={"withExif": True, "size": 1000, "page": page}, timeout=120)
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
                        "base": base.lower(), "raw": ext.lower() in RAW, "camera": e.get("model") or ""})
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
    rides, count = rides_sorted(), {}
    starts = [r["start"] for r in rides]
    for p in all_photos(token):
        k = bisect.bisect_right(starts, p["when"])
        for r in reversed(rides[max(0, k - 4):k]):
            if p["when"] <= r["end"]:
                count[r["id"]] = count.get(r["id"], 0) + 1
                break
    return [{"id": r["id"], "name": r["name"], "type": r["type"], "local": r.get("local"), "dist": r.get("dist", 0), "climb": r.get("climb", 0),
             "moving": r.get("moving", 0), "line": r.get("line", ""), "photos": count.get(r["id"], 0), "country": places.get(r["id"], "")} for r in reversed(rides)]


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
    size = min(260.0, max(80.0, float(want.get("size", 180))))
    hills = min(2.5, max(.4, float(want.get("hills", 1))))
    kind, form = want.get("kind"), want.get("form")
    if form not in ("preview", "3mf", "stl"):
        raise ValueError
    title, detail, fine = prints.clean(want.get("title", ""), 90), prints.clean(want.get("detail", ""), 90), form != "preview"
    with lock:
        if not detailed:
            detailed.extend(shapes("countries-10m.json"))
    if kind == "ride":
        d = ride_detail(token, int(want["id"]))
        if not d:
            raise prints.PrintError("That ride isn't here anymore.")
        spots = d["photos"] if want.get("photos") else []
        if want.get("style") == "profile":
            parts, info = prints.profile([p[:2] for p in d["points"]], [p["d"] for p in spots if p["d"] is not None], title, detail, size, hills, fine)
        else:
            tracks = full_routes([d])
            lats, lons = [p[0] for t in tracks for p in t] or [0], [p[1] for t in tracks for p in t] or [0]
            near = [rings for _, b, rings in detailed if b[0] < max(lons) + 1 and b[2] > min(lons) - 1 and b[1] < max(lats) + 1 and b[3] > min(lats) - 1]
            parts, info = prints.relief(tracks, [(p["lat"], p["lon"]) for p in spots if p["lat"] is not None], title, detail, size, hills, fine, None, near)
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
        parts, info = prints.relief(tracks, spots, title, detail, size, hills, fine, outline, near)
        info["rides"] = len(tracks)
    else:
        raise ValueError
    name = re.sub(r"[^\w\- ]+", "", title or "ride").strip()[:60] or "ride"
    if form == "preview":
        return prints.as_preview(parts, info), "application/octet-stream", name
    if form == "stl":
        return prints.as_stl(parts), "model/stl", name + ".stl"
    return prints.as_3mf(parts, name), "model/3mf", name + ".3mf"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def send(self, body, code=200, kind="application/json", extra=()):
        if not isinstance(body, bytes):
            body = json.dumps(body, separators=(",", ":")).encode()
        zipped = len(body) > 1500 and kind.split(";")[0] in ("application/json", "text/html", "text/css", "text/javascript") and "gzip" in self.headers.get("Accept-Encoding", "")
        if zipped:
            body = gzip.compress(body, 5)
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        if zipped:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Robots-Tag", "noindex")
        self.send_header("Content-Security-Policy", CSP)
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def token(self):
        try:
            c = SimpleCookie(self.headers.get("Cookie", "")).get("immichcyclist")
        except Exception:
            return None
        return c.value if c and re.fullmatch(r"[\w\-+/=.]{10,300}", c.value) else None

    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(size) if 0 <= size < 5000 else b""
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
        self.send({}, extra=[("Set-Cookie", f"immichcyclist={token}; Path=/; Max-Age=7776000; HttpOnly; SameSite=Strict{self.secure()}")])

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
            if not path.startswith("/api/"):
                return self.static("index.html" if path == "/" else path.lstrip("/"))
            token = self.token()
            if not allowed(token):
                return self.send({"error": "sign in"}, 401)
            if path == "/api/config":
                return self.send({"immich": PUBLIC_IMMICH})
            if path == "/api/rides":
                return self.send(ride_list(token))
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
        self.send(body, kind=MIME.get(ext, "application/octet-stream"), extra=[("Cache-Control", "no-cache" if name in ("index.html", "app.js", "print.js") else "max-age=604800")])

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
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
