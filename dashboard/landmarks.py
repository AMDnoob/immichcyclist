"""Lakes, rivers and passes for prints.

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
    """box: (south, west, north, east) in degrees. Answers are kept on disk, so making a print again asks nothing."""
    b = ",".join(f"{v:.3f}" for v in (math.floor(box[0] * 50) / 50, math.floor(box[1] * 50) / 50, math.ceil(box[2] * 50) / 50, math.ceil(box[3] * 50) / 50))
    known = "" if close else '["wikidata"]'
    q = (f'[out:json][timeout:50][maxsize:268435456][bbox:{b}];'
         f'(way["natural"="water"]["name"]{known}["water"!~"^(river|stream|canal|ditch|pond)$"];relation["natural"="water"]["name"]{known}["water"!~"^(river|stream|canal)$"];);out geom qt;'
         + ('way["waterway"="river"];out geom qt;' if close else 'relation["waterway"="river"]["wikidata"];out geom qt;') +
         '(node["mountain_pass"="yes"]["name"];node["natural"="saddle"]["name"];);out qt;')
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
