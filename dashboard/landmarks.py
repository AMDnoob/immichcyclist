"""Lakes, rivers and passes for prints, and the names of places for Ride along.

Maps up to 600 km across use OpenStreetMap through the free Overpass service: one question per map, kept for 90 days.
Larger maps use Natural Earth, which has the world's big lakes and rivers and is built in."""
import hashlib, json, math, os, time
import requests

URL = os.environ.get("OVERPASS_URL", "https://overpass-api.de/api/interpreter")
CACHE = os.environ.get("CACHE_DIR", "/cache")
WEB = os.environ.get("WEB_DIR", "/web")
CLOSE, WIDE = 130, 600   # km: up to here every river, and up to here only the ones with an encyclopedia entry
KEEP = 90 * 86400
AGENT = "immichcyclist/1.0 (self-hosted ride dashboard)"
MOST = 90              # questions a day. The service asks apps to stay under about 100.
big, asked = {}, []


def ask(box, close):
    """box: (south, west, north, east) in degrees. Answers are kept on disk, so asking again asks nothing."""
    known = "" if close else '["wikidata"]'
    q = (head(box) +
         f'(way["natural"="water"]["name"]{known}["water"!~"^(river|stream|canal|ditch|pond)$"];relation["natural"="water"]["name"]{known}["water"!~"^(river|stream|canal)$"];);out geom qt;'
         + ('way["waterway"="river"];out geom qt;' if close else 'relation["waterway"="river"]["wikidata"];out geom qt;') +
         '(node["mountain_pass"="yes"]["name"];node["natural"="saddle"]["name"];);out qt;')
    return answer(q)


def head(box):
    b = ",".join(f"{v:.3f}" for v in (math.floor(box[0] * 50) / 50, math.floor(box[1] * 50) / 50, math.ceil(box[2] * 50) / 50, math.ceil(box[3] * 50) / 50))
    return f"[out:json][timeout:50][maxsize:268435456][bbox:{b}];"


def answer(q):
    path = os.path.join(CACHE, "osm-" + hashlib.sha256(q.encode()).hexdigest()[:24] + ".json")
    try:
        if time.time() - os.stat(path).st_mtime < KEEP:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
    except (OSError, ValueError):
        pass
    asked[:] = [t for t in asked if t > time.time() - 86400]
    if len(asked) >= MOST:
        raise ValueError("enough for today")
    asked.append(time.time())
    r = requests.post(URL, data={"data": q}, headers={"User-Agent": AGENT}, timeout=60)
    r.raise_for_status()
    found = r.json()
    if "error" in str(found.get("remark", "")):
        raise ValueError("cut short")
    os.makedirs(CACHE, exist_ok=True)
    with open(path + ".new", "w", encoding="utf-8") as f:
        json.dump(found, f)
    os.replace(path + ".new", path)
    return found


def rings(ways):
    """Joins the pieces of an outline end to end: [closed ring]"""
    left, out = [w for w in ways if len(w) > 1], []
    while left:
        ring = list(left.pop())
        while ring[0] != ring[-1]:
            for k, w in enumerate(left):
                if w[0] == ring[-1] or w[-1] == ring[-1]:
                    ring += (w if w[0] == ring[-1] else w[::-1])[1:]
                    left.pop(k)
                    break
            else:
                break
        if ring[0] == ring[-1] and len(ring) > 3:
            out.append(ring)
    return out


def near(box):
    """{"lakes": [(outer rings, holes)], "rivers": [(name, line)], "passes": [(lat, lon, name, meters or None)]}, points as (lat, lon)"""
    mid = math.radians((box[0] + box[2]) / 2)
    span = max((box[2] - box[0]) * 111, (box[3] - box[1]) * 111 * math.cos(mid))
    if span > WIDE:
        return world(box)
    line = lambda g: [(p["lat"], p["lon"]) for p in g or [] if p]
    ways = lambda e, roles: [line(m.get("geometry")) for m in e.get("members", []) if m["type"] == "way" and (m.get("role") or "") in roles]
    lakes, rivers, passes = [], [], []
    for e in ask(box, span <= CLOSE)["elements"]:
        t = e.get("tags", {})
        if t.get("landuse") == "harbour" or t.get("leisure") == "marina" or t.get("water") in ("harbour", "wastewater", "basin", "moat"):
            continue
        if e["type"] == "node":
            try:
                high = float(str(t.get("ele", "")).replace("m", "").replace(",", "").strip())
            except ValueError:
                high = None
            passes.append((e["lat"], e["lon"], t.get("name:en") or t["name"], high))
        elif "waterway" in t:
            rivers += [(t.get("name"), w) for w in ([line(e.get("geometry"))] if e["type"] == "way" else ways(e, ("", "main_stream")))]
        elif e["type"] == "way":
            lakes.append((rings([line(e.get("geometry"))]), []))
        else:
            lakes.append((rings(ways(e, ("", "outer"))), rings(ways(e, ("inner",)))))
    return {"lakes": [x for x in lakes if x[0]], "rivers": [r for r in rivers if len(r[1]) > 1], "passes": passes}


