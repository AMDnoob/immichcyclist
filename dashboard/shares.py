"""Public pages of a country's rides, for other riders to plan with.

Strava's rules don't let an app show data from its API to anyone but you, so everything on a public page
is read from files you downloaded from Strava yourself: the whole archive (state/export) or single rides added in
the browser. The API is only used to tell which ride is which.

A public page is a folder of finished files. Visitors get those files and nothing else.
Starts, finishes and places you often set out from are cut away before anything is written.
Photos and clips go on a page only if you choose them. They're saved as new files, without the date, place or camera in the originals.
"""
import gzip, hashlib, hmac, html, io, json, math, os, re, secrets, shutil, struct, subprocess, threading, time
import csv
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from PIL import Image, ImageOps
import landmarks

STATE = os.environ.get("STATE_DIR", "/state")
HOME = os.environ.get("SHARES_DIR", "/shares")
EXPORT = os.path.join(STATE, "export")
OWN = os.path.join(HOME, "files")
MOST = 60_000_000      # bytes in one ride file
OFTEN = 5              # this many starts and finishes in one spot make it a place to hide on every ride
WIDE = 1000            # meters hidden around those places, at least
CLIPS, CLIP = 150, 60   # the most video clips on one page, and the most seconds of each
PHOTOS = 5000          # the most photos on one page
GAP = 400              # meters without a position: treated as a break, not a straight road
STEP = 9               # meters between the places a ride is compared with the road network, about half the 18 it takes to be the same road
ID = r"[a-z0-9\-]{1,40}-[\w\-]{12}"
lock = threading.RLock()
filming = threading.Lock()
jobs = {}              # country -> {"done", "total", "error"}


class ShareError(Exception):
    """A problem worth telling the person about."""


# ---------- your Strava download ----------
def read_fit(data):
    """Positions from a FIT file: [(lat, lon, altitude, time, temperature, heart rate, cadence, power)], with None for what's missing"""
    out, start = [], 0
    while start + 12 <= len(data) and data[start + 8:start + 12] == b".FIT":
        i = start + data[start]
        end = min(len(data), i + struct.unpack_from("<I", data, start + 4)[0])
        kinds = {}
        while i < end:
            head = data[i]
            i += 1
            if head & 0x80:
                local = head >> 5 & 3
            elif head & 0x40:
                big = ">" if data[i + 1] else "<"
                number, fields = struct.unpack_from(big + "HB", data, i + 2)
                i += 5
                at, find = 0, {}
                for _ in range(fields):
                    field, size, _base = data[i:i + 3]
                    find[field] = (at, size)
                    at += size
                    i += 3
                if head & 0x20:
                    extra = data[i]
                    at += sum(data[i + 2 + 3 * k] for k in range(extra))
                    i += 1 + 3 * extra
                kinds[head & 15] = (number, at, big, find)
                continue
            else:
                local = head & 15
            if local not in kinds:
                break
            number, size, big, find = kinds[local]
            if number == 20 and find.get(0, (0, 0))[1] == 4 and find.get(1, (0, 0))[1] == 4 and i + size <= len(data):
                lat, lon = struct.unpack_from(big + "i", data, i + find[0][0])[0], struct.unpack_from(big + "i", data, i + find[1][0])[0]
                if lat != 0x7FFFFFFF and lon != 0x7FFFFFFF:
                    alt = None
                    for field, code, none in ((78, "I", 0xFFFFFFFF), (2, "H", 0xFFFF)):
                        if alt is None and find.get(field, (0, 0))[1] == struct.calcsize(code):
                            v = struct.unpack_from(big + code, data, i + find[field][0])[0]
                            alt = None if v == none else v / 5 - 500
                    when = None
                    if find.get(253, (0, 0))[1] == 4:
                        v = struct.unpack_from(big + "I", data, i + find[253][0])[0]
                        when = None if v == 0xFFFFFFFF else v + 631065600      # FIT counts from the end of 1989
                    warm = None
                    if find.get(13, (0, 0))[1] == 1:
                        v = struct.unpack_from("b", data, i + find[13][0])[0]
                        warm = None if v == 0x7F else v
                    body = []
                    for field, code, none in ((3, "B", 0xFF), (4, "B", 0xFF), (7, "H", 0xFFFF)):
                        v = struct.unpack_from(big + code, data, i + find[field][0])[0] if find.get(field, (0, 0))[1] == struct.calcsize(code) else none
                        body.append(None if v == none else v)
                    out.append((lat * 180 / 2 ** 31, lon * 180 / 2 ** 31, alt, when, warm, *body))
            i += size
        start = end + 2
    return out


EFFORT = {"hr": "h", "cad": "c", "Cadence": "c", "power": "w", "PowerInWatts": "w", "Watts": "w"}


