"""3D prints of rides: a relief map with the route raised on it, or the stage profile as a standing plaque.

Every part is a separate closed solid with its own filament number, so a multi-color printer
can print it as is. Terrain heights come from the Terrain Tiles open data set on AWS.
"""
import io, json, math, os, re, struct, unicodedata, zipfile
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import requests
from PIL import Image, ImageDraw, ImageFont

TILES = os.environ.get("TERRAIN_URL", "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png")
CACHE = os.environ.get("CACHE_DIR", "/cache")
FONT = os.environ.get("FONT", "/web/overpass.woff2")
FONT_CJK = os.environ.get("FONT_CJK", "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf")
BASE = 2.4            # mm: the plate under everything
FLOOR = 1.4           # mm: the lowest land above the plate
RAISE = 1.0           # mm: how far routes and letters stand out
R = 6371008.8


class PrintError(Exception):
    """A problem worth telling the person about."""


# ---------- map projection: equal-area around the middle of the print, so shapes stay true ----------
class Projection:
    def __init__(self, lat, lon):
        self.lat, self.lon = math.radians(lat), math.radians(lon)

    def to_xy(self, lat, lon):
        lat, lon = np.radians(lat), np.radians(lon) - self.lon
        k = np.sqrt(2 / np.maximum(1e-9, 1 + math.sin(self.lat) * np.sin(lat) + math.cos(self.lat) * np.cos(lat) * np.cos(lon)))
        return (R * k * np.cos(lat) * np.sin(lon),
                R * k * (math.cos(self.lat) * np.sin(lat) - math.sin(self.lat) * np.cos(lat) * np.cos(lon)))

    def to_latlon(self, x, y):
        rho = np.maximum(np.hypot(x, y), 1e-9)
        c = 2 * np.arcsin(np.minimum(1, rho / (2 * R)))
        lat = np.arcsin(np.clip(np.cos(c) * math.sin(self.lat) + y * np.sin(c) * math.cos(self.lat) / rho, -1, 1))
        lon = self.lon + np.arctan2(x * np.sin(c), rho * math.cos(self.lat) * np.cos(c) - y * math.sin(self.lat) * np.sin(c))
        return np.degrees(lat), (np.degrees(lon) + 180) % 360 - 180


# ---------- terrain ----------
def tile(z, x, y):
    name = os.path.join(CACHE, f"{z}-{x}-{y}.png")
    try:
        with open(name, "rb") as f:
            data = f.read()
    except OSError:
        r = requests.get(TILES.format(z=z, x=x, y=y), timeout=30)
        if r.status_code in (403, 404):
            return np.zeros((256, 256), np.float32)
        r.raise_for_status()
        data = r.content
        os.makedirs(CACHE, exist_ok=True)
        tmp = f"{name}.{os.getpid()}"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, name)
    a = np.asarray(Image.open(io.BytesIO(data)).convert("RGB"), np.float32)
    return a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768