def world(box):
    if not big:
        for name in ("lakes", "rivers"):
            with open(os.path.join(WEB, f"{name}.geojson"), encoding="utf-8") as f:
                big[name] = [(x["properties"].get("name"), x["geometry"]) for x in json.load(f)["features"] if x.get("geometry") and x["geometry"]["coordinates"]]
    flip = lambda c: [(p[1], p[0]) for p in c]
    touches = lambda c: any(box[0] <= a <= box[2] and box[1] <= b <= box[3] for a, b in c)
    lakes, rivers = [], []
    for _, g in big["lakes"]:
        for poly in g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]:
            if poly and touches(flip(poly[0])):
                lakes.append(([flip(poly[0])], [flip(h) for h in poly[1:]]))
    for name, g in big["rivers"]:
        rivers += [(name, r) for r in map(flip, g["coordinates"] if g["type"] == "MultiLineString" else [g["coordinates"]]) if len(r) > 1 and touches(r)]
    return {"lakes": lakes, "rivers": rivers, "passes": []}


# ---------- names along a ride ----------
# kind: (weight, how far from the road it can be, and how far apart names of this sort stay), in meters
SORTS = {"city": (5, 9000, 9000), "town": (4, 5000, 5000), "suburb": (2, 1500, 5000), "village": (2, 1800, 5000), "pass": (6, 500, 800), "peak": (3, 7000, 9000)}


def along(pieces, most=45):
    """Towns, passes and mountains near a ride: [[name, kind, lat, lon, meters along, meters away, height or None]], in the order you meet them.
    pieces: arrays of (lat, lon, altitude, ...). Only the box around them is asked for. Without an answer there are no names, and that's fine."""
    import numpy as np
    pieces = [np.asarray(p, float) for p in pieces if len(p) > 1]
    if not pieces:
        return []
    low, high = np.min([p[:, :2].min(0) for p in pieces], 0), np.max([p[:, :2].max(0) for p in pieces], 0)
    mid = math.cos(math.radians((low[0] + high[0]) / 2))
    span = max((high[0] - low[0]) * 111, (high[1] - low[1]) * 111 * mid)
    if span > WIDE:
        return []
    close, out = span <= CLOSE, .05
    box = (low[0] - out, low[1] - out / mid, high[0] + out, high[1] + out / mid)
    q = (head(box) + f'(node["place"~"^(city|town{"|village|suburb" if close else ""})$"]["name"];node["mountain_pass"="yes"]["name"];'
         + ('node["natural"="saddle"]["name"];node["natural"="peak"]["name"]["ele"];' if close else "") + ");out qt 9000;")
    try:
        found = answer(q)["elements"]
    except (requests.RequestException, ValueError, KeyError, OSError):
        return []
    P, D, before = [], [], 0.0
    flat = lambda a: np.stack([a[:, 1] * 111320 * mid, a[:, 0] * 110574], 1)
    for p in pieces:
        xy = flat(p)
        d = np.r_[0, np.cumsum(np.hypot(*np.diff(xy, axis=0).T))]
        even = np.linspace(0, d[-1], max(2, int(d[-1] // 80) + 1))
        P.append(np.stack([np.interp(even, d, xy[:, k]) for k in (0, 1)], 1)); D.append(before + even)
        before += d[-1]
    P, D = np.concatenate(P), np.concatenate(D)
    top = max((float(np.nanmax(p[:, 2])) for p in pieces if p.shape[1] > 2 and not np.isnan(p[:, 2]).all()), default=0)
    some = []
    for e in found:
        t = e.get("tags", {})
        name = " ".join(str(t.get("name:en") or t.get("name") or "").split())[:60]
        if e.get("type") != "node" or not name:
            continue
        kind = t["place"] if t.get("place") in SORTS else "peak" if t.get("natural") == "peak" else "pass"
        try:
            ele = float(str(t.get("ele", "")).replace("m", "").replace(",", "").strip())
        except ValueError:
            ele = None
        if kind == "peak" and (ele is None or ele < top * .6 or ele < 150):
            continue
        weight, reach, _ = SORTS[kind]
        far = np.hypot(*(P - flat(np.array([[e["lat"], e["lon"]]]))).T)
        k = int(far.argmin())
        if far[k] <= reach:
            some.append((weight + (min(ele / 4000, 1) if kind == "peak" else 0) - far[k] / reach, name, kind, e["lat"], e["lon"], D[k], far[k], ele))
    some.sort(key=lambda x: -x[0])
    kept, spread = [], before / 30
    for x in some:
        apart = min(SORTS[x[2]][2], max(spread, 600))
        same = [y for y in kept if y[1] == x[1] or (y[2] in ("peak", "pass")) == (x[2] in ("peak", "pass"))]
        if len(kept) < most and all(abs(y[5] - x[5]) > apart and y[1] != x[1] for y in same):
            kept.append(x)
    return [[x[1], x[2], round(x[3], 5), round(x[4], 5), round(float(x[5])), round(float(x[6])), None if x[7] is None else round(x[7])] for x in sorted(kept, key=lambda x: x[5])]