def read_xml(data):
    """Positions from a GPX or TCX file."""
    out = []
    for p in ET.fromstring(data.strip()).iter():
        tag = p.tag.rsplit("}", 1)[-1]
        if tag not in ("trkpt", "Trackpoint"):
            continue
        lat, lon, alt, when = p.get("lat"), p.get("lon"), None, None
        warm, body, within = None, {}, ""
        for c in p.iter():
            name = c.tag.rsplit("}", 1)[-1]
            if name in ("ele", "AltitudeMeters"):
                alt = c.text
            elif name in ("time", "Time"):
                try:
                    t = datetime.fromisoformat((c.text or "").strip().replace("Z", "+00:00"))
                    when = (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp()
                except ValueError:
                    pass
            elif name == "atemp":
                warm = c.text
            elif name == "HeartRateBpm":                                       # TCX keeps the number in a Value inside
                within = "h"
            elif name in EFFORT or name == "Value" and within:
                body.setdefault(EFFORT.get(name, within), c.text)
                within = ""
            elif name == "LatitudeDegrees":
                lat = c.text
            elif name == "LongitudeDegrees":
                lon = c.text
        if lat and lon:
            out.append((float(lat), float(lon), float(alt) if alt else None, when, float(warm) if warm else None, *(float(body[k]) if body.get(k) else None for k in "hcw")))
    return out


def positions(data):
    return read_fit(data) if data[8:12] == b".FIT" else read_xml(data)


def grid(points):
    nan = np.nan
    p = np.array([[q[0], q[1], nan if q[2] is None else q[2], q[3] or nan] + [nan if len(q) <= k or q[k] is None else q[k] for k in range(4, 8)] for q in points], float).reshape(-1, 8)
    for c, most in ((5, 240), (6, 220), (7, 2500)):                            # a sensor's nonsense
        p[(p[:, c] < 0) | (p[:, c] > most), c] = nan
    return p[(np.abs(p[:, 0]) <= 90) & (np.abs(p[:, 1]) <= 180) & ((p[:, 0] != 0) | (p[:, 1] != 0))]


def read_file(name):
    """A ride from your download: array of (lat, lon, altitude, time, temperature, heart rate, cadence, power). Rides added one at a time are in own/."""
    root = os.path.realpath(OWN if name.startswith("own/") else EXPORT)
    full = os.path.realpath(os.path.join(root, name.removeprefix("own/")))
    if not full.startswith(root + os.sep):
        return np.zeros((0, 8))
    with open(full, "rb") as f:
        data = f.read()
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    return grid(positions(data))


def owned():
    """Rides added one at a time: {Strava id: (name, file)}"""
    try:
        with open(os.path.join(OWN, "names.json")) as f:
            return {int(i): (n, f"own/{i}.gz") for i, n in json.load(f).items()}
    except (OSError, ValueError):
        return {}


def add_file(data, filename, rides):
    """Keeps a ride downloaded from Strava by itself. rides: [(id, start, end, (lat, lon))], to tell which one it is."""
    if data[:2] == b"\x1f\x8b":
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as f:
            data = f.read(MOST + 1)
    if data[:4] == b"PK\x03\x04":
        raise ShareError("That's a ZIP. Add the ride files themselves, or use the setup script for a whole archive.")
    try:
        if len(data) > MOST:
            raise ValueError
        points = positions(data)
    except (ValueError, ET.ParseError, struct.error, IndexError):
        raise ShareError("That isn't a ride file. It should be a GPX, FIT or TCX file.")
    times, p = [q[3] for q in points if q[3]], grid(points)
    if len(p) < 20 or not times:
        raise ShareError("That file has no times in it, so it can't be matched to a ride. Use Export GPX on the ride's own Strava page.")
    first, last, best = min(times), max(times), None
    for id, start, end, at in rides:
        shared = min(last, end) - max(first, start)
        whole = shared > .8 * (end - start) and last - first < 2 * (end - start) + 600      # not a video clip or a few minutes of it
        if whole and away(p, at).min() < 2000 and (best is None or shared > best[0]):
            best = shared, id
    if not best:
        raise ShareError("That file doesn't match a whole ride of yours.")
    title = re.search(r"<trk>\s*<name>(.*?)</name>", data[:20000].decode("utf8", "ignore"), re.S) if data[8:12] != b".FIT" else None
    title = html.unescape(re.sub(r"^\s*<!\[CDATA\[(.*)\]\]>\s*$", r"\1", title[1], flags=re.S)) if title else re.sub(r"(\s*\(\d+\))?(\.(gpx|fit|tcx|gz))+$", "", filename, flags=re.I).replace("_", " ")
    with lock:
        os.makedirs(OWN, exist_ok=True)
        with open(os.path.join(OWN, f"{best[1]}.gz"), "wb") as f:
            f.write(gzip.compress(data, 6))
        names = {str(i): n for i, (n, _) in owned().items()}
        names[str(best[1])] = " ".join(title.split())[:120]
        with open(os.path.join(OWN, "names.json.new"), "w") as f:
            json.dump(names, f)
        os.replace(os.path.join(OWN, "names.json.new"), os.path.join(OWN, "names.json"))
    return best[1]


def empty_inbox(rides):
    """Adds ride files left in shares/inbox. Files that aren't one of your rides are set aside, not deleted."""
    top, aside, added = os.path.join(HOME, "inbox"), os.path.join(HOME, "inbox", "not matched"), 0
    for folder, inner, names in os.walk(top):
        inner[:] = [d for d in inner if d[0] != "." and os.path.join(folder, d) != aside]
        for name in names:
            if not re.search(r"\.(gpx|fit|tcx)(\.gz)?$", name, re.I) or name[0] == ".":
                continue
            path = os.path.join(folder, name)
            try:
                with open(path, "rb") as f:
                    add_file(f.read(MOST + 1), name, rides)
                added += 1
                os.remove(path)
            except (ShareError, OSError, EOFError, ValueError):
                os.makedirs(aside, exist_ok=True)
                os.replace(path, os.path.join(aside, name))
        if folder != top and not os.listdir(folder):
            os.rmdir(folder)
    return added


listing = {"key": None, "rides": {}}


def exported():
    """Rides you've downloaded: {Strava id: (name, file)}. Columns are found by place, since their names follow the account's language."""
    path = os.path.join(EXPORT, "activities.csv")
    try:
        key = os.stat(path).st_mtime_ns
    except OSError:
        return owned()
    with lock:
        if listing["key"] != key:
            found = {}
            with open(path, newline="", encoding="utf-8-sig") as f:
                for row in csv.reader(f):
                    file = next((c for c in row if re.fullmatch(r"activities/[\w.\-]+\.(fit|gpx|tcx)(\.gz)?", c, re.I)), None)
                    if file and row[0].isdigit():
                        found[int(row[0])] = (row[2], file)
            listing.update(key=key, rides=found)
        return {**owned(), **listing["rides"]}


def export_day():
    try:
        return datetime.fromtimestamp(os.stat(os.path.join(EXPORT, "activities.csv")).st_mtime).strftime("%Y-%m-%d")
    except OSError:
        return None


# ---------- geometry ----------
def flat(p, lat):
    """Degrees to meters, near a latitude."""
    p = np.asarray(p, float)
    return np.stack([p[:, 1] * 111320 * math.cos(math.radians(lat)), p[:, 0] * 110574], 1)


def away(p, center):
    """Meters from each point to a place."""
    k = 111320 * math.cos(math.radians(center[0]))
    return np.hypot((p[:, 1] - center[1]) * k, (p[:, 0] - center[0]) * 110574)


def nudge(secret, what, center, most):
    """Moves a hidden circle off its middle, always the same way, so the circle doesn't point at the place it hides."""
    h = hmac.new(secret, what.encode(), hashlib.sha256).digest()
    turn, far = int.from_bytes(h[:4], "big") / 2 ** 32 * 2 * math.pi, math.sqrt(int.from_bytes(h[4:8], "big") / 2 ** 32) * most
    return center[0] + far * math.sin(turn) / 110574, center[1] + far * math.cos(turn) / (111320 * math.cos(math.radians(center[0])))


def often(ends):
    """Places where many rides start or finish."""
    if len(ends) < OFTEN:
        return []
    left, out = np.asarray(ends, float), []
    while len(left) >= OFTEN:
        cells = np.round(left / (.003, .003)).astype(int)
        _, which, n = np.unique(cells, axis=0, return_inverse=True, return_counts=True)
        best = None
        for k in np.argsort(-n)[:40]:
            middle = left[which.ravel() == k].mean(0)
            near = away(left, middle) < 400
            if best is None or near.sum() > best[0]:
                best = near.sum(), left[near].mean(0) if near.any() else middle
        if best[0] < OFTEN:
            break
        out.append(tuple(best[1]))
        left = left[away(left, best[1]) >= 500]
    return out


def cut(p, circles):
    """What's left of a ride outside the hidden circles: [array of (lat, lon, alt, time)]"""
    if len(p) < 2:
        return []
    gone = np.zeros(len(p), bool)
    for center, radius in circles:
        gone |= away(p, center) < radius
    xy = flat(p, p[0, 0])
    jump = np.r_[True, np.hypot(*np.diff(xy, axis=0).T) > GAP]
    out, begin = [], None
    for i in range(len(p) + 1):
        stop = i == len(p) or gone[i] or jump[i]
        if stop and begin is not None:
            piece = p[begin:i]
            if len(piece) > 1 and length(piece)[-1] >= 500:
                out.append(piece)
            begin = None
        if i < len(p) and not gone[i] and begin is None:
            begin = i
    return out


def length(p):
    return np.r_[0, np.cumsum(np.hypot(*np.diff(flat(p, p[0, 0]), axis=0).T))]


def thin(p, off):
    """Fewer points, never more than `off` meters from the original line."""
    xy, keep, todo = flat(p, p[0, 0]), np.zeros(len(p), bool), [(0, len(p) - 1)]
    keep[[0, -1]] = True
    while todo:
        a, b = todo.pop()
        if b - a < 2:
            continue
        way, q = xy[b] - xy[a], xy[a + 1:b] - xy[a]
        t = np.clip(q @ way / max(way @ way, 1e-9), 0, 1)
        d = np.hypot(*(q - t[:, None] * way).T)
        k = int(d.argmax())
        if d[k] > off:
            keep[a + 1 + k] = True
            todo += [(a, a + 1 + k), (a + 1 + k, b)]
    return p[keep]


def level(p):
    """Smooths altitude over the surrounding 60 meters or so."""
    if np.isnan(p[:, 2]).all():
        return p
    d, a = length(p), p[:, 2]
    a = np.interp(d, d[~np.isnan(a)], a[~np.isnan(a)])
    total = np.r_[0, np.cumsum(a)]
    lo, hi = np.searchsorted(d, d - 30), np.searchsorted(d, d + 30, "right")
    p = p.copy()
    p[:, 2] = (total[hi] - total[lo]) / (hi - lo)
    return p


def climbed(p):
    """Meters climbed, ignoring wiggles under 3 meters."""
    if np.isnan(p[:, 2]).any():
        return 0
    up, low, high = 0.0, p[0, 2], p[0, 2]
    for a in p[:, 2]:
        if a > high:
            high = a
        elif a < high - 3:
            up += high - low
            low = high = a
        if a < low:
            low = high = a
    return up + high - low


KINDS = {"speed": None, "power": 7, "heart": 5, "cadence": 6}


def effort(pieces, want):
    """Speed, power, heart rate and cadence on the shared part of a ride, from its own file: ({kind: averages}, {kind: values at even steps along it}).
    No dates or times come out of this. Only the kinds in want are worked out."""
    dist, took, at, before, n = [], [], [], 0.0, 0
    speed, got = [], {k: [] for k in KINDS if k != "speed"}
    for p in pieces:
        d, t = length(p), p[:, 3]
        ok = np.nonzero(~np.isnan(t))[0]
        ok = ok[np.r_[True, np.diff(np.maximum.accumulate(t[ok])) > 0]] if len(ok) else ok
        if len(ok) > 2:
            T, D = t[ok], d[ok]
            step, gone = np.diff(T), np.diff(D)
            moving = (gone / step > .7) & (gone / step < 35)
            lo, hi = np.maximum(T[:-1] - 4, T[0]), np.minimum(T[1:] + 4, T[-1])      # over about ten seconds, so GPS jitter isn't a sprint
            v = (np.interp(hi, T, D) - np.interp(lo, T, D)) / (hi - lo)
            raw = gone / step
            leap = np.r_[False, np.abs(np.diff(raw)) > 6] | (raw > 30)         # a position that jumps, as after a tunnel, says nothing about speed
            when = (T[:-1] + T[1:]) / 2
            bad = np.sort(when[leap])
            if len(bad):
                k = np.clip(np.searchsorted(bad, when), 1, len(bad) - 1) if len(bad) > 1 else np.zeros(len(when), int)
                v = np.where(np.minimum(np.abs(when - bad[k]), np.abs(when - bad[np.maximum(k - 1, 0)])) < 8, np.nan, v)
            v = np.where(moving & (v < 30), v, np.nan)
            dist.append(np.where(moving, gone, 0)); took.append(np.where(moving, step, 0)); at.append(before + D[:-1] + gone / 2); speed.append(v)
            for k, c in KINDS.items():
                if c:
                    got[k].append(np.where(step <= 30, p[ok[1:], c], np.nan))
        before += d[-1]
    if not took or sum(x.sum() for x in took) < 60:
        return {}, {}
    dist, took, at, v = (np.concatenate(x) for x in (dist, took, at, speed))
    time_, sums, lines = took.sum(), {}, {}
    n = int(min(900, max(40, before // 60)))                                   # steps along the ride
    bins = np.minimum(n - 1, (at / before * n).astype(int))

    def line(x, digits):
        fine = ~np.isnan(x) & (took > 0)
        total, weight = np.bincount(bins[fine], x[fine] * took[fine], n), np.bincount(bins[fine], took[fine], n)
        some = np.nonzero(weight)[0]
        return np.round(np.interp(np.arange(n), some, total[some] / weight[some]), digits).tolist() if len(some) > 1 else None
    if "speed" in want and not np.isnan(v).all():
        sums["speed"] = {"avg": round(float(dist.sum() / time_), 2), "max": round(float(np.nanmax(v)), 2), "time": round(float(time_) / 60) * 60}
        lines["speed"] = line(v, 1)
    for k, c in KINDS.items():
        if not c or k not in want:
            continue
        x = np.concatenate(got[k])
        fine = ~np.isnan(x) & (took > 0)
        if took[fine].sum() < .5 * time_:                                      # a sensor that was off for most of it says little
            continue
        if k == "cadence":
            fine &= x > 0
        if not fine.any() or x[fine].max() <= 0:
            continue
        sums[k] = {"avg": round(float(np.average(x[fine], weights=took[fine]))), "max": round(float(x[fine].max()))}
        if k == "power":
            each = np.repeat(x[fine], np.clip(took[fine], 1, 30).astype(int))
            if len(each) > 1200:
                soft = np.convolve(each, np.ones(30) / 30, "valid")
                sums[k]["np"] = round(float((soft ** 4).mean() ** .25))
            sums[k]["kj"] = round(float((x[fine] * took[fine]).sum() / 1000))
        lines[k] = line(x, 0)
    return sums, {k: x for k, x in lines.items() if x}


def encode(p):
    """Google's encoded polyline format, five decimals (about a meter)."""
    out, was = [], (0, 0)
    for q in np.round(np.asarray(p)[:, :2] * 1e5).astype(int).tolist():
        for v in (q[0] - was[0], q[1] - was[1]):
            v = ~(v << 1) if v < 0 else v << 1
            while v >= 32:
                out.append(chr((32 | v & 31) + 63))
                v >>= 5
            out.append(chr(v + 63))
        was = q
    return "".join(out)


def alts(p):
    return None if np.isnan(p[:, 2]).any() else np.round(p[:, 2]).astype(int).tolist()


# ---------- road network: every road ridden, joined where rides cross ----------
def roads(pieces):
    if not pieces:
        return {"nodes": 0, "edges": []}
    lat0 = float(np.mean([p[0, 0] for p in pieces]))
    where, cells, links = [], {}, {}                                           # where: [x, y, alt, times seen]
    for p in pieces:
        xy, d = flat(p, lat0), length(p)
        at = np.arange(0, d[-1], STEP)
        xs, ys = np.interp(at, d, xy[:, 0]), np.interp(at, d, xy[:, 1])
        zs = np.interp(at, d, p[:, 2]) if not np.isnan(p[:, 2]).any() else np.zeros(len(at))
        was = None
        for x, y, z in zip(xs.tolist(), ys.tolist(), zs.tolist()):
            cx, cy, near, best = int(x // 20), int(y // 20), None, 18.0 ** 2
            for ix in (cx, cx - 1, cx + 1):
                for iy in (cy, cy - 1, cy + 1):
                    for n in cells.get((ix, iy), ()):
                        q = where[n]
                        e = (q[4] - x) ** 2 + (q[5] - y) ** 2
                        if e < best:
                            near, best = n, e
            if near is None:
                near = len(where)
                where.append([x, y, z, 1, x, y])
                cells.setdefault((cx, cy), []).append(near)
            else:
                q = where[near]
                if q[3] < 12:                                                  # settle on the middle of the road
                    k = q[3]
                    q[0], q[1], q[2], q[3] = (q[0] * k + x) / (k + 1), (q[1] * k + y) / (k + 1), (q[2] * k + z) / (k + 1), k + 1
            if was is not None and was != near:
                pair = (was, near) if was < near else (near, was)
                links.setdefault(pair, [0, 0])[0 if was < near else 1] += 1
            was = near
    next_to = {}
    for a, b in links:
        next_to.setdefault(a, set()).add(b)
        next_to.setdefault(b, set()).add(a)
    far = lambda a, b: math.hypot(where[a][0] - where[b][0], where[a][1] - where[b][1])
    for a, b in list(links):                                                   # GPS wobble makes shortcuts that skip a point: fold them into the road
        for m in next_to[a] & next_to[b]:
            if far(a, m) + far(m, b) < 1.25 * far(a, b):
                n = links.pop((a, b))
                for p, q in ((a, m), (m, b)):
                    k = links[(min(p, q), max(p, q))]
                    k[0 if p < q else 1] += n[0]; k[1 if p < q else 0] += n[1]
                next_to[a].discard(b); next_to[b].discard(a)
                break
    spur = [n for n, o in next_to.items() if len(o) == 1]                      # and stubs of a few meters beside a junction
    for n in spur:
        o = next(iter(next_to[n]), None)
        if o is not None and len(next_to[o]) > 2 and far(n, o) < 30:
            links.pop((min(n, o), max(n, o)), None)
            next_to[o].discard(n); del next_to[n]
    next_to = {n: sorted(o) for n, o in next_to.items() if o}
    ends = {n for n, o in next_to.items() if len(o) != 2}
    used, chains = set(), []
    def follow(a, b):
        chain = [a, b]
        used.add((min(a, b), max(a, b)))
        while chain[-1] not in ends and chain[-1] != a:
            o = next_to[chain[-1]]
            n = o[0] if o[0] != chain[-2] else o[1]
            used.add((min(chain[-1], n), max(chain[-1], n)))
            chain.append(n)
        chains.append(chain)
    for start in (sorted(ends), sorted(next_to)):                              # then rings with no junction on them
        for a in start:
            for b in next_to[a]:
                if (min(a, b), max(a, b)) not in used:
                    if a not in ends:
                        ends.add(a)
                    follow(a, b)
    number, edges, k = {}, [], 111320 * math.cos(math.radians(lat0))
    for c in chains:
        one = sum(1 for a, b in zip(c, c[1:]) if links[(min(a, b), max(a, b))][0 if a < b else 1])
        two = sum(1 for a, b in zip(c, c[1:]) if links[(min(a, b), max(a, b))][1 if a < b else 0])
        q = np.array([(where[n][1] / 110574, where[n][0] / k, where[n][2]) for n in c])
        q = thin(q, 3)
        edges.append([number.setdefault(c[0], len(number)), number.setdefault(c[-1], len(number)), encode(q), alts(q), int(one >= .6 * (len(c) - 1)), int(two >= .6 * (len(c) - 1))])
    return {"nodes": len(number), "edges": edges}


# ---------- making and publishing ----------
def index():
    try:
        with open(os.path.join(HOME, "shares.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def keep(all_):
    os.makedirs(HOME, exist_ok=True)
    tmp = os.path.join(HOME, "shares.json.new")
    with open(tmp, "w") as f:
        json.dump(all_, f)
    os.replace(tmp, os.path.join(HOME, "shares.json"))


def secret():
    path = os.path.join(HOME, "secret")
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        os.makedirs(HOME, exist_ok=True)
        s = secrets.token_bytes(32)
        with open(path, "wb") as f:
            f.write(s)
        os.chmod(path, 0o600)
        return s


def write(folder, name, data):
    with open(os.path.join(folder, name + ".gz"), "wb") as f:
        f.write(gzip.compress(json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode(), 6))


def placed(photos, pieces, circles):
    """Where on a shared ride each photo was taken: [(photo, lat, lon, meters along, altitude, temperature)]. Photos from the hidden parts are left out."""
    out, before = [], 0.0
    for p in pieces:
        d, t = length(p), p[:, 3]
        known = ~np.isnan(t)
        if known.sum() > 1:
            for photo in photos:
                if not t[known][0] <= photo["when"] <= t[known][-1]:
                    continue
                at = np.interp(photo["when"], t[known], np.nonzero(known)[0])
                lat, lon, along = (float(np.interp(at, np.arange(len(p)), v)) for v in (p[:, 0], p[:, 1], d))
                spots = np.array([(lat, lon)] + ([(photo["lat"], photo["lon"])] if photo.get("lat") is not None and photo.get("lon") is not None else []))
                if not any((away(spots, c) < r).any() for c, r in circles):
                    def here(c):
                        ok = np.nonzero(~np.isnan(p[:, c]))[0]
                        return float(np.interp(at, ok, p[ok, c])) if len(ok) > len(p) / 2 else None
                    out.append((photo, lat, lon, before + along, here(2), here(4)))
        before += d[-1]
    return out


def picture(data, folder, name):
    """Saves a photo in two sizes with nothing in the file but the picture. Returns (width, height)."""
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
    colors = im.info.get("icc_profile")
    clean = Image.new("RGB", im.size, "white")
    clean.paste(im.convert("RGB"))
    for end, most, quality in (("", 1600, 80), ("s", 360, 75)):
        clean.thumbnail((most, most), Image.LANCZOS)
        clean.save(os.path.join(folder, "p", f"{name}{end}.jpg"), "JPEG", quality=quality, optimize=True, progressive=True, **({"icc_profile": colors} if colors else {}))
        size = size if end else clean.size
    return size


def clip(source, folder, name, sound):
    """Saves a video as a short, small clip with nothing in the file but picture and sound. Returns its length in seconds."""
    import imageio_ffmpeg
    out = os.path.join(folder, "p", name + ".mp4")
    size = "scale='if(gt(iw,ih),min(1280,iw),-2)':'if(gt(iw,ih),-2,min(1280,ih))',scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p"
    done = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", source, "-t", str(CLIP), "-map", "0:v:0", *(["-map", "0:a:0?"] if sound else []),
                           "-vf", size, "-r", "30", "-c:v", "libx264", "-preset", "veryfast", "-crf", "25", "-maxrate", "4M", "-bufsize", "8M", "-c:a", "aac", "-b:a", "96k", "-ac", "2",
                           "-map_metadata", "-1", "-map_chapters", "-1", "-dn", "-sn", "-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact", "-movflags", "+faststart", out], capture_output=True, timeout=900)
    if done.returncode or not os.path.getsize(out):
        raise ValueError(done.stderr.decode("utf8", "ignore")[-200:])
    _, seconds = imageio_ffmpeg.count_frames_and_secs(out)
    return round(max(1.0, seconds), 1)


def again(folder, draft, name, video=False):
    """Uses a finished picture or clip from the page as it was. True if it's still there."""
    for page_ in ("draft", "live"):
        try:
            for end in ("", "s", ".mp4") if video else ("", "s"):
                old, new = (os.path.join(d, "p", f"{name}{end}" + ("" if end == ".mp4" else ".jpg")) for d in (os.path.join(folder, page_), draft))
                try:
                    os.link(old, new)                                          # the same file in both places, so it takes no extra room
                except FileNotFoundError:
                    raise
                except OSError:
                    shutil.copyfile(old, new)
            return True
        except OSError:
            continue
    return False


def find(country):
    return next(((i, s) for i, s in index().items() if s["country"] == country), (None, None))


def build(country, ids, title, names, trim, ends, photos, fetch, prints, extra, job):
    """Writes a draft. photos: {ride: the photos you chose}. fetch: gets a photo from Immich. prints: whether visitors can make 3D prints.
    extra: {"about", "rides", "photos": your words, "sound": whether clips keep theirs, "video": gets a clip from Immich, "stats": which of KINDS to show, "comments": whether visitors can write}. ends: {ride: its start and finish} for all your rides, for finding the places to hide."""
    files, key = exported(), secret()
    rides, loaded = [], []
    for id in ids:
        job["done"] += 1
        if id not in files:
            continue
        try:
            points = read_file(files[id][1])
        except (OSError, ValueError, ET.ParseError, struct.error, IndexError, EOFError):
            continue
        if len(points) > 20:
            loaded.append((id, points))
            ends[id] = [tuple(points[0, :2]), tuple(points[-1, :2])]
    if not loaded:
        raise ShareError("None of those rides have a file from Strava yet. Add their files first.")
    hidden = [(nudge(key, f"{round(c[0], 2)} {round(c[1], 2)}", c, WIDE * .4), WIDE * 1.4) for c in often([e for pair in ends.values() for e in pair])]
    everything, total, up = [], 0, 0
    with lock:
        id_, share = find(country)
        if not id_:
            slug = re.sub(r"[^a-z0-9]+", "-", country.lower()).strip("-")[:40] or "rides"
            id_, share = f"{slug}-{secrets.token_urlsafe(9)}", {"country": country, "public": False}
    folder = os.path.join(HOME, id_)
    draft = os.path.join(folder, "draft.new")
    shutil.rmtree(draft, ignore_errors=True)
    os.makedirs(os.path.join(draft, "r"))
    os.makedirs(os.path.join(draft, "p"))
    touched, shots, order = 0, [], []
    for id, points in loaded:
        own = [(nudge(key, f"{id} {e}", points[e][:2], trim * .4), trim * 1.4) for e in (0, -1)] if trim else []
        whole = length(points)[-1]
        pieces = [level(p) for p in cut(points, own + hidden)]
        dist = sum(length(p)[-1] for p in pieces)
        touched += dist < whole - 100
        if dist < 1000:
            continue
        climb = sum(climbed(p) for p in pieces)
        n = len(rides)
        name = files[id][0].strip()[:120] if names else ""
        fine = [thin(p, 4) for p in pieces]
        sums, lines = effort(pieces, extra.get("stats") or ())
        write(draft, f"r/{n}.json", {"pieces": [{"line": encode(p), "alt": alts(p)} for p in fine], "stats": lines, "places": landmarks.along(fine) if extra.get("places", True) else []})
        order.append(id)
        rides.append({"stats": sums, "name": name or f"Ride {n + 1}", "dist": round(dist), "climb": round(climb), "lines": [encode(thin(p, 20)) for p in pieces], "photos": [], "story": extra["rides"].get(str(id), "")})
        shots += [(rides[-1], *x) for x in placed(photos.get(id, []), pieces, own + hidden)]
        everything += pieces
        total += dist; up += climb
    if not rides:
        raise ShareError("Nothing is left of those rides after hiding their starts and finishes. Hide a smaller distance or pick longer rides.")
    made = os.path.join(folder, "photos.json")                                 # which finished picture is which photo, so an update doesn't make them all again
    try:
        with open(made) as f:
            known = json.load(f)
    except (OSError, ValueError):
        known = {}
    if shots:
        job.update(done=0, total=len(shots), photos=True)

        def one(shot):
            ride, photo, lat, lon, along, high, warm = shot
            more = {k: v for k, v in (("c", extra["photos"].get(photo["id"])), ("h", high is not None and round(high)), ("t", warm is not None and round(warm))) if v or v == 0 and v is not False}
            entry = lambda name, size: (ride, [name, round(lat, 5), round(lon, 5), round(along), *size, more])
            film, old = bool(photo.get("video")), known.get(photo["id"])
            stamp = f"{photo.get('edited')} {bool(extra['sound'])}" if film and photo.get("edited") else photo.get("edited")
            if old and old[0] and old[0] == stamp and again(folder, draft, old[1], film):
                if film:
                    more["v"] = old[4]
                job["done"] += 1
                return entry(old[1], old[2:4])
            name, size, temp = secrets.token_hex(6), None, None
            try:
                size = picture(fetch(photo["id"]), draft, name)
                if film:
                    temp = os.path.join(draft, name + ".in")
                    extra["video"](photo["id"], temp)
                    with filming:                                              # one at a time: each uses the whole processor
                        more["v"] = clip(temp, draft, name, extra["sound"])
                known[photo["id"]] = [stamp, name, *size] + ([more["v"]] if film else [])
            except (OSError, ValueError, Image.DecompressionBombError, subprocess.SubprocessError) as e:
                print("share: a photo or clip didn't load:", type(e).__name__, flush=True)
                size = None
                for end in (".jpg", "s.jpg", ".mp4"):
                    if os.path.exists(os.path.join(draft, "p", name + end)):
                        os.remove(os.path.join(draft, "p", name + end))
            if temp and os.path.exists(temp):
                os.remove(temp)
            job["done"] += 1
            return size and entry(name, size)
        with ThreadPoolExecutor(4) as pool:
            for got in pool.map(one, shots):
                if got:
                    got[0]["photos"].append(got[1])
        if not any(r["photos"] for r in rides):
            raise ShareError("None of the photos could be fetched from Immich. Check that it's running, then try again.")
        for r in rides:
            r["photos"].sort(key=lambda p: p[3])
        with open(made, "w") as f:
            json.dump(known, f)
    shown, asked = sum(len(r["photos"]) for r in rides), sum(len(v) for v in photos.values())
    same = {}
    for r in reversed(rides):                                                  # oldest first: Morning Ride 1, 2, 3
        same.setdefault(r["name"], []).append(r)
    for group in same.values():
        for k, r in enumerate(group if len(group) > 1 else []):
            r["name"] = f"{r['name']} {k + 1}"
    job["roads"] = True
    write(draft, "roads.json", roads([p[:, :3] for p in everything]))
    write(draft, "index.json", {"title": title, "country": country, "rides": rides, "dist": round(total), "climb": round(up), "gaps": bool(touched), "prints": prints, "about": extra["about"], "comments": bool(extra.get("comments"))})
    with lock:
        all_ = index()
        share = all_.get(id_, share)
        share.update(draft={"title": title, "names": names, "trim": trim, "prints": prints, "ids": ids, "order": order, "stats": list(extra.get("stats") or ()), "comments": bool(extra.get("comments")), "rides": len(rides), "hidden": len(hidden), "photos": [p["id"] for v in photos.values() for p in v], "shown": shown, "clips": sum("v" in p[6] for r in rides for p in r["photos"]), "about": extra["about"], "sound": extra["sound"], "words": extra["words"], "left": asked - len(shots), "failed": len(shots) - shown, "at": time.time()})
        shutil.rmtree(os.path.join(folder, "draft"), ignore_errors=True)
        os.replace(draft, os.path.join(folder, "draft"))
        all_[id_] = share
        keep(all_)


def start(country, *what):
    with lock:
        if any(not j.get("over") for j in jobs.values()):
            raise ShareError("Another page is being made. Try again when it's done.")
        job = jobs[country] = {"done": 0, "total": len(what[0])}

    def work():
        try:
            build(country, *what, job)
        except ShareError as e:
            job["error"] = str(e)
        except Exception as e:
            print("share:", type(e).__name__, e, flush=True)
            job["error"] = "Making the page didn't work. Ask Claude to check the dashboard's log."
        job["over"] = True
    threading.Thread(target=work, daemon=True).start()


def publish(country):
    with lock:
        id, share = find(country)
        folder = os.path.join(HOME, id or "none")
        if not id or not os.path.isdir(os.path.join(folder, "draft")):
            raise ShareError("Make a preview first.")
        shutil.rmtree(os.path.join(folder, "live"), ignore_errors=True)
        os.replace(os.path.join(folder, "draft"), os.path.join(folder, "live"))
        all_ = index()
        all_[id].update(public=True, live=all_[id].pop("draft"))
        keep(all_)


def stop(country):
    """Takes the page down for good. Sharing again makes a new address."""
    with lock:
        id, _ = find(country)
        if id:
            all_ = index()
            del all_[id]
            keep(all_)
            shutil.rmtree(os.path.join(HOME, id), ignore_errors=True)


def page(id, name, draft, where=False):
    """A finished file of a page, or None. Everything but photos and clips is compressed. where: its path instead."""
    photo = re.fullmatch(r"p/[0-9a-f]{12}(s?\.jpg|\.mp4)", name)
    if not re.fullmatch(ID, id) or not (photo or re.fullmatch(r"(index|roads|r/\d{1,5})\.json", name)):
        return None
    share = index().get(id)
    if not share or not (draft or share.get("public")):
        return None
    full = os.path.join(HOME, id, "draft" if draft else "live", name + ("" if photo else ".gz"))
    if where:
        return full if os.path.isfile(full) else None
    try:
        with open(full, "rb") as f:
            return f.read()
    except OSError:
        return None