def heights(lat, lon, spacing):
    """Meters above sea level at each point. spacing: distance between points on the ground, in meters."""
    mid = math.radians(float(np.clip(np.mean(lat), -80, 80)))
    z = int(np.clip(math.ceil(math.log2(156543 * math.cos(mid) / spacing)), 1, 14))
    lon = np.where(lon - np.median(lon) > 180, lon - 360, np.where(lon - np.median(lon) < -180, lon + 360, lon))
    s = np.sin(np.radians(np.clip(lat, -85, 85)))
    while True:
        n = 256 * 2 ** z
        px, py = (lon + 180) / 360 * n - .5, (.5 - np.log((1 + s) / (1 - s)) / (4 * math.pi)) * n - .5
        x0, x1, y0, y1 = int(np.floor(px.min() / 256)), int(np.floor((px.max() + 1) / 256)), int(np.floor(max(py.min(), 0) / 256)), int(np.floor((py.max() + 1) / 256))
        if (x1 - x0 + 1) * (y1 - y0 + 1) <= 64 or z == 1:
            break
        z -= 1
    side = 2 ** z
    jobs = [(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]
    mosaic = np.zeros(((y1 - y0 + 1) * 256, (x1 - x0 + 1) * 256), np.float32)
    try:
        with ThreadPoolExecutor(8) as pool:
            for (x, y), t in zip(jobs, pool.map(lambda j: tile(z, j[0] % side, min(max(j[1], 0), side - 1)), jobs)):
                mosaic[(y - y0) * 256:(y - y0 + 1) * 256, (x - x0) * 256:(x - x0 + 1) * 256] = t
    except requests.RequestException:
        raise PrintError("The terrain service isn't answering. Check your internet connection, then try again.")
    fx, fy = np.clip(px - x0 * 256, 0, mosaic.shape[1] - 1.001), np.clip(py - y0 * 256, 0, mosaic.shape[0] - 1.001)
    i, j = fx.astype(int), fy.astype(int)
    fx, fy = fx - i, fy - j
    return ((mosaic[j, i] * (1 - fx) + mosaic[j, i + 1] * fx) * (1 - fy) + (mosaic[j + 1, i] * (1 - fx) + mosaic[j + 1, i + 1] * fx) * fy).astype(np.float64)


def blur(a):
    p = np.pad(a, 1, mode="edge")
    a = (p[:-2] + 2 * p[1:-1] + p[2:]) / 4
    return (a[:, :-2] + 2 * a[:, 1:-1] + a[:, 2:]) / 4


# ---------- solids ----------
def untangle(mask):
    """Fills cells that touch only at a corner: a printable solid can't be joined by a single line."""
    m = mask.copy()
    while True:
        a, b, c, d = m[:-1, :-1], m[:-1, 1:], m[1:, :-1], m[1:, 1:]
        one, two = a & d & ~b & ~c, b & c & ~a & ~d
        if not one.any() and not two.any():
            return m
        m[:-1, 1:] |= one
        m[:-1, :-1] |= two


def solid(mask, low, high, cell, x0=0.0, y0=0.0):
    """A closed solid over the cells in mask (row 0 at the front), between two height maps given at the cell corners."""
    ny, nx = mask.shape
    low, high = (np.broadcast_to(np.asarray(a, float), (ny + 1, nx + 1)) for a in (low, high))
    used = np.zeros((ny + 1, nx + 1), bool)
    for s in (np.s_[:-1, :-1], np.s_[:-1, 1:], np.s_[1:, :-1], np.s_[1:, 1:]):
        used[s] |= mask
    count = int(used.sum())
    if not count:
        return None
    top = np.full(used.shape, -1, np.int64)
    top[used] = np.arange(count)
    j, i = np.nonzero(used)
    x, y = x0 + i * cell, y0 + j * cell
    v = np.concatenate([np.stack([x, y, high[used]], 1), np.stack([x, y, low[used]], 1)])
    a, b, c, d = top[:-1, :-1][mask], top[:-1, 1:][mask], top[1:, 1:][mask], top[1:, :-1][mask]
    f = [np.stack([a, b, c], 1), np.stack([a, c, d], 1), np.stack([a, c, b], 1) + count, np.stack([a, d, c], 1) + count]
    pad = np.pad(mask, 1)
    for gone, p, q in ((~pad[:-2, 1:-1], (0, 0), (0, 1)), (~pad[2:, 1:-1], (1, 1), (1, 0)), (~pad[1:-1, :-2], (1, 0), (0, 0)), (~pad[1:-1, 2:], (0, 1), (1, 1))):
        jj, ii = np.nonzero(mask & gone)
        p, q = top[jj + p[0], ii + p[1]], top[jj + q[0], ii + q[1]]
        f += [np.stack([p, p + count, q + count], 1), np.stack([p, q + count, q], 1)]
    return v, np.concatenate(f)


def plate(w, h, z0, z1, r=4.0, y0=0.0):
    """A flat plate with rounded corners."""
    pts = []
    for cx, cy, start in ((w - r, r, -90), (w - r, h - r, 0), (r, h - r, 90), (r, r, 180)):
        pts += [(cx + r * math.cos(math.radians(start + t)), y0 + cy + r * math.sin(math.radians(start + t))) for t in range(0, 91, 9)]
    n = len(pts)
    v = np.array([(x, y, z1) for x, y in pts] + [(x, y, z0) for x, y in pts])
    f = [(0, i, i + 1) for i in range(1, n - 1)] + [(n, n + i + 1, n + i) for i in range(1, n - 1)]
    for i in range(n):
        k = (i + 1) % n
        f += [(i, i + n, k + n), (i, k + n, k)]
    return v, np.array(f)


# ---------- drawing on the grid ----------
def draw_lines(shape, lines, width):
    """Marks the cells under each line. Lines are arrays of (column, row)."""
    im = Image.new("L", (shape[1], shape[0]))
    d = ImageDraw.Draw(im)
    w = max(2, round(width))
    for pts in lines:
        keep = [tuple(pts[0])]
        for p in pts[1:]:
            if abs(p[0] - keep[-1][0]) + abs(p[1] - keep[-1][1]) >= 1:
                keep.append(tuple(p))
        if len(keep) == 1:
            keep.append((keep[0][0] + 1, keep[0][1]))
        d.line(keep, fill=255, width=w, joint="curve")
        for x, y in (keep[0], keep[-1]):
            d.ellipse([x - w / 2, y - w / 2, x + w / 2 - 1, y + w / 2 - 1], fill=255)
    return np.asarray(im) > 0


def dots(shape, spots, radius, apart):
    """Round marks, skipping any that would crowd an earlier one."""
    m, kept = np.zeros(shape, bool), []
    for x, y in spots:
        if not (radius < x < shape[1] - radius and radius < y < shape[0] - radius) or any((x - a) ** 2 + (y - b) ** 2 < apart ** 2 for a, b in kept):
            continue
        kept.append((x, y))
        a, b, n = int(x), int(y), int(radius) + 2
        jj, ii = np.mgrid[max(0, b - n):min(shape[0], b + n + 1), max(0, a - n):min(shape[1], a + n + 1)]
        m[jj, ii] |= (ii + .5 - x) ** 2 + (jj + .5 - y) ** 2 <= radius ** 2
    return m


def fonts(px, weight):
    try:
        main = ImageFont.truetype(FONT, px)
        try:
            main.set_variation_by_axes([weight])
        except OSError:
            pass
    except OSError:
        main = ImageFont.load_default(px)
    try:
        return main, ImageFont.truetype(FONT_CJK, px)
    except OSError:
        return main, main


def clean(text, most):
    """Letters, digits and punctuation only: emoji have no printable shape."""
    text = "".join(c for c in str(text) if unicodedata.category(c)[0] in "LNPZ" or c in "+=<>|~^$°")
    return re.sub(r"\s+", lambda m: " " * min(3, len(m.group())), text).strip()[:most].strip()


def lettering(text, cap, most, cell, weight):
    """Text as a mask, row 0 at the bottom. cap: height of a capital in mm. most: widest allowed, in mm."""
    if not text:
        return None
    big = 4
    for _ in range(12):
        px = max(8, round(cap / .7 / cell * big))
        main, other = fonts(px, weight)
        latin = lambda c: ord(c) < 0x2000 or 0x2010 <= ord(c) <= 0x203a
        runs = [(m.group(), main) if latin(m.group()[0]) else (m.group(), other) for m in re.finditer(r"[\u0000-\u1fff\u2010-\u203a]+|[^\u0000-\u1fff\u2010-\u203a]+", text)]
        wide = sum(f.getlength(t) for t, f in runs)
        if wide <= most / cell * big:
            break
        cap *= max(.6, most / cell * big / wide * .99)
    im = Image.new("L", (int(wide) + 4 * big, int(px * 1.7)))
    d, x = ImageDraw.Draw(im), 2 * big
    for t, f in runs:
        d.text((x, px * 1.2), t, font=f, fill=255, anchor="ls")
        x += f.getlength(t)
    im = im.resize((im.width // big, im.height // big), Image.BOX)
    m = np.asarray(im)[::-1] > 110
    rows = np.nonzero(m.any(1))[0]
    return None if not len(rows) else (m, im.height - round(px * 1.2 / big), cap)


def caption(title, detail, width, y0, z, cell=.2, center=True):
    """Two lines of raised letters on a strip of the given width. Returns the solid."""
    grid = np.zeros((round(17 / cell), round(width / cell)), bool)
    largest = 3.4
    for text, cap, weight, line in ((title, 6.0, 800, 7.6), (detail, 3.4, 750, 2.4)):
        got = lettering(text, min(cap, largest if text is detail else cap), width - 10, cell, weight)
        if not got:
            continue
        m, foot, cap = got
        if text is title:
            largest = max(2.0, min(3.4, cap * .75))        # the second line never outgrows the first
        x, y = (grid.shape[1] - m.shape[1]) // 2 if center else round(5 / cell), round(line / cell) - foot
        a, b = max(0, y), min(grid.shape[0], y + m.shape[0])
        grid[a:b, max(0, x):max(0, x) + m.shape[1]] |= m[a - y:b - y, :grid.shape[1] - max(0, x)]
    return solid(untangle(grid), z, z + RAISE, cell, 0, y0) if grid.any() else None


# ---------- relief map ----------
def rasterize(polygons, proj, x0, y0, step, shape):
    """Cells inside the given country polygons ([rings of (lon, lat)])."""
    im = Image.new("1", (shape[1], shape[0]))
    d = ImageDraw.Draw(im)
    for rings in polygons:
        for k, ring in enumerate(rings):
            a = np.array(ring)
            x, y = proj.to_xy(a[:, 1], a[:, 0])
            d.polygon(list(zip(((x - x0) / step).tolist(), ((y - y0) / step).tolist())), fill=0 if k else 1)
    return np.asarray(im).astype(bool)


def main_land(polygons, tracks):
    """The part of a country worth printing: the land you rode on and what lies close to it, not far-off territories."""
    boxes = [(min(p[0] for p in r[0]), min(p[1] for p in r[0]), max(p[0] for p in r[0]), max(p[1] for p in r[0])) for r in polygons]
    area = [(b[2] - b[0]) * (b[3] - b[1]) for b in boxes]
    mids = [t[len(t) // 2] for t in tracks]
    chosen = {i for i, b in enumerate(boxes) if any(b[0] <= lon <= b[2] and b[1] <= lat <= b[3] for lat, lon in mids)}
    if not chosen:
        chosen = {int(np.argmax(area))}
    biggest = max(area[i] for i in chosen)
    thin = [np.array(r[0])[::max(1, len(r[0]) // 400)] for r in polygons]
    grew = True
    while grew:
        grew = False
        for i, b in enumerate(boxes):
            if i in chosen or area[i] < biggest * .0008:
                continue
            for k in chosen:
                c = boxes[k]
                if b[0] - c[2] > 1.2 or c[0] - b[2] > 1.2 or b[1] - c[3] > 1.2 or c[1] - b[3] > 1.2:
                    continue
                p, q = thin[i], thin[k]
                if min(np.hypot(q[:, 0] - x, q[:, 1] - y).min() for x, y in p) < .8:
                    chosen.add(i)
                    grew = True
                    break
    return [polygons[i] for i in chosen]


def busiest(tracks):
    """The rides around the place with the most rides nearby (within about 120 km)."""
    m = np.array([t[len(t) // 2] for t in tracks])
    near = lambda p: np.hypot(m[:, 0] - p[0], (m[:, 1] - p[1]) * math.cos(math.radians(p[0]))) < 1.1
    best = max((near(p) for p in m[::max(1, len(m) // 300)]), key=lambda n: n.sum())
    return [t for t, n in zip(tracks, best) if n]


def relief(tracks, spots, title, detail, size, hills, fine, outline=None, world=()):
    """tracks: [[(lat, lon)]]. outline: polygons to cut the land to, or None for everything in the frame."""
    if not tracks:
        raise PrintError("There are no routes to print here yet.")
    if outline:
        every = np.array([(lat, lon) for rings in outline for lon, lat in rings[0]])
    else:
        every = np.array([p for t in tracks for p in t])
    lon0 = np.median(every[:, 1])
    lons = (every[:, 1] - lon0 + 180) % 360 - 180 + lon0
    proj = Projection((every[:, 0].min() + every[:, 0].max()) / 2, (lons.min() + lons.max()) / 2)
    x, y = proj.to_xy(every[:, 0], every[:, 1])
    w, h = max(np.ptp(x), 400), max(np.ptp(y), 400)
    pad = max(w, h) * (.05 if outline else .1)
    w, h = max(w + 2 * pad, (h + 2 * pad) * .62), max(h + 2 * pad, (w + 2 * pad) * .5)
    x0, y0 = (x.min() + x.max() - w) / 2, (y.min() + y.max() - h) / 2
    scale = size / max(w, h)                                                    # mm per meter on the ground
    cell = max(.4, size / 500) if fine else size / 190
    nx, ny = max(20, round(w * scale / cell)), max(20, round(h * scale / cell))
    step = cell / scale
    gx, gy = np.meshgrid(x0 + np.arange(nx + 1) * step, y0 + np.arange(ny + 1) * step)
    ground = blur(heights(*proj.to_latlon(gx, gy), step))
    middle = (ground[:-1, :-1] + ground[1:, :-1] + ground[:-1, 1:] + ground[1:, 1:]) / 4
    if outline:
        land = rasterize(outline, proj, x0, y0, step, (ny, nx))
    else:
        inside = rasterize(world, proj, x0, y0, step, (ny, nx)) if len(world) else np.ones((ny, nx), bool)
        for _ in range(min(60, int(2500 / step) + 1)):                         # stay clear of the simplified coastline
            p = np.pad(inside, 1, constant_values=True)
            inside = p[1:-1, 1:-1] & p[:-2, 1:-1] & p[2:, 1:-1] & p[1:-1, :-2] & p[1:-1, 2:]
        land = (middle > .5) | inside
    cells = lambda t: np.stack([(a - o) / step for a, o in zip(proj.to_xy(*np.array(t).T[:2]), (x0, y0))], 1)
    width = min(2.4, max(1.2, size * .0095)) if len(tracks) == 1 else min(1.6, max(1.0, size * .006))
    route = draw_lines((ny, nx), [cells(t) for t in tracks], max(width / cell, 2))
    edge = max(2, round(1.2 / cell))
    route[:edge] = route[-edge:] = False
    route[:, :edge] = route[:, -edge:] = False
    marks = dots((ny, nx), cells(spots) if len(spots) else [], max(1.3, width * .8) / cell, max(5.5, width * 3) / cell)
    marks = untangle(marks)
    route = untangle(route & ~marks)
    land = untangle(land | route | marks)
    if not land.any():
        raise PrintError("There's no land here to print.")
    corner = np.zeros((ny + 1, nx + 1), bool)
    for s in (np.s_[:-1, :-1], np.s_[:-1, 1:], np.s_[1:, :-1], np.s_[1:, 1:]):
        corner[s] |= land
    lo, hi = np.percentile(ground[corner], .2), np.percentile(ground[corner], 99.95)
    if outline and lo < 400:
        lo = max(0, lo)
    true = max(hi - lo, 1) * scale
    tall = float(np.clip(true * 1.6, size * .045, size * .15)) * hills
    top = BASE + FLOOR + np.clip((ground - lo) / max(hi - lo, 1), 0, 1.04) * tall
    W, H, strip = nx * cell, ny * cell, 17 if title or detail else 0
    margin = 2.0
    parts = [("Base", 1, plate(W + 2 * margin, H + 2 * margin + strip, 0, BASE)),
             ("Land", 2, solid(land, BASE, top, cell, margin, margin + strip)),
             ("Route", 3, solid(route, top, top + RAISE, cell, margin, margin + strip)),
             ("Photo spots", 4, solid(marks, top, top + RAISE + .8, cell, margin, margin + strip)),
             ("Lettering", 4, caption(title, detail, W + 2 * margin, 1.5, BASE, .2 if fine else .3))]
    return [p for p in parts if p[2] is not None], {"stretch": round(tall / true, 1)}


# ---------- stage profile ----------
def profile(points, photo_d, title, detail, size, hills, fine):
    """points: [(distance, altitude)] in meters. Printed lying down; stands on its long edge."""
    if len(points) < 2 or points[0][1] is None:
        raise PrintError("This ride has no elevation, so there's no profile to print.")
    d, a = np.array([p[0] for p in points], float), np.array([p[1] for p in points], float)
    d += np.arange(len(d)) * 1e-6
    cell = .3 if fine else .6
    nx = round(size / cell)
    at = (np.arange(nx) + .5) / nx * d[-1]
    alt = np.interp(at, d, a)
    deep, strip = 11.0, 19.0
    tall = size * .3 * hills
    room = max(np.ptp(alt), 80)
    top = strip + 7 + (alt - alt.min()) / room * (tall - 7)
    ny = round((top.max() + cell) / cell)
    y = (np.arange(ny)[:, None] + .5) * cell
    body = untangle(y < top[None, :])
    n = min(200, nx // 5)
    cut = np.linspace(0, d[-1], n + 1)
    grade = np.diff(np.interp(cut, d, a)) / np.diff(cut) * 100
    g = np.repeat(grade, math.ceil(nx / n))[:nx] if n * math.ceil(nx / n) == nx else grade[np.minimum((np.arange(nx) * n) // nx, n - 1)]
    face = (y > strip) & (y < top[None, :] - .8)
    marks = dots((ny, nx), [(x / d[-1] * nx, (np.interp(x, d, strip + 7 + (a - alt.min()) / room * (tall - 7)) - 4.2) / cell) for x in photo_d], 1.5 / cell, 6 / cell)
    marks = untangle(marks & face)
    some, steep = untangle(face & (g >= 3)[None, :] & (g < 6)[None, :] & ~marks), untangle(face & (g >= 6)[None, :] & ~marks)
    parts = [("Plaque", 1, solid(body, 0, deep, cell)),
             ("Climbs, 3 to 6%", 2, solid(some, deep, deep + .8, cell)),
             ("Climbs, 6% and up", 3, solid(steep, deep, deep + .8, cell)),
             ("Photo spots", 4, solid(marks, deep, deep + 1.4, cell)),
             ("Lettering", 4, caption(title, detail, size, 1.2, deep, .2 if fine else .3, center=False))]
    return [p for p in parts if p[2] is not None], {}


# ---------- files ----------
def facts(parts):
    v = np.concatenate([p[2][0] for p in parts])
    return [round(float(x), 1) for x in v.max(0) - v.min(0)]


def as_preview(parts, info):
    """For the 3D view in the browser: a JSON header, then each part's corners and triangles."""
    body, head = b"", {"size": facts(parts), "parts": [], **info}
    for name, slot, (v, f) in parts:
        body += v.astype("<f4").tobytes() + f.astype("<u4").tobytes()
        head["parts"].append({"name": name, "slot": slot, "corners": len(v), "triangles": len(f)})
    h = json.dumps(head).encode()
    h += b" " * (-len(h) % 4)
    return struct.pack("<I", len(h)) + h + body


def as_stl(parts):
    out = []
    for _, _, (v, f) in parts:
        t = v[f].astype("<f4")
        n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
        n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
        r = np.zeros(len(f), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
        r["n"], r["v"] = n, t
        out.append(r.tobytes())
    return b"immichcyclist".ljust(80) + struct.pack("<I", sum(len(p[2][1]) for p in parts)) + b"".join(out)


def as_3mf(parts, name):
    esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    top = len(parts) + 1
    w, h, _ = facts(parts)
    out = io.StringIO()
    out.write('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\n'
              f'<metadata name="Title">{esc(name)}</metadata>\n<metadata name="Application">immichcyclist</metadata>\n<resources>\n')
    for k, (part, _, (v, f)) in enumerate(parts, 1):
        out.write(f'<object id="{k}" name="{esc(part)}" type="model"><mesh><vertices>\n')
        out.write("".join('<vertex x="%.3f" y="%.3f" z="%.3f"/>\n' % tuple(p) for p in v.tolist()))
        out.write("</vertices><triangles>\n")
        out.write("".join('<triangle v1="%d" v2="%d" v3="%d"/>\n' % tuple(t) for t in f.tolist()))
        out.write("</triangles></mesh></object>\n")
    out.write(f'<object id="{top}" name="{esc(name)}" type="model"><components>' + "".join(f'<component objectid="{k}"/>' for k in range(1, top)) +
              f'</components></object>\n</resources>\n<build><item objectid="{top}" transform="1 0 0 0 1 0 0 0 1 {135 - w / 2:.2f} {135 - h / 2:.2f} 0"/></build>\n</model>\n')
    # Which filament each part uses, in the form Orca, Bambu Studio and Snapmaker Orca read
    config = f'<?xml version="1.0" encoding="UTF-8"?>\n<config>\n<object id="{top}">\n<metadata key="name" value="{esc(name)}"/>\n<metadata key="extruder" value="1"/>\n'
    for k, (part, slot, _) in enumerate(parts, 1):
        config += f'<part id="{k}" subtype="normal_part">\n<metadata key="name" value="{esc(part)}"/>\n<metadata key="extruder" value="{slot}"/>\n</part>\n'
    config += "</object>\n</config>\n"
    file = io.BytesIO()
    with zipfile.ZipFile(file, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/><Default Extension="config" ContentType="application/xml"/></Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        z.writestr("3D/3dmodel.model", out.getvalue())
        z.writestr("Metadata/model_settings.config", config)
    return file.getvalue()
