"""3D prints of rides: a relief map with the route raised on it, or the stage profile as a standing plaque.

Every part is a separate closed solid with its own filament number, so a multi-color printer
can print it as is. Terrain heights come from Mapterhorn, or from the Terrain Tiles open data set on AWS when it's down.
"""
import io, json, math, os, re, struct, time, unicodedata, zipfile
from concurrent.futures import ThreadPoolExecutor
import landcover
import manifold3d as m3
import numpy as np
import requests
from PIL import Image, ImageDraw, ImageFont, ImageOps

# Where heights come from, best first: (short name, address, pixels per tile, largest zoom, zoom covered everywhere)
SOURCES = [("mh-", os.environ.get("TERRAIN_URL", "https://tiles.mapterhorn.com/{z}/{x}/{y}.webp"), 512, 15, 12),
           ("", os.environ.get("TERRAIN_BACKUP_URL", "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"), 256, 14, 14)]
CACHE = os.environ.get("CACHE_DIR", "/cache")
FONT = os.environ.get("FONT", "/web/overpass.woff2")
FONT_CJK = os.environ.get("FONT_CJK", "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf")
BASE = 2.4            # mm: the plate under everything
FLOOR = 1.4           # mm: the lowest land above the plate
RAISE = 1.0           # mm: how far routes and letters stand out
FRAME = 2.0           # mm: plate showing around a one-piece map
STRIP = 19.0          # mm: room for a glued-in title plaque at the front of a one-piece map
PLAQUE = 15.0         # mm: its height
GAP = .2              # mm: space on each side of a glued-in piece
CRISP = .9            # how much ridges and valleys are sharpened. 0 leaves the land as measured.
R = 6371008.8


class SourceDown(Exception):
    """A terrain source isn't answering, so the next one should be tried for the whole map."""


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
def tile(source, z, x, y):
    name, url, size, _, everywhere = SOURCES[source]
    path = os.path.join(CACHE, f"{name}{z}-{x}-{y}.png")
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        for last in (False, True):
            try:
                r = requests.get(url.format(z=z, x=x, y=y), timeout=20, headers={"User-Agent": "immichcyclist/1.0 (self-hosted ride dashboard)"})
                if r.status_code < 500 and r.status_code != 429:
                    break
            except requests.RequestException:
                pass
            if last:
                raise SourceDown
            time.sleep(1)
        if r.status_code in ((204, 404) if name else (403, 404)):
            data = b""                                                         # sea, or no finer data here
        elif r.status_code != 200:
            raise SourceDown
        else:
            data = r.content
        os.makedirs(CACHE, exist_ok=True)
        tmp = f"{path}.{os.getpid()}"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    if data:
        try:
            a = np.asarray(Image.open(io.BytesIO(data)).convert("RGB"), np.float32)
        except OSError:
            os.remove(path)
            raise SourceDown
        return a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768
    if z <= everywhere:
        return np.zeros((size, size), np.float32)
    whole, half = tile(source, z - 1, x // 2, y // 2), size // 2                # enlarge the coarser tile
    part = np.pad(whole, 1, mode="edge")[(y % 2) * half:(y % 2) * half + half + 2, (x % 2) * half:(x % 2) * half + half + 2]
    at = (np.arange(size) + .5) / 2 + .5
    i, f = np.floor(at).astype(int), (at % 1).astype(np.float32)
    rows = part[i] * (1 - f)[:, None] + part[i + 1] * f[:, None]
    return rows[:, i] * (1 - f) + rows[:, i + 1] * f


def heights(lat, lon, spacing, middle, source=0):
    """Meters above sea level at each point. spacing: meters between points. middle: the map's latitude, so every tile of it uses the same data."""
    size, most = SOURCES[source][2:4]
    mid = math.radians(float(np.clip(middle, -80, 80)))
    z = int(np.clip(math.ceil(math.log2(40075017 / size * math.cos(mid) / spacing)), 0, most))
    lon = np.where(lon - np.median(lon) > 180, lon - 360, np.where(lon - np.median(lon) < -180, lon + 360, lon))
    s = np.sin(np.radians(np.clip(lat, -85, 85)))
    while True:
        n = size * 2 ** z
        px, py = (lon + 180) / 360 * n - .5, (.5 - np.log((1 + s) / (1 - s)) / (4 * math.pi)) * n - .5
        x0, x1, y0, y1 = int(np.floor(px.min() / size)), int(np.floor((px.max() + 1) / size)), int(np.floor(max(py.min(), 0) / size)), int(np.floor((py.max() + 1) / size))
        if (x1 - x0 + 1) * (y1 - y0 + 1) * size * size <= 64 * 65536 or z == 0:
            break
        z -= 1
    side = 2 ** z
    jobs = [(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]
    mosaic = np.zeros(((y1 - y0 + 1) * size, (x1 - x0 + 1) * size), np.float32)
    with ThreadPoolExecutor(8) as pool:
        for (x, y), t in zip(jobs, pool.map(lambda j: tile(source, z, j[0] % side, min(max(j[1], 0), side - 1)), jobs)):
            mosaic[(y - y0) * size:(y - y0 + 1) * size, (x - x0) * size:(x - x0 + 1) * size] = t
    fx, fy = np.clip(px - x0 * size, 0, mosaic.shape[1] - 1.001), np.clip(py - y0 * size, 0, mosaic.shape[0] - 1.001)
    i, j = fx.astype(int), fy.astype(int)
    fx, fy = fx - i, fy - j
    return ((mosaic[j, i] * (1 - fx) + mosaic[j, i + 1] * fx) * (1 - fy) + (mosaic[j + 1, i] * (1 - fx) + mosaic[j + 1, i + 1] * fx) * fy).astype(np.float64)


def blur(a):
    p = np.pad(a, 1, mode="edge")
    a = (p[:-2] + 2 * p[1:-1] + p[2:]) / 4
    return (a[:, :-2] + 2 * a[:, 1:-1] + a[:, 2:]) / 4


def sharpen(a, reach):
    """Lifts ridges and deepens valleys against the land around them. reach: in cells. The outer 3 x reach cells aren't reliable."""
    n = math.ceil(3 * reach)
    w = np.exp(-.5 * (np.arange(-n, n + 1) / reach) ** 2)
    w, soft = w / w.sum(), a
    for axis in (0, 1):
        p = np.pad(soft, [(n, n) if k == axis else (0, 0) for k in (0, 1)], mode="edge")
        size = soft.shape[axis]
        soft = sum(k * np.take(p, range(i, i + size), axis) for i, k in enumerate(w))
    return a + CRISP * (a - soft)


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


def lettering(text, cap, most, weight):
    """Text as smooth outlines in mm, starting at 0 with its baseline at 0: (flat shape, width, height of a capital). most: widest allowed."""
    if not text:
        return None
    big, cell = 4, .12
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
    soft = np.pad(np.asarray(im, float)[::-1], 1)                               # gray edges say where the outline runs between the dots
    if soft.max() <= 110:
        return None
    foot = im.height - px * 1.2 / big
    shape = as_solid(solid(np.ones((soft.shape[0] - 1, soft.shape[1] - 1), bool), -1, soft, cell, -2.5 * cell, -(foot + .5) * cell)).slice(110).simplify(.012)
    return shape, im.width * cell - 4 * cell, cap


def caption(title, detail, width, y0, z, center=True):
    """Two lines of raised letters on a strip of the given width. Returns the solid."""
    out, largest = m3.CrossSection(), 3.4
    for text, cap, weight, line in ((title, 6.0, 800, 7.6), (detail, 3.4, 750, 2.4)):
        got = lettering(text, min(cap, largest if text is detail else cap), width - 10, weight)
        if got:
            shape, wide, cap = got
            if text is title:
                largest = max(2.0, min(3.4, cap * .75))        # the second line never outgrows the first
            out = out + shape.translate((max(0, (width - wide) / 2) if center else 5, y0 + line))
    return None if out.is_empty() else as_mesh(m3.Manifold.extrude(out, RAISE).translate((0, 0, z)), 0)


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


def main_land(polygons, tracks, every=False):
    """The part of a country worth printing: the land you rode on and what lies close to it, not far-off territories.
    every: the small islands near it too."""
    boxes = [(min(p[0] for p in r[0]), min(p[1] for p in r[0]), max(p[0] for p in r[0]), max(p[1] for p in r[0])) for r in polygons]
    area = [(b[2] - b[0]) * (b[3] - b[1]) for b in boxes]
    mids = [t[len(t) // 2] for t in tracks]
    chosen = {i for i, b in enumerate(boxes) if any(b[0] <= lon <= b[2] and b[1] <= lat <= b[3] for lat, lon in mids)}
    if not chosen:
        chosen = {int(np.argmax(area))}
    biggest = max(area[i] for i in chosen)
    thin = [np.array(r[0])[::max(1, len(r[0]) // 400)] for r in polygons]
    small, grew = set(), True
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
    if every:                                                                  # one step out from the rest, so tiny islands don't lead on to far ones
        for i in set(range(len(polygons))) - chosen:
            b = boxes[i]
            if area[i] >= biggest * .00003 and any(max(b[0] - boxes[k][2], boxes[k][0] - b[2], b[1] - boxes[k][3], boxes[k][1] - b[3]) < .8 and
                                                  min(np.hypot(thin[k][:, 0] - x, thin[k][:, 1] - y).min() for x, y in thin[i]) < .8 for k in list(chosen)):
                small.add(i)
    return [polygons[i] for i in sorted(chosen | small)]


def busiest(tracks):
    """The rides around the place with the most rides nearby (within about 120 km)."""
    m = np.array([t[len(t) // 2] for t in tracks])
    near = lambda p: np.hypot(m[:, 0] - p[0], (m[:, 1] - p[1]) * math.cos(math.radians(p[0]))) < 1.1
    best = max((near(p) for p in m[::max(1, len(m) // 300)]), key=lambda n: n.sum())
    return [t for t, n in zip(tracks, best) if n]


class Scene:
    """A piece of the world laid out in millimeters, ready to be cut into prints."""

    def __init__(self, tracks, spots, long, width=None, depth=None, hill=None, base=BASE, outline=None, world=(), pad=None, extra=(0, 0), source=0, rim=None, fixed=None, stretch=None):
        """long, width, depth: finished size in mm. extra: how much of that the frame and title take up.
        rim: for a country, mm of water to keep around all of its land, with no part of it left out.
        fixed: mm on the print for each meter on the ground, so several maps match. stretch: how much taller than life hills are then."""
        if not tracks:
            raise PrintError("There are no routes to print here yet.")
        self.source, self.gap = source, GAP
        self.days, self.steep, self.lakes, self.rivers, self.flags, self.wants = [], [], [], [], [], []
        self.pictures, self.frames, self.frame, self.facing = [], [], (30, "print"), "up"
        self.look, self.every, self.peaks, self.bold, self.tall = "height", None, True, RAISE, stretch or (min(10.0, max(1.0, .006 / fixed)) if fixed else None)      # look: how the land is colored and shaped                  # pictures: [(place on the map, key, image)]. facing: "up" stands on a table, "out" is for a wall
        width, depth = width and width - extra[0], depth and depth - extra[1]
        every = np.array([(lat, lon) for rings in outline for lon, lat in rings[0]] if outline else [p[:2] for t in tracks for p in t])
        lon0 = np.median(every[:, 1])
        lons = (every[:, 1] - lon0 + 180) % 360 - 180 + lon0
        self.proj = Projection((every[:, 0].min() + every[:, 0].max()) / 2, (lons.min() + lons.max()) / 2)
        x, y = self.proj.to_xy(every[:, 0], every[:, 1])
        w, h = max(np.ptp(x), 400), max(np.ptp(y), 400)
        edge = max(w, h) * (pad if pad is not None else .05 if outline else .1)
        self.rim = rim if outline else None
        if self.rim is not None:                                               # the strip is measured on the print, so work back from its size
            room = [((width or long - extra[0]) - 2 * rim) / w if width or not depth else 9, ((depth or long - extra[1]) - 2 * rim) / h if depth or not width else 9]
            if min(room) <= 0:
                raise PrintError("There's more water than map. Make the map bigger or the strip of water smaller.")
            edge = rim / (fixed or min(room))
        w, h = w + 2 * edge, h + 2 * edge
        if fixed:
            w, h = max(w, h * .5, 60 / fixed), max(h, w * .4, 60 / fixed)
            self.scale, self.W, self.D = fixed, w * fixed, h * fixed
            if max(self.W, self.D) > long:
                raise PrintError(f"At that scale the map would be {max(self.W, self.D):,.0f} mm long, and {long:,.0f} mm is the most for this layout. Put more distance into each {'centimeter or inch' if long > 700 else 'centimeter or inch, or use tiles'}.")
        elif width and depth:                                                  # exact size: show more land on the short side
            self.scale = min(width / w, depth / h)
            self.W, self.D = width, depth
        else:
            w, h = max(w, h * .62), max(h, w * .5)
            self.scale = width / w if width else depth / h if depth else min((long - extra[0]) / w, (long - extra[1]) / h)      # mm per meter on the ground
            self.W, self.D = w * self.scale, h * self.scale
        self.x0, self.y0 = (x.min() + x.max() - self.W / self.scale) / 2, (y.min() + y.max() - self.D / self.scale) / 2
        self.outline, self.world, self.base = outline, world, base
        if self.rim is not None:                                               # islands that would come out as specks can't be printed
            rings_ = [self.mm([(lat, lon) for lon, lat in rings[0]]).tolist() for rings in outline]
            shapes = [(m3.CrossSection([q if area(q) > 0 else q[::-1]]), rings) for q, rings in zip(rings_, outline)]
            most = max(s.area() for s, _ in shapes)
            shapes = [(s, rings) for s, rings in shapes if s.area() > min(2, most)]
            self.outline = [rings for _, rings in shapes]
            self.shore = m3.CrossSection.batch_boolean([s for s, _ in shapes], m3.OpType.Add).simplify(.1).offset(max(self.rim, .1), m3.JoinType.Round)
        self.route, self.paths = [self.mm(t) for t in tracks], {}
        self.spots = self.mm(spots) if len(spots) else np.zeros((0, 2))
        big = max(self.W, self.D)
        self.line = min(3.0, max(1.2, big * .0095)) if len(tracks) == 1 else min(2.2, max(1.0, big * .006))
        if fixed:
            self.line = 2.2                                                    # the same on every map that shares the scale
        self.wide, self.bulge = max(self.line, 2.0), max(1.9, self.line * .85)    # a route piece has to survive handling
        cell = big / 240
        ground, land = self.ground(0, 0, math.ceil(self.W / cell), math.ceil(self.D / cell), cell)
        if not land.any():
            raise PrintError("There's no land here to print.")
        self.wanted, self.sea = hill, bool(outline or 1 - land.mean() > .02)      # sea: some of the plate stays bare
        self.measure(ground[corners(land)])
        self.sketch = land, cell
        apart, kept = max(5.5, self.line * 3), []                              # photo spots, thinned out once for the whole map
        for p in self.spots:
            if all((p[0] - a) ** 2 + (p[1] - b) ** 2 >= apart ** 2 for a, b in kept):
                kept.append(p)
        self.spots = kept

    def measure(self, seen):
        """Sets how heights on the ground turn into heights on the print."""
        self.lo, hi = np.percentile(seen, .2), np.percentile(seen, 99.95)
        if self.outline and self.lo < 400:
            self.lo = max(0, self.lo)
        self.span, big = max(hi - self.lo, 1), min(max(self.W, self.D), 260)
        true = self.span * self.scale
        self.hill = true * self.tall if self.tall else self.wanted or float(np.clip(true * 2.4, big * .07, big * .16))
        self.stretch = round(float(self.hill / true), 1)
        z = self.rise(seen)                                                    # where the terrain changes color, by height
        parts = ((.5, .3), (.87, .65)) if self.sea else ((.38, .25), (.7, .5), (.93, .76))
        self.steps = [float(np.quantile(z, q) + z.min() + (z.max() - z.min()) * f) / 2 for q, f in parts]

    def rise(self, ground):
        """Heights on the ground to heights on the print, in mm."""
        if self.tall:                                                          # the land never gets cut off at the top
            return self.base + FLOOR + np.maximum((ground - self.lo) / self.span, 0) * self.hill
        return self.base + FLOOR + np.clip((ground - self.lo) / self.span, 0, 1.15) * self.hill

    def mm(self, points):
        a = np.array([p[:2] for p in points], float)
        x, y = self.proj.to_xy(a[:, 0], a[:, 1])
        return np.stack([(x - self.x0) * self.scale, (y - self.y0) * self.scale], 1)

    def ground(self, i, j, nx, ny, cell):
        """Terrain heights at the corners of a window of the grid, and which of its cells are land."""
        step = cell / self.scale
        x0, y0 = self.x0 + i * step, self.y0 + j * step
        reach = 2.5 / cell                                                     # sharpen against the land 2.5 mm around on the print
        more = math.ceil(3 * reach) + 1                                        # extra all round, so neighboring tiles come out the same
        gx, gy = np.meshgrid(x0 + np.arange(-more, nx + 1 + more) * step, y0 + np.arange(-more, ny + 1 + more) * step)
        ground = blur(heights(*self.proj.to_latlon(gx, gy), step, math.degrees(self.proj.lat), self.source))
        ground = sharpen(np.maximum(ground, -5), reach)[more:-more, more:-more]
        shape = (ny, nx)
        if self.outline:
            return ground, rasterize(self.outline, self.proj, x0, y0, step, shape)
        middle = (ground[:-1, :-1] + ground[1:, :-1] + ground[:-1, 1:] + ground[1:, 1:]) / 4
        grow = min(60, int(2500 / step) + 1)                                   # stay clear of the simplified coastline
        wide = (ny + 2 * grow, nx + 2 * grow)
        inside = rasterize(self.world, self.proj, x0 - grow * step, y0 - grow * step, step, wide) if len(self.world) else np.ones(wide, bool)
        for _ in range(grow):
            inside = inside[1:-1, 1:-1] & inside[:-2, 1:-1] & inside[2:, 1:-1] & inside[1:-1, :-2] & inside[1:-1, 2:]
        return ground, (middle > .5) | inside

    def window(self, i, j, nx, ny, cell, frame=False):
        """Land, route and photo spots for part of the grid, as solids in map millimeters."""
        ground, land = self.ground(i, j, nx, ny, cell)
        local = lambda pts: pts / cell - (i, j)
        box = np.array([[-20, -20], [nx + 20, ny + 20]])
        lines = [p for p in map(local, self.route) if (p.max(0) > box[0]).all() and (p.min(0) < box[1]).all()]
        route = draw_lines((ny, nx), lines, max(self.line / cell, 2)) if lines else np.zeros((ny, nx), bool)
        if frame:
            e = max(2, round(1.2 / cell))
            route[:e] = route[-e:] = False
            route[:, :e] = route[:, -e:] = False
        marks = np.zeros((ny, nx), bool)
        r = max(1.3, self.line * .8) / cell
        for x, y in (local(np.array(p)) for p in self.spots):
            if -r < x < nx + r and -r < y < ny + r:
                n = int(r) + 2
                jj, ii = np.mgrid[max(0, int(y) - n):max(0, min(ny, int(y) + n + 1)), max(0, int(x) - n):max(0, min(nx, int(x) + n + 1))]
                marks[jj, ii] |= (ii + .5 - x) ** 2 + (jj + .5 - y) ** 2 <= r ** 2
        marks = untangle(marks)
        route = untangle(route & ~marks)
        land = untangle(land | route | marks)
        top = self.rise(ground)
        at = (cell, i * cell, j * cell)
        return {"Land": solid(land, self.base, top, *at), "Route": solid(route, top, top + RAISE, *at), "Photo spots": solid(marks, top, top + RAISE + .8, *at)}


    # ----- terrain in four colors, with the route as its own piece -----
    def trace(self, lines, fine, wide=None):
        """Lines on the map as a flat shape in map mm, the width of the route."""
        grid, turn, segs = (.2, 16, set()) if fine else (.3, 12, set())
        for t in lines:                                                        # roads ridden many times count once
            q = np.round(np.asarray(t) / grid).astype(int)
            q = q[np.r_[True, (np.diff(q, axis=0) != 0).any(1)]]
            segs |= {(a, b) if a < b else (b, a) for a, b in zip(map(tuple, q[:-1].tolist()), map(tuple, q[1:].tolist()))}
        w, shapes = (wide or self.wide) / 2, []
        for (ax, ay), (bx, by) in segs:
            ax, ay, bx, by = ax * grid, ay * grid, bx * grid, by * grid
            a = math.atan2(by - ay, bx - ax) + math.pi / 2
            arc = lambda x, y, a: [(x + w * math.cos(a + math.pi * k / turn * 2), y + w * math.sin(a + math.pi * k / turn * 2)) for k in range(turn // 2 + 1)]
            shapes.append(arc(ax, ay, a) + arc(bx, by, a + math.pi))
        return tidy_shape(m3.CrossSection(shapes)) if shapes else m3.CrossSection()

    def groups(self, fine):
        """The route as pieces to print: [(name, slot, flat shape)], none overlapping. Photo spots are round bulges."""
        if fine in self.paths:
            return self.paths[fine]
        if self.days:
            out, used = [], m3.CrossSection()
            for k, (name, lines) in enumerate(self.days):
                shape = self.trace(lines, fine)
                out.append((name, 10 + k % 4, shape - used.offset(self.gap, m3.JoinType.Round)))
                used = used + shape
        else:
            whole = self.trace(self.route, fine)
            steep = self.trace(self.steep, fine) ^ whole if self.steep else m3.CrossSection()
            out = [("Route", 5, whole - steep.offset(self.gap, m3.JoinType.Round) if self.steep else whole)] + ([("Steep climbs", 8, steep)] if self.steep else [])
        for p in self.spots:
            dot = m3.CrossSection.circle(self.bulge, 32).translate(tuple(p))
            k = max(range(len(out)), key=lambda k: (out[k][2] ^ dot).area())
            others = [g[2] for i, g in enumerate(out) if i != k]
            dot = dot - m3.CrossSection.batch_boolean(others, m3.OpType.Add).offset(self.gap, m3.JoinType.Round) if others else dot
            out[k] = (*out[k][:2], out[k][2] + dot)
        self.paths[fine] = [(n, c, tidy_shape(g, 0)) for n, c, g in out]
        return self.paths[fine]

    def add_places(self, found, metric, flags):
        """Lakes, rivers and pass flags from places.near()."""
        for outer, holes in found["lakes"]:
            shape = m3.CrossSection([wound(self.mm(q).tolist()) for q in outer])
            if holes:
                shape = shape - m3.CrossSection([wound(self.mm(q).tolist()) for q in holes])
            shape = shape.offset(-.35, m3.JoinType.Round).offset(.35, m3.JoinType.Round).simplify(.04)
            if shape.area() > 14:
                ring = np.concatenate([np.asarray(q) for q in shape.to_polygons()])
                shore = self.altitude(ring[::max(1, len(ring) // 300)])
                self.lakes.append((shape, float(np.quantile(shore, .25))))
        named = {}
        for k, (name, line) in enumerate(found["rivers"]):                     # the longest rivers on this map, so grooves don't fill it
            q = self.mm(line)
            inside = ((q > -5) & (q < (self.W + 5, self.D + 5))).all(1)
            step = np.hypot(*np.diff(q, axis=0).T)
            got = named.setdefault(name or k, [0.0, []])
            got[0] += float(step[inside[1:] & inside[:-1]].sum())
            got[1].append(q)
        for long, lines in sorted(named.values(), key=lambda v: -v[0])[:40]:
            if long > 12:
                self.rivers += lines
        if flags:
            trail = np.concatenate(self.route)
            for lat, lon, name, high in found["passes"]:
                p = self.mm([(lat, lon)])[0]
                d = np.hypot(*(trail - p).T)
                if d.min() / self.scale < 250:                                 # you rode over it
                    self.wants.append((trail[d.argmin()], name, high if high is not None else float(self.altitude(p, 30)[0]), metric))
            self.wants.sort(key=lambda w: -w[2])

    def altitude(self, points, spacing=None):
        """Meters above sea level at points on the map, by default as finely as the map itself."""
        p = np.asarray(points, float).reshape(-1, 2)
        lat, lon = self.proj.to_latlon(self.x0 + p[:, :1] / self.scale, self.y0 + p[:, 1:] / self.scale)
        return heights(lat, lon, spacing or .7 / self.scale, math.degrees(self.proj.lat), self.source)[:, 0]

    def plant(self, regions, metric):
        """Finds room for the flags, each fully inside one of the printed regions."""
        whole = self.trace(self.route, False).offset(self.gap + .2, m3.JoinType.Round)
        regions = [g.offset(-.8, m3.JoinType.Miter) for g in regions]
        for at, name, high, _ in self.wants:
            if len(self.flags) >= 8 or any(math.hypot(f["near"][0] - at[0], f["near"][1] - at[1]) < 8 for f in self.flags):
                continue
            for far, a in ((f, a) for f in (3.2, 4.2, 5.5, 7) for a in range(0, 360, 20)):      # the nearest free spot beside the route
                x, y = at[0] + far * math.cos(math.radians(a)), at[1] + far * math.sin(math.radians(a))
                foot = m3.CrossSection.square((3, 3), True).translate((x, y))
                if any((foot ^ g).area() > 8.99 for g in regions) and (foot ^ whole).is_empty() and all((foot ^ q).is_empty() for q, _ in self.lakes) \
                        and all(math.hypot(f["at"][0] - x, f["at"][1] - y) > 5 for f in self.flags):
                    self.flags.append({"at": (x, y), "near": at, "foot": (2, 1.6), "clear": self.clearance((x, y), 0, 40), "name": name, "high": f"{high:,.0f} m" if metric else f"{high * 3.28084:,.0f} ft"})
                    break

    def clearance(self, at, left, right):
        """How far a sign has to rise above its foot to clear the hills around it. left, right: its reach to each side."""
        x, y = np.meshgrid(np.linspace(at[0] - left, at[0] + right, 60), at[1] + np.array([-3, -1.5, 0, 1.5, 3]))
        inside = (x > 0) & (x < self.W) & (y > 0) & (y < self.D)
        around = self.rise(self.altitude(np.stack([x[inside], y[inside]], 1))) if inside.any() else np.zeros(1)
        return max(0.0, float(np.max(around)) - float(self.rise(self.altitude(at))[0])) + .07 * self.hill      # ridges print a little sharper than they are

    def hang(self, regions, w):
        """Finds room for picture frames, as close as possible to where each photo was taken and standing behind the route."""
        if not self.pictures:
            return
        if self.facing == "out":
            return self.hang_out(regions, w)
        whole = self.trace(self.route, False).offset(self.gap + .3, m3.JoinType.Round)
        regions = [g.offset(-1.4, m3.JoinType.Miter) for g in regions]
        for at, key, image in self.pictures:
            best = None
            for far in (4, 5.5, 7.5, 10, 13, 17, 22):
                for a in (90, 70, 110, 50, 130, 30, 150, 10, 170, -10, 190, -40, 220, -90):
                    x, y = at[0] + far * math.cos(math.radians(a)), at[1] + far * math.sin(math.radians(a))
                    foot = m3.CrossSection.square((5.2, 3.6), True).translate((x, y))
                    if any((foot ^ g).area() > 18.7 for g in regions) and (foot ^ whole).is_empty() and all((foot ^ q).is_empty() for q, _ in self.lakes) \
                            and all(abs(f["at"][0] - x) > w + 6 or abs(f["at"][1] - y) > 8 for f in self.frames) and all(abs(f["at"][1] - y) > 5 or x + w / 2 + 3 < f["at"][0] - 1 or x - w / 2 - 3 > f["at"][0] + 44 for f in self.flags) and all(math.hypot(f["at"][0] - x, f["at"][1] - y) > 7 for f in self.flags):
                        best = x, y
                        break
                if best:
                    break
            if best:
                self.frames.append({"at": best, "foot": (4, 2.4), "clear": self.clearance(best, w / 2 + 2, w / 2 + 2), "key": key, "image": image, "number": len(self.frames) + 1})

    def hang_out(self, regions, w):
        """The same for a map on a wall: pictures lie level above the land, facing out, just north of where each photo was taken."""
        whole = self.trace(self.route, False).offset(self.gap + .3, m3.JoinType.Round)
        regions, rims = [g.offset(-1.4, m3.JoinType.Miter) for g in regions], 5
        flags = [(f["at"][0] - 3, f["at"][1] - 4, f["at"][0] + 44, f["at"][1] + 4) for f in self.flags]
        for at, key, image in self.pictures:
            W, H, best = w + rims, w * (.75 if image.width >= image.height else 1.25) + rims, None
            for beyond in (0, 40):                                             # inside the map if there's room, or else over its edge
                for far in (4, 7, 10, 14, 19, 25, 32):
                    for a in (90, 75, 105, 55, 125, 270, 30, 150, 285, 255, 0, 180):
                        c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
                        out = min(W / 2 / max(abs(c), 1e-6), H / 2 / max(abs(s), 1e-6)) + far      # clear of the spot itself
                        x, y = at[0] + out * c, at[1] + out * s
                        if not (W / 2 - beyond < x < self.W - W / 2 + beyond and H / 2 - beyond < y < self.D - H / 2 + beyond):
                            continue
                        foot = m3.CrossSection.square((7.4, 7.4), True).translate((x, y))
                        if any((foot ^ g).area() > 54.7 for g in regions) and (foot ^ whole).is_empty() and all((foot ^ q).is_empty() for q, _ in self.lakes) \
                                and all(abs(f["at"][0] - x) > (f["wide"][0] + W) / 2 + 2 or abs(f["at"][1] - y) > (f["wide"][1] + H) / 2 + 2 for f in self.frames) \
                                and all(x + W / 2 < q[0] or x - W / 2 > q[2] or y + H / 2 < q[1] or y - H / 2 > q[3] for q in flags):
                            best = x, y
                            break
                    if best:
                        break
                if best:
                    break
            if best:
                gx, gy = np.meshgrid(np.linspace(best[0] - W / 2 - 1, best[0] + W / 2 + 1, 40), np.linspace(best[1] - H / 2 - 1, best[1] + H / 2 + 1, 40))
                inside = (gx > 0) & (gx < self.W) & (gy > 0) & (gy < self.D)
                over = float(np.max(self.rise(self.altitude(np.stack([gx[inside], gy[inside]], 1))))) - float(self.rise(self.altitude(best))[0])
                self.frames.append({"at": best, "foot": (6, 6), "wide": (W, H), "clear": max(0, over) + .07 * self.hill + 2, "key": key, "image": image, "number": len(self.frames) + 1})

    def coast(self, land, x0, y0, cell):
        """The edge of the land as a smooth line instead of steps along the grid. land: cells, with a few to spare all round."""
        if land.all():
            return None
        soft = np.pad(land.astype(float), 1, mode="edge")
        soft = (soft[:-1, :-1] + soft[1:, :-1] + soft[:-1, 1:] + soft[1:, 1:]) / 4      # at the cell corners
        soft = blur(blur(soft))
        body = solid(np.ones(land.shape, bool), -1, soft, cell, x0, y0)
        return as_solid(body).slice(.5).simplify(cell * .08)

    def carve(self, i, j, nx, ny, cell, edge, fine, inset=0.0):
        """Part of the map: (terrain with slots, [(name, slot, piece)]). edge: the outline to keep, as a flat shape.
        Slots have a flat bottom, so route pieces print standing on the bed and drop straight in."""
        more = 6
        ground, around = self.ground(i - more, j - more, nx + 2 * more, ny + 2 * more, cell)
        ground, land = ground[more:-more, more:-more], around[more:-more, more:-more]
        coast = self.coast(around, (i - more) * cell, (j - more) * cell, cell)
        top, at = self.rise(ground), (cell, i * cell, j * cell)
        self.at = i, j, nx, ny, cell
        if self.look == "steps":
            self.levels()
        gap, keep = self.gap, edge.offset(-max(self.gap / 2, inset), m3.JoinType.Miter)
        route = [(n, c, p) for n, c, g in self.groups(fine) for p in (g ^ keep).decompose() if p.area() > 8]
        pieces, slots = [], []

        def cells(shape):
            im = Image.new("1", (nx, ny))
            d = ImageDraw.Draw(im)
            for ring in shape.to_polygons():
                q = np.asarray(ring) / cell - (i, j)
                if len(q) > 2:
                    d.polygon([tuple(x) for x in q.tolist()], fill=1 if area(q.tolist()) > 0 else 0)
            return np.asarray(im).astype(bool)

        if self.rivers:                                                        # grooves, so they need no color of their own
            local = [q / cell - (i, j) for q in self.rivers]
            local = [q for q in local if (q.max(0) > -20).all() and (q.min(0) < (nx + 20, ny + 20)).all()]
            if local:
                wet = corners(draw_lines((ny, nx), local, max(.9 / cell, 2)))
                top[wet] = np.maximum(top[wet] - .7, self.base + .6)
        banks = [cells(p.offset(1.4, m3.JoinType.Round)) for _, _, p in route]  # land on both sides, also where the route crosses water
        for b in banks:
            land = land | b
        if coast is not None:                                                  # the exact edge is cut below, so start a little wider
            for _ in range(2):
                q = np.pad(land, 1)
                land = q[1:-1, 1:-1] | q[:-2, 1:-1] | q[2:, 1:-1] | q[1:-1, :-2] | q[1:-1, 2:]
            coast = coast + m3.CrossSection.batch_boolean([p.offset(1.2, m3.JoinType.Round) for _, _, p in route], m3.OpType.Add) if route else coast
        road = m3.CrossSection.batch_boolean([p for _, _, p in route], m3.OpType.Add).offset(gap + .9, m3.JoinType.Round) if route else m3.CrossSection()
        for shape, high in self.lakes:                                         # flat blue pieces, level with the shore
            for p in ((shape ^ keep) - road).offset(-.3, m3.JoinType.Round).offset(.3, m3.JoinType.Round).decompose():
                if p.area() < 14:
                    continue
                inside, level = cells(p.offset(.5, m3.JoinType.Round)), float(self.rise(np.float64(high)))
                top[corners(inside)] = level
                land = land | inside
                if coast is not None:
                    coast = coast + p.offset(.5, m3.JoinType.Round)
                low = max(self.base, level - 1.6)
                slots.append(m3.Manifold.extrude(p.offset(gap, m3.JoinType.Round), 1000).translate((0, 0, low)))
                pieces.append(("Lake", 9, m3.Manifold.extrude(p, level - low).translate((0, 0, low))))
        for f in self.flags + self.frames:
            size = f["foot"]
            foot = m3.CrossSection.square((size[0] + 2 * gap, size[1] + 2 * gap), True).translate(f["at"])
            if (foot ^ keep).area() > foot.area() * .99:
                c, q = (min(max(round((f["at"][k] - at[k + 1]) / cell), 0), n) for k, n in ((0, nx), (1, ny)))
                high = float(top[q, c])
                if size[0] > 2 and high < self.base + 5:                       # on low land, a small stand for the frame to sit in
                    stand = cells(foot.offset(1.6, m3.JoinType.Round))
                    high = self.base + 5
                    top[corners(stand)] = np.maximum(top[corners(stand)], high)
                    land = land | stand
                    if coast is not None:
                        coast = coast + foot.offset(1.4, m3.JoinType.Round)
                f["low"] = max(self.base, high - 7)
                f["deep"] = high - f["low"]
                if "wide" in f:                                                # clear of the land and route as they're really printed
                    (l, r), (b, t) = ([min(max(round((f["at"][k] + e * (f["wide"][k] / 2 + 1) - at[k + 1]) / cell), 0), n) for e in (-1, 1)] for k, n in ((0, nx), (1, ny)))
                    f["clear"] = max(f["clear"], float(top[b:t + 1, l:r + 1].max()) - high + self.bold + 2)
                slots.append(m3.Manifold.extrude(foot, 1000).translate((0, 0, f["low"])))
        body = solid(untangle(land), self.base, top, *at)
        if body is None:
            return None, []
        body = as_solid(body) ^ m3.Manifold.extrude(edge if coast is None else edge ^ coast, 1000)
        if self.look == "steps":
            body = self.terraces(body)
        bumps = m3.CrossSection.batch_boolean([m3.CrossSection.circle(self.bulge, 32).translate(tuple(p)) for p in self.spots], m3.OpType.Add) if self.spots else None
        for (name, slot, p), bank in zip(route, banks):
            under = top[corners(cells(p))]
            low = max(self.base, math.floor((under.min() - 2) * 5) / 5) if len(under) else self.base
            post = m3.Manifold.extrude(p, 1000).translate((0, 0, low))
            strip = as_solid(solid(untangle(bank), 0, top + self.bold, *at)) ^ post
            if bumps:
                strip = strip + (as_solid(solid(untangle(bank), 0, top + self.bold + .8, *at)) ^ m3.Manifold.extrude(p ^ bumps, 1000).translate((0, 0, low)))
            slots.append(m3.Manifold.extrude(p.offset(gap, m3.JoinType.Round), 1000).translate((0, 0, low)))
            pieces.append((name, slot, strip))
        if slots:
            body = body - m3.Manifold.batch_boolean(slots, m3.OpType.Add)
        return body, pieces

    # ----- other looks -----
    def levels(self):
        """Round heights for contour lines or steps: ([mm on the print], meters or feet between them)."""
        unit = 1 if self.every is None or self.every[1] else .3048
        each = self.every[0] if self.every and self.every[0] else None
        if not each:                                                           # about a dozen, and far enough apart to print
            for each in (5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 2500, 5000):
                n = self.span / (each * unit)
                if n <= 13 and self.hill / max(n, 1e-9) >= 1.4:
                    break
        gap = each * unit
        if self.span / gap > 60 or gap / self.span * self.hill < .5:
            raise PrintError("Those lines or steps would be too close together to print. Put more height between them.")
        if self.look == "steps":                                               # the route has to clear a sheet that stands half a step higher than the land
            self.bold = max(RAISE, gap / self.span * self.hill / 2 + .6)
        first = math.floor(self.lo / gap) + 1
        return [float(self.rise(np.float64(k * gap))) for k in range(first, first + int(self.span * 1.15 / gap) + 1) if k * gap < self.lo + self.span * 1.15], each

    def terraces(self, body):
        """The same land as a stack of flat sheets, like a model cut from cardboard."""
        low, tops = self.base + FLOOR, self.levels()[0]
        tops = [low] + [t for t in tops if t > low + .5]
        sheets = [m3.Manifold.extrude(body.slice(self.base + .02), low - self.base)]
        for a, b in zip(tops, tops[1:]):
            flat = body.slice((a + b) / 2).offset(-.3, m3.JoinType.Round).offset(.3, m3.JoinType.Round).simplify(.02)
            some = [q for q in flat.decompose() if q.area() > 1]
            if not some:
                break
            sheets.append(m3.Manifold.extrude(m3.CrossSection.batch_boolean(some, m3.OpType.Add), b - self.base))
        return m3.Manifold.batch_boolean(sheets, m3.OpType.Add).translate((0, 0, self.base))

    def covered(self):
        """Forest, and bare rock with towns, as flat shapes that don't overlap, for the window being made. The rest is open land."""
        i, j, nx, ny, cell = self.at
        more, step = math.ceil(4 / cell), cell / self.scale
        x, y = np.meshgrid(self.x0 + np.arange(i - more, i + nx + more + 1) * step, self.y0 + np.arange(j - more, j + ny + more + 1) * step)
        kind = landcover.sample(*self.proj.to_latlon(x, y), step)
        wet = np.isin(kind, landcover.WATER)
        out, used = [], m3.CrossSection()
        for kinds in (landcover.TOWN + landcover.ROCK + landcover.SNOW, landcover.TREES):
            soft, dry = np.isin(kind, kinds).astype(float), (~wet).astype(float)
            for _ in range(max(2, round(2 * (.7 / cell) ** 2))):               # speckles smaller than a nozzle can draw melt together
                soft, dry = blur(soft), blur(dry)
            soft = np.where(dry > .02, soft / np.maximum(dry, .02), 0)         # water takes no side, so colors reach the shore
            block = as_solid(solid(np.ones((soft.shape[0] - 1, soft.shape[1] - 1), bool), -1, soft * 100, cell, (i - more) * cell, (j - more) * cell))
            flat = block.slice(50.0)
            flat = (flat - used).offset(-.4, m3.JoinType.Round).offset(.8, m3.JoinType.Round).offset(-.4, m3.JoinType.Round).simplify(.03) - used
            rings = [np.asarray(q).tolist() for q in flat.to_polygons()]
            rings = [q for q in rings if area(q) > 1.6 or area(q) < -2]
            flat = m3.CrossSection(rings) if rings else m3.CrossSection()
            out.append(flat)
            used = used + flat
        return out

    def by_cover(self, body):
        pale, trees = self.covered()
        first = 2 if self.sea else 1
        column = lambda flat: m3.Manifold.extrude(flat, 1000)
        top = None
        if self.peaks:                                                         # above this, the highest land is shown as bare rock
            body, top = body.trim_by_plane((0, 0, -1), -self.steps[-1]), body.trim_by_plane((0, 0, 1), self.steps[-1])
        wood = body ^ column(trees) if not trees.is_empty() else None
        bare = body ^ column(pale) if not pale.is_empty() else None
        rest = body - column(trees + pale)
        if top is not None and self.sea:
            bare = top if bare is None else bare + top
        parts = [("Open land", first, rest), ("Forest", first + 1, wood), ("Towns, rock and peaks" if self.sea else "Towns and rock", first + 2, bare)] + ([("Highest peaks", 4, top)] if top is not None and not self.sea else [])
        return [(n, c, g) for n, c, g in ((n, c, as_mesh(s, .25)) for n, c, s in parts if s is not None) if g]

    def by_lines(self, body):
        first, out = 2 if self.sea else 1, []
        block = lambda z: m3.Manifold.cube((20000, 20000, .24)).translate((-10000, -10000, z - .12))
        lines = m3.Manifold.batch_boolean([block(z) for z in self.levels()[0]], m3.OpType.Add)
        for name, slot, s in (("Land", first, body - lines), ("Contour lines", first + 1, body ^ lines)):
            got = as_mesh(s, .005 if slot > first else .05)
            if got:
                out.append((name, slot, got))
        return out

    def layers(self, body, fine):
        """The terrain cut into its colors: [(name, slot, mesh)]. The cuts are level, so a print changes color only a few times."""
        if self.look == "cover":
            return self.by_cover(body.simplify(.012 if fine else .03))
        if self.look == "lines":
            return self.by_lines(body.simplify(.012 if fine else .03))
        if self.look == "steps":                                               # colors change where a sheet ends
            tops = [self.base + FLOOR] + self.levels()[0]
            self.cuts = [min(tops, key=lambda t: abs(t - s)) + .01 for s in self.steps]
        names = ["Lowland", "Hills", "Peaks"] if self.sea else ["Lowland", "Hills", "Mountains", "Peaks"]
        cuts = self.cuts if self.look == "steps" else self.steps
        body = body.simplify(.012 if fine else .03)
        out, low = [], None
        for k, name in enumerate(names):
            part = body if low is None else body.trim_by_plane((0, 0, 1), low)
            if k < len(cuts):
                part, low = part.trim_by_plane((0, 0, -1), -cuts[k]), cuts[k]
            got = as_mesh(part, .05)
            if got:
                out.append((name, k + (2 if self.sea else 1), got))
        return out


def wound(q):
    """The outline of a shape, counterclockwise."""
    return q if area(q) > 0 else q[::-1]


def tidy_shape(flat, close=.6):
    """Closes slivers and fills holes too small to print."""
    if close:
        flat = flat.offset(close, m3.JoinType.Round).offset(-close, m3.JoinType.Round).simplify(.03)
    rings = [np.asarray(q).tolist() for q in flat.to_polygons()]
    rings = [q for q in rings if area(q) > 0 or area(q) < -5]
    return m3.CrossSection(rings) if rings else flat


SLOTS = {"Base": 1, "Land": 2, "Route": 3, "Photo spots": 4, "Lettering": 4}


def corners(cells):
    c = np.zeros((cells.shape[0] + 1, cells.shape[1] + 1), bool)
    for s in (np.s_[:-1, :-1], np.s_[:-1, 1:], np.s_[1:, :-1], np.s_[1:, 1:]):
        c[s] |= cells
    return c


def shift(mesh, x, y):
    return mesh and (mesh[0] + (x, y, 0), mesh[1])


# A piece is something printed on its own: {"name", "parts": [(name, slot, mesh)], "at": where it belongs in the finished map, "label"}
# In a glued print, slots 1 to 4 are the terrain's. The pieces glued into it print separately ("glue"): route 5, plaque 6,
# lettering 7 and steep climbs 8 in one file, lakes (9) in another, and a color for each day (10 to 13) in a third.
def strips(solids, where, at):
    """Route pieces, standing on the bed. "lift" is how high each sits in the finished map."""
    out, count = [], {}
    for name, slot, s in solids:
        got = as_mesh(s.simplify(.02), 4)
        if got:
            low = got[0].min(0)
            count[name] = count.get(name, 0) + 1
            out.append({"name": name + where, "glue": True, "at": (at[0] + low[0], at[1] + low[1]), "lift": float(low[2]), "parts": [(name, slot, (got[0] - low, got[1]))]})
    seen = {}
    for p in out:
        n = p["parts"][0][0]
        if count[n] > 1:
            seen[n] = seen.get(n, 0) + 1
            p["name"] += f", part {seen[n]}"
    return out


def nameplate(title, detail, w, at, lift, fine):
    parts = [("Plaque", 6, plate(w, PLAQUE, 0, 2.4, 2.0)), ("Lettering", 7, caption(title, detail, w, -.3, 2.4))]
    return {"name": "Title plaque", "glue": True, "at": at, "lift": lift, "parts": [p for p in parts if p[2] is not None]}


def flags(scene, at, fine):
    """Pass flags. They print lying flat, then stand in holes beside the route."""
    out = []
    for f in scene.flags:
        if "low" not in f:
            continue
        lines = [lettering(t, cap, 40, 800) for t, cap in ((f["name"], 3.6), (f["high"], 3.2))]
        lines = [q for q in lines if q]
        w = max(12.0, max(q[1] for q in lines) + 2.8)
        h, pole = 11.4, f["deep"] + max(11, f["clear"] + 3)
        words = m3.CrossSection()
        for (shape, _, _), y in zip(lines, (6.3, 1.7)):
            words = words + shape.translate((1.4, pole + y))
        stick = m3.Manifold.cube((2, pole + h, 1.6)).translate((-1, 0, 0)) + m3.Manifold.cube((w, h, 1.6)).translate((0, pole, 0))
        parts = [("Flags", 6, as_mesh(stick)), ("Lettering", 7, as_mesh(m3.Manifold.extrude(words, .6).translate((0, 0, 1.6)), 0))]
        out.append({"name": f"Flag, {f['name']}", "glue": True, "stand": True, "at": (at[0] + f["at"][0], at[1] + f["at"][1] + .8), "lift": f["low"], "parts": [p for p in parts if p[2] is not None]})
    return out


def tones(image, w, h, fine):
    """A photo as four flat shapes, darkest first, that fill w x h mm without overlapping. Made for a 0.4 mm nozzle, so small detail is smoothed away."""
    cell = .2 if fine else .45
    nx, ny = round(w / cell) + 1, round(h / cell) + 1
    im = ImageOps.fit(image, (nx, ny), Image.LANCZOS).convert("L")
    im = Image.blend(ImageOps.autocontrast(im, cutoff=1), ImageOps.equalize(im), .4)
    soft = blur(np.asarray(im, float)[::-1])
    if fine:
        soft = blur(soft)
    cuts = [.5 * np.quantile(soft, q) + .5 * 255 * q for q in (.25, .5, .75)]
    full, out = m3.CrossSection.square((w, h)), []
    inner = full
    block = as_solid(solid(np.ones((ny - 1, nx - 1), bool), -300, soft, cell))
    for c in cuts:
        lighter = block.slice(float(c)).offset(-.18, m3.JoinType.Round).offset(.36, m3.JoinType.Round).offset(-.18, m3.JoinType.Round) ^ inner
        keep = [q for q in lighter.decompose() if q.area() > .35]
        lighter = (m3.CrossSection.batch_boolean(keep, m3.OpType.Add) if keep else m3.CrossSection()).simplify(.02)
        out.append(inner - lighter)
        inner = lighter
    return out + [inner]


def frames(scene, at, w, style, fine):
    """Small picture frames on a leg. They print lying flat, then stand in holes where the photos were taken.
    style "print": the picture itself, in four filaments. style "paper": a tray for a paper photo, with its number underneath."""
    out, rim = [], 2.0
    if scene.facing == "out":
        return frames_out(scene, at, w, style, fine)
    for f in scene.frames:
        if "low" not in f:
            continue
        im = f["image"]
        h = round(w * (.75 if im.width >= im.height else 1.25), 1)
        room = .3 if style == "paper" else 0
        W, H, leg = w + 2 * rim + 2 * room, h + 2 * rim + 2 * room, f["deep"] + f["clear"] + 2.5
        box = lambda x, y, z, a, b, c: m3.Manifold.cube((a, b, c)).translate((x, y, z))
        body = box(-W / 2, leg, 0, W, H, 2.4) + box(-2, 0, 0, 4, leg + 1, 2.4)
        inside = (-W / 2 + rim, leg + rim)
        if style == "paper":
            body = body - box(*inside, .8, W - 2 * rim, H - 2 * rim, 5)
            digit = lettering(str(f["number"]), min(8, h * .4), w, 800)
            body = body - m3.Manifold.extrude(digit[0].translate((-digit[1] / 2, leg + rim + h * .3)), 2).translate((0, 0, .4))
            parts = [("Picture frames", 6, as_mesh(body))]
        else:
            body = body - box(*inside, 1.6, w, h, 5)
            shapes = tones(im, w, h, fine)
            colors = [m3.Manifold.extrude(q, .4).translate((*inside, 1.6)) if not q.is_empty() else None for q in shapes]
            if colors[0]:
                body = body + colors[0]
            parts = [("Frames and darkest tone", 14, as_mesh(body, 0))] + [(name, 15 + k, as_mesh(c, 0)) for k, (name, c) in enumerate(zip(("Dark tone", "Light tone", "Lightest tone"), colors[1:])) if c]
        place = (at[0] + f["at"][0], at[1] + f["at"][1] + 1.2)
        f["picture"] = {"key": f["key"], "at": [round(place[0] + inside[0], 2), round(place[1] - (.8 if style == "paper" else 2.0), 2), round(f["low"] + inside[1], 2)], "size": [round(W - 2 * rim, 2), round(H - 2 * rim, 2)], "number": f["number"]}
        out.append({"name": f"Picture frame {f['number']}", "glue": True, "stand": True, "at": place, "lift": f["low"], "parts": [p for p in parts if p[2] is not None]})
    return out


def frames_out(scene, at, w, style, fine):
    """The same pictures for a map on a wall. Each is a level plate on a separate leg, so both print flat and without supports.
    The leg's number is on its side, and the plate's is on its back."""
    out, rim, floor, socket = [], 2.0, 2.8, 1.8
    box = lambda x, y, z, a, b, c: m3.Manifold.cube((a, b, c)).translate((x, y, z))
    for f in scene.frames:
        if "low" not in f:
            continue
        im = f["image"]
        h = round(w * (.75 if im.width >= im.height else 1.25), 1)
        room = .3 if style == "paper" else 0
        a, b = w + 2 * room, h + 2 * room
        W, H, leg = a + 2 * rim, b + 2 * rim, f["deep"] + f["clear"] + socket
        number = lettering(str(f["number"]), min(8, h * .3), w, 800)
        body = box(0, 0, 0, W, H, floor + (1.2 if style == "paper" else .8)) - box(rim, rim, floor, a, b, 5)
        body = body - box(W / 2 - 3 - scene.gap, H / 2 - 3 - scene.gap, -1, 6 + 2 * scene.gap, 6 + 2 * scene.gap, 1 + socket)
        body = body - m3.Manifold.extrude(number[0].mirror((1, 0)).translate((W * .25 + number[1] / 2, H / 2 - min(8, h * .3) / 2)), 1.4).translate((0, 0, -1))
        if style == "paper":
            body = body - m3.Manifold.extrude(number[0].translate(((W - number[1]) / 2, H * .3)), 2).translate((0, 0, floor - .4))
            parts, slot = [("Picture frames", 6, as_mesh(body))], 6
        else:
            colors = [m3.Manifold.extrude(q, .4).translate((rim, rim, floor)) if not q.is_empty() else None for q in tones(im, w, h, fine)]
            if colors[0]:
                body = body + colors[0]
            parts, slot = [("Frames and darkest tone", 14, as_mesh(body, 0))] + [(name, 15 + k, as_mesh(c, 0)) for k, (name, c) in enumerate(zip(("Dark tone", "Light tone", "Lightest tone"), colors[1:])) if c], 14
        x, y, lift = at[0] + f["at"][0] - W / 2, at[1] + f["at"][1] - H / 2, f["low"] + leg - socket
        f["picture"] = {"key": f["key"], "at": [round(x + rim, 2), round(y + rim, 2), round(lift + floor, 2)], "size": [round(a, 2), round(b, 2)], "number": f["number"], "flat": True}
        out.append({"name": f"Picture frame {f['number']}", "glue": True, "at": (x, y), "lift": lift, "parts": [p for p in parts if p[2] is not None]})
        post = box(-3, 0, 0, 6, leg, 6)
        small = lettering(str(f["number"]), 3.6, 5.2, 800)
        if leg > 6 and small:
            post = post - m3.Manifold.extrude(small[0].translate((-small[1] / 2, leg / 2 - 1.8)), 1).translate((0, 0, 5.6))
        out.append({"name": f"Leg for picture {f['number']}", "glue": True, "stand": True, "at": (at[0] + f["at"][0], at[1] + f["at"][1] + 3), "lift": f["low"], "parts": [(parts[0][0], slot, as_mesh(post))]})
    return out


def picture_sheet(scene, w, letter):
    """A PDF with the photos at the size of their frames, to print on photo paper and cut out."""
    dpi, dots = 300, lambda mm: round(mm / 25.4 * 300)
    page = (dots(215.9), dots(279.4)) if letter else (dots(210), dots(297))
    font = ImageFont.truetype(FONT, 34)
    try:
        font.set_variation_by_axes([600])
    except OSError:
        pass
    pages, sheet, x, y, row = [], None, 0, 0, 0
    for f in scene.frames:
        if "picture" not in f:
            continue
        a, b = (dots(v - .2) for v in f["picture"]["size"])
        if sheet is None or x + a > page[0] - dots(12):
            x, y = dots(12), (y + row + dots(9)) if sheet else dots(22)
            row = 0
        if sheet is None or y + b > page[1] - dots(14):
            sheet = Image.new("RGB", page, "white")
            pages.append(sheet)
            x, y, row = dots(12), dots(22), 0
            ImageDraw.Draw(sheet).text((dots(12), dots(11)), "Print at 100% (no scaling), then cut along the pictures' edges. Numbers match the ones inside the frames.", fill="#444", font=font)
        sheet.paste(ImageOps.fit(f["image"], (a, b), Image.LANCZOS).convert("RGB"), (x, y))
        ImageDraw.Draw(sheet).text((x, y + b + 8), str(f["number"]), fill="#444", font=font)
        x, row = x + a + dots(6), max(row, b)
    out = io.BytesIO()
    if pages:
        pages[0].save(out, "PDF", resolution=dpi, save_all=True, append_images=pages[1:], quality=93)
    return out.getvalue()


def qr_tag(address, at):
    """A square tag that opens an address when a phone's camera sees it."""
    import segno
    m = np.array([[c for c in row] for row in segno.make(address, error="m", micro=False).matrix], bool)[::-1]
    step = max(.8, 28 / len(m))
    dark = m3.CrossSection([[(x * step, y * step), ((x + 1) * step, y * step), ((x + 1) * step, (y + 1) * step), (x * step, (y + 1) * step)] for y, x in np.argwhere(m).tolist()])
    dark = dark.offset(-.03, m3.JoinType.Miter)                                # so squares that only touch at a corner stay apart
    side = len(m) * step + 8 * step                                            # four empty squares all round, as readers expect
    return {"name": "QR code", "glue": True, "at": at, "parts": [("Lettering", 7, plate(side, side, 0, 2, 2.0)), ("QR code", 6, as_mesh(m3.Manifold.extrude(dark, .6).translate((4 * step, 4 * step, 2)), 0))]}


def mounts(kind, w, h, magnet, tile=None):
    """Holes in the underside for magnets or for hanging on screws, as solids to cut away. Seen from above, from the front left."""
    out = []
    if kind == "magnets":
        d, deep = magnet
        spots = [(w / 2 + tile * .29 * math.cos(math.radians(a)), h / 2 + tile * .29 * math.sin(math.radians(a))) for a in (90, 210, 330)] if tile else \
            [(x, y) for x in ((14, w - 14) if w < 170 else (14, w / 2, w - 14)) for y in ((14, h - 14) if h < 170 else (14, h / 2, h - 14))]
        out = [m3.Manifold.cylinder(deep + .4, d / 2 + .1, quality=48).translate((x, y, -.2)) for x, y in spots]
    elif kind == "wall":
        spots = [(w / 2, h / 2 + tile * .16)] if tile else [(w / 2, h * .8)] if w < 120 else [(w * .25, h * .8), (w * .75, h * .8)]
        for x, y in spots:                                                     # a screw head goes in the round end, then the map slides down onto it
            slot = m3.CrossSection.hull_points([(x + 2.3 * math.cos(math.radians(a)), y + q + 2.3 * math.sin(math.radians(a))) for a in range(0, 360, 15) for q in (0, 9)])
            head = m3.CrossSection.hull_points([(x + 4.6 * math.cos(math.radians(a)), y + q + 4.6 * math.sin(math.radians(a))) for a in range(0, 360, 15) for q in (0, 9)])
            out += [m3.Manifold.extrude(slot + m3.CrossSection.circle(4.6, 48).translate((x, y)), 2.2).translate((0, 0, -.2)), m3.Manifold.extrude(head, 2.8).translate((0, 0, 1.99))]
    return out


def fit_test(magnet, fine=True):
    """A quick print for finding the gap that suits a printer: one strip, five slots, a pair of tile corners with a key, and magnet holes."""
    gaps, wave = (.1, .15, .2, .25, .3), [(1.4 * math.sin(k / 16 * 2 * math.pi), k * 1.25) for k in range(17)]
    step = [m3.CrossSection.batch_hull([m3.CrossSection.circle(1, 32).translate(a), m3.CrossSection.circle(1, 32).translate(b)]) for a, b in zip(wave, wave[1:])]
    strip = m3.CrossSection.batch_boolean(step + [m3.CrossSection.circle(1.9, 48).translate(wave[8])], m3.OpType.Add)
    slots = [m3.Manifold.extrude(strip.offset(g, m3.JoinType.Round), 9).translate((7 + 11 * k, 12.5, 1.4)) for k, g in enumerate(gaps)]
    block = m3.Manifold.cube((58, 36, 4.8)) - m3.Manifold.batch_boolean(slots, m3.OpType.Add)
    marks = m3.CrossSection()
    for k, g in enumerate(gaps):
        shape, wide, _ = lettering(f"{g:.2f}".rstrip("0"), 3.8, 10, 800)
        marks = marks + shape.translate((7 + 11 * k - wide / 2, 3))
    out = [{"name": "Slots", "at": (0, 0), "parts": [("Test pieces", 1, as_mesh(block)), ("Lettering", 1, as_mesh(m3.Manifold.extrude(marks, .6).translate((0, 0, 4.8)), 0))]},
           {"name": "Strip", "at": (62, 12), "parts": [("Test pieces", 1, as_mesh(m3.Manifold.extrude(strip, 4.4).translate((2, 1, 0))))]}]
    for k in (0, 1):
        half = m3.Manifold.cube((14, 19, 4.2)) - m3.Manifold.extrude(m3.CrossSection([KEY]).offset(.12, m3.JoinType.Miter).rotate(90).translate((14 if k == 0 else 0, 9.5)), 3.3).translate((0, 0, -.2))
        out.append({"name": f"Tile corner {k + 1}", "at": (72 + 18 * k, 0), "parts": [("Test pieces", 1, as_mesh(half))]})
    out.append({"name": "Key", "at": (72, 23), "parts": [("Test pieces", 1, as_mesh(m3.Manifold.extrude(m3.CrossSection([KEY]).offset(-.05, m3.JoinType.Miter), 2.8).translate((5, 8, 0))))]})
    d, deep = magnet
    bar = m3.Manifold.cube((3 * (d + 5) + 3, d + 7, deep + 1.2))
    for k, more in enumerate((.1, .2, .3)):
        bar = bar - m3.Manifold.cylinder(deep + 1, (d + more) / 2, quality=48).translate((4 + d / 2 + k * (d + 5), d / 2 + 3.5, 1.2))
    out.append({"name": "Magnet holes", "at": (84, 23), "parts": [("Test pieces", 1, as_mesh(bar))]})
    return out


def glued(scene, title, detail, fine, mount=None, magnet=(6, 3)):
    """The whole map as one framed print, with the route and title as pieces to glue in."""
    big = max(scene.W, scene.D)
    cell = max(.3, big / 700) if fine else max(.35, big / 420)
    nx, ny = max(2, round(scene.W / cell)), max(2, round(scene.D / cell))
    named, m = bool(title or detail), FRAME
    y = m + (STRIP if named else 0)
    edge = m3.CrossSection.square((nx * cell, ny * cell))
    scene.plant([edge.offset(-1.4, m3.JoinType.Miter)], scene.wants and scene.wants[0][3])
    scene.hang([edge.offset(-1.4, m3.JoinType.Miter)], scene.frame[0])
    body, route = scene.carve(0, 0, nx, ny, cell, edge, fine, 1.4)             # the route stops short of the edge, to keep it whole
    w, h = scene.W + 2 * m, scene.D + m + y
    base, pieces, holes = plate(w, h, 0, scene.base), [], mounts(mount, w, h, magnet)
    if named:
        deep = min(.8, scene.base / 3)
        holes.append(as_solid(plate(w - 8, PLAQUE + 2 * scene.gap, 0, 5, 2.0)).translate((4, 2.2, scene.base - deep)))
        pieces.append(nameplate(title, detail, w - 8 - 2 * scene.gap, (4 + scene.gap, 2.2 + scene.gap), scene.base - deep, fine))
    if holes:
        base = as_mesh(as_solid(base) - m3.Manifold.batch_boolean(holes, m3.OpType.Add))
    parts = [("Base", 1, base)] + [(a, b, shift(c, m, y)) for a, b, c in scene.layers(body, fine)]
    return [{"name": title or "Map", "parts": parts, "at": (0, 0)}] + strips(route, "", (m, y)) + flags(scene, (m, y), fine) + frames(scene, (m, y), *scene.frame, fine) + pieces


def one_piece(scene, title, detail, fine, mount=None, magnet=(6, 3)):
    """The whole map as a single framed print."""
    cell = max(.3, max(scene.W, scene.D) / 700) if fine else max(.35, max(scene.W, scene.D) / 420)
    nx, ny = max(2, round(scene.W / cell)), max(2, round(scene.D / cell))
    strip, m = 17 if title or detail else 0, FRAME
    base, holes = plate(scene.W + 2 * m, scene.D + 2 * m + strip, 0, scene.base), mounts(mount, scene.W + 2 * m, scene.D + 2 * m + strip, magnet)
    parts = [("Base", as_mesh(as_solid(base) - m3.Manifold.batch_boolean(holes, m3.OpType.Add)) if holes else base)]
    parts += [(n, shift(trim(s) if fine else s, m, m + strip)) for n, s in scene.window(0, 0, nx, ny, cell, True).items()]
    parts.append(("Lettering", caption(title, detail, scene.W + 2 * m, 1.5, scene.base)))
    return [{"name": title or "Map", "parts": [(n, SLOTS[n], s) for n, s in parts if s is not None], "at": (0, 0)}]


# ---------- tiles ----------
def as_solid(mesh):
    return m3.Manifold(m3.Mesh(vert_properties=np.asarray(mesh[0], np.float32), tri_verts=np.asarray(mesh[1], np.uint32)))


def as_mesh(s, least=.4):
    """Back to corners and triangles, without crumbs too small to print."""
    s = [p for p in s.decompose() if p.volume() > least]
    if not s:
        return None
    m = m3.Manifold.batch_boolean(s, m3.OpType.Add).to_mesh() if len(s) > 1 else s[0].to_mesh()
    return np.asarray(m.vert_properties, float)[:, :3], np.asarray(m.tri_verts, np.int64)


def trim(mesh, least=.4):
    """The same solid with far fewer triangles, never more than 0.02 mm off."""
    return mesh and as_mesh(as_solid(mesh).simplify(.02), least)


def digits(n, h=16.0):
    """A number in seven-segment strokes, mirrored so it reads right from underneath."""
    w, t = h * .5, h * .13
    bars = {"a": (0, h - t, w, h), "d": (0, 0, w, t), "g": (0, h / 2 - t / 2, w, h / 2 + t / 2), "f": (0, h / 2, t, h), "e": (0, 0, t, h / 2), "b": (w - t, h / 2, w, h), "c": (w - t, 0, w, h / 2)}
    lit = {"0": "abcdef", "1": "bc", "2": "abged", "3": "abgcd", "4": "fgbc", "5": "afgcd", "6": "afgedc", "7": "abc", "8": "abcdefg", "9": "abcdfg"}
    text, step, out = str(n), w * 1.45, []
    left = -(len(text) * step - (step - w)) / 2
    for k, c in enumerate(text):
        for b in lit[c]:
            x0, y0, x1, y1 = bars[b]
            x0, x1 = x0 + left + k * step, x1 + left + k * step
            out.append(m3.CrossSection([[(-x1, y0 - h / 2), (-x0, y0 - h / 2), (-x0, y1 - h / 2), (-x1, y1 - h / 2)]]))
    if text.strip("69") == "" or text in ("6", "9"):                            # a bar marks the bottom of 6 and 9
        out.append(m3.CrossSection([[(-w / 2, -h / 2 - 2.2 * t), (w / 2, -h / 2 - 2.2 * t), (w / 2, -h / 2 - 1.2 * t), (-w / 2, -h / 2 - 1.2 * t)]]))
    return m3.CrossSection.batch_boolean(out, m3.OpType.Add)


KEY = [(-4.6, -7.5), (4.6, -7.5), (2.4, 0), (4.6, 7.5), (-4.6, 7.5), (-2.4, 0)]    # bow tie, across the seam


def layout(scene, shape, tile):
    if shape == "square":
        return arrange(scene, shape, tile, 0, 0)
    ways = ((0, .25, .5, .75), (0, .25, .5, .75)) if scene.rim is not None else ((0, .25), (0, .5))
    tries = [arrange(scene, shape, tile, a, b) for b in ways[1] for a in ways[0]]      # start the grid where it takes the fewest tiles
    return min((t for t in tries if t[0]), key=lambda t: len(t[0]), default=tries[0])


def arrange(scene, shape, tile, dx, dy):
    """Where the tiles go: [(corner points, middle)], and the seams between them [(first, second, x, y, angle)]."""
    land, cell = scene.sketch
    spots, seams = {}, []
    if shape == "square":
        nx, ny = max(1, math.ceil(scene.W / tile - .02)), max(1, math.ceil(scene.D / tile - .02))
        a, b = scene.W / nx, scene.D / ny
        for r in range(ny):
            for c in range(nx):
                spots[r, c] = ([(c * a, r * b), (c * a + a, r * b), (c * a + a, r * b + b), (c * a, r * b + b)], (c * a + a / 2, r * b + b / 2))
        near = lambda r, c: ((r, c + 1), (r + 1, c))
    else:
        side = tile / math.sqrt(3)                                             # tile is the width between two flat sides
        cols, rows = math.ceil(scene.W / tile) + 3, math.ceil(scene.D / (1.5 * side)) + 3
        ox, oy = scene.W / 2 - (cols // 2 + dx) * tile, scene.D / 2 - (rows // 2 // 2 * 2 + dy) * 1.5 * side
        for r in range(rows):
            for c in range(cols):
                x, y = ox + c * tile + (r % 2) * tile / 2, oy + r * 1.5 * side
                spots[r, c] = ([(x + side * math.sin(math.radians(60 * k)), y - side * math.cos(math.radians(60 * k))) for k in range(6)], (x, y))
        near = lambda r, c: ((r, c + 1), (r + 1, c + r % 2), (r + 1, c - 1 + r % 2))
    # keep tiles that carry a fair share of the map, any of the route, or (for a country) any land worth printing
    trail = np.concatenate(scene.route)
    ny, nx = land.shape
    cx, cy = np.meshgrid((np.arange(nx) + .5) * cell, (np.arange(ny) + .5) * cell)
    whole, keep = abs(area(next(iter(spots.values()))[0])) / cell ** 2, {}
    for k, (pts, mid) in spots.items():
        if scene.rim is not None:                                              # everything on the land or in its strip of water
            if (scene.shore ^ m3.CrossSection([pts])).area() > .5 or within(pts, trail[:, 0], trail[:, 1]).any():
                keep[k] = (pts, mid)
            continue
        inside = within(pts, cx, cy)
        share = (inside & land).sum() / whole if scene.outline else inside.sum() / whole
        if share > (.03 if scene.outline else .3 if shape != "square" else 0) or within(pts, trail[:, 0], trail[:, 1]).any():
            keep[k] = (pts, mid)
    if scene.rim is not None and shape == "square" and len(keep) >= .8 * len(spots):      # a rectangle that lacks only a corner or two looks broken
        keep = spots
    order = sorted(keep, key=lambda k: (-k[0], k[1]))                          # numbered like reading a page, from the back left
    number = {k: n for n, k in enumerate(order)}
    for k in order:
        for other in near(*k):
            if other in number:
                (x, y), (u, v) = keep[k][1], keep[other][1]
                seams.append((number[k], number[other], (x + u) / 2, (y + v) / 2, math.degrees(math.atan2(v - y, u - x))))
    return [keep[k] for k in order], seams


def area(p):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(p, p[1:] + p[:1])) / 2


def within(pts, x, y):
    """Inside a convex shape given counterclockwise."""
    ok = np.ones(np.shape(x), bool)
    for a, b in zip(pts, pts[1:] + pts[:1]):
        ok &= (b[0] - a[0]) * (y - a[1]) - (b[1] - a[1]) * (x - a[0]) >= 0
    return ok


def tiled(scene, shape, tile, keys, title, detail, fine, bed, glue=False, mount=None, magnet=(6, 3)):
    """The map cut into tiles that each print on their own and fit together without gaps."""
    spots, seams = layout(scene, shape, tile)
    least = {"magnets": math.ceil(44 + 2.7 * magnet[0]), "wall": 80}.get(mount, 0)
    if tile < least:
        raise PrintError(f"Those tiles are too small for {'those magnets' if mount == 'magnets' else 'hanging on screws'}. Use tiles at least {least} mm wide.")
    if len(spots) > 60:
        raise PrintError(f"That would take {len(spots)} tiles. Make the map smaller or the tiles bigger, for 60 at most.")
    if len(spots) < 2:
        raise PrintError("That fits on one tile. Make the map bigger or the tiles smaller.")
    corner, far = np.min([np.min(p, 0) for p, _ in spots], 0), np.max([np.max(p, 0) for p, _ in spots], 0)
    rough = max(far - corner) / 240                                            # tiles can reach past the map, so take heights from all of them
    ground, land = scene.ground(math.floor(corner[0] / rough), math.floor(corner[1] / rough), *(int(n) + 1 for n in (far - corner) / rough), rough)
    if land.any():
        scene.measure(ground[corners(land)])
    cell = .35 if fine else max(.5, max(scene.W, scene.D) / 460)
    play = .1 if fine else .5                                                  # trimmed off each side, so tiles slide together
    pocket = {k: [] for k in range(len(spots))}
    if keys and fine:
        for a, b, x, y, turn in seams:
            for k in (a, b):
                pocket[k].append(m3.CrossSection([KEY]).offset(.12, m3.JoinType.Miter).rotate(turn - 90).translate((x, y)))
    if glue:
        regions = [m3.CrossSection([p]).offset(-play - scene.gap, m3.JoinType.Miter) for p, _ in spots]
        scene.plant(regions, scene.wants and scene.wants[0][3])
        scene.hang(regions, scene.frame[0])
    pieces, inserts = [], []
    for n, (pts, mid) in enumerate(spots):
        lo, hi = np.min(pts, 0), np.max(pts, 0)
        i, j = math.floor(lo[0] / cell) - 1, math.floor(lo[1] / cell) - 1
        size = math.ceil(hi[0] / cell) + 1 - i, math.ceil(hi[1] / cell) + 1 - j
        shape2 = m3.CrossSection([pts]).offset(-play, m3.JoinType.Miter)
        base = m3.Manifold.extrude(shape2, scene.base)
        if fine:
            holes = [m3.Manifold.extrude(p, 3.3).translate((0, 0, -.2)) for p in pocket[n]]
            holes.append(m3.Manifold.extrude(digits(n + 1).translate(tuple(mid)), .8).translate((0, 0, -.2)))
            holes += [q.translate((*mid, 0)) for q in mounts(mount, 0, 0, magnet, min(tile, *(hi - lo)))]
            base = base - m3.Manifold.batch_boolean(holes, m3.OpType.Add)
        cutter = m3.Manifold.extrude(shape2, 1000)
        parts = [("Base", 1, as_mesh(base))]
        if glue:
            body, route = scene.carve(i, j, *size, cell, shape2, fine)
            parts += scene.layers(body, fine) if body else []
            inserts += strips(route, f" for tile {n + 1}", (0, 0))
        for name, s in ({} if glue else scene.window(i, j, *size, cell)).items():
            if s is not None:
                cut = as_solid(s) ^ cutter
                got = as_mesh(cut.simplify(.02) if fine else cut)
                if got is not None:
                    parts.append((name, SLOTS[name], got))
        pieces.append({"name": f"Tile {n + 1}", "grow": 0 if fine else .8, "label": str(n + 1), "at": (float(lo[0]), float(lo[1])),
                       "parts": [(a, b, shift(c, -lo[0], -lo[1])) for a, b, c in parts]})
    front = min(p["at"][1] for p in pieces) - 28
    pieces += inserts + flags(scene, (0, 0), fine) + frames(scene, (0, 0), *scene.frame, fine)
    if glue and (title or detail):
        w = min(bed[0] - 20, 180, max(90, scene.W))
        pieces.append(nameplate(title, detail, w, ((scene.W - w) / 2, front), 0, fine))
    elif title or detail:
        w = min(bed[0] - 20, 180, max(90, scene.W))
        pieces.append({"name": "Name plate", "at": ((scene.W - w) / 2, front), "parts": [
            ("Base", 1, plate(w, 20, 0, scene.base)), ("Lettering", 4, caption(title, detail, w, 1.5, scene.base))]})
        pieces[-1]["parts"] = [p for p in pieces[-1]["parts"] if p[2] is not None]
    if keys:
        one = m3.Manifold.extrude(m3.CrossSection([KEY]).offset(-.05, m3.JoinType.Miter), 2.8)
        across = max(1, int((min(bed[0], 200) - 20) // 12))
        many = [one.translate((5 + (k % across) * 12, 8 + (k // across) * 18, 0)) for k in range(len(seams) + 2)]
        pieces.append({"name": "Keys", "at": None, "parts": [("Keys", 1, as_mesh(m3.Manifold.batch_boolean(many, m3.OpType.Add)))]})
    return pieces, {"tiles": len(spots), "keys": len(seams) + 2 if keys else 0}


# ---------- stage profile ----------
def profile(points, photo_d, title, detail, size, height, deep, fine):
    """points: [(distance, altitude)] in meters. Printed lying down; stands on its long edge."""
    if len(points) < 2 or points[0][1] is None:
        raise PrintError("This ride has no elevation, so there's no profile to print.")
    d, a = np.array([p[0] for p in points], float), np.array([p[1] for p in points], float)
    d += np.arange(len(d)) * 1e-6
    cell = .3 if fine else .6
    nx = round(size / cell)
    at = (np.arange(nx) + .5) / nx * d[-1]
    alt = np.interp(at, d, a)
    strip = 19.0
    height = max(strip + 12, height or strip + size * .3)
    tall = height - strip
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
             ("Lettering", 4, caption(title, detail, size, 1.2, deep, center=False))]
    parts = [(n, k, trim(m) if fine else m) for n, k, m in parts if m is not None]
    return [{"name": title or "Stage profile", "parts": [p for p in parts if p[2] is not None], "at": (0, 0)}], {"hill": round(height, 1), "stands": True}


# ---------- plates and files ----------
def extent(piece):
    v = np.concatenate([p[2][0] for p in piece["parts"]])
    return v.min(0), v.max(0)


def settings(path):
    """Printer settings from a project saved in the slicer: (config, application, bed size, bed corner), or None."""
    try:
        with zipfile.ZipFile(path) as z:
            config = json.loads(z.read("Metadata/project_settings.config"))
            head = z.read("3D/3dmodel.model")[:6000].decode("utf8", "ignore")
        bed = np.array([[float(n) for n in p.split("x")] for p in config["printable_area"]])
        app = re.search(r'name="Application">([^<]+)<', head)
        if len(config.get("filament_colour", [])) < 4 or not app:
            return None
        return config, app[1], tuple(np.ptp(bed, axis=0)), tuple(bed.min(0))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return None


TOWER = 45                 # mm: kept free on each plate for the slicer's prime tower


def pack(pieces, bed, tower=TOWER):
    """Spreads pieces over as few plates as it can: [([(piece, x, y)], corner of the prime tower or None)]."""
    gap, edge, plates = 5, 5, []
    room, deep = bed[0] - 2 * edge - tower, bed[1] - 2 * edge
    for p in pieces:
        w, d = (extent(p)[1] - extent(p)[0])[:2] + p.get("grow", 0)
        if p.get("glue") and w > bed[0] - 1 and d < 40:
            raise PrintError("The title plaque is wider than your printer bed. Make the map smaller, or split it into tiles.")
        if w > bed[0] - 1 or d > bed[1] - 1:
            raise PrintError(f"{'This' if len(pieces) == 1 else p['name']} is {w:.0f} x {d:.0f} mm, which is bigger than your {bed[0]:.0f} x {bed[1]:.0f} mm printer bed. " +
                             ("Make it smaller, or split it into tiles." if len(pieces) == 1 else "Make the tiles smaller."))
        if w > room or d > deep:                                               # nearly fills the bed: gets its own plate
            side, back = w <= bed[0] - tower - 1, d <= bed[1] - tower - 1
            x = (bed[0] - tower - w) / 2 if side else (bed[0] - w) / 2
            y = (bed[1] - tower - d) / 2 if back and not side else (bed[1] - d) / 2
            plates.append({"items": [(p, x, y)], "full": True, "tower": None if not tower else (bed[0] - 38, bed[1] - 60) if side else (12, bed[1] - 38) if back else None})
            continue
        for q in plates + [None]:
            if q is None:
                q = {"items": [], "x": 0, "y": 0, "row": 0, "w": 0, "d": 0, "tower": (bed[0] - 38, bed[1] - 60) if tower else None}
                plates.append(q)
            if q.get("full"):
                continue
            x, y, row = q["x"], q["y"], q["row"]
            if x + w > room:
                x, y, row = 0, y + row + gap, 0
            if y + d <= deep:
                q["items"].append((p, x, y))
                q.update(x=x + w + gap, y=y, row=max(row, d), w=max(q["w"], x + w), d=max(q["d"], y + d))
                break
    return [(q["items"] if q.get("full") else [(p, x + edge + (room - q["w"]) / 2, y + edge + (deep - q["d"]) / 2) for p, x, y in q["items"]], q["tower"]) for q in plates]


def as_preview(pieces, info):
    """For the 3D view in the browser: a JSON header, then each part's corners and triangles."""
    body, head, lo, hi, far = [], {"parts": [], "labels": [], **info}, [], [], []
    for piece in pieces:
        if piece["at"] is None:
            continue
        a, b = extent(piece)
        x, y = piece["at"]
        z = piece.get("lift", 0)
        if piece["name"] != "Name plate" and not piece.get("glue"):
            g = piece.get("grow", 0) / 2
            lo.append(a + (x - g, y - g, 0)); hi.append(b + (x + g, y + g, 0))
        if piece.get("label"):
            head["labels"].append([piece["label"], *((a + b) / 2 + (x, y, 0))[:2].round(1).tolist(), round(float(b[2]), 1)])
        for name, slot, (v, f) in piece["parts"]:
            if piece.get("stand"):                                             # printed lying down, shown upright
                v = np.stack([v[:, 0], -v[:, 2], v[:, 1]], 1)
            far += [v.min(0) + (x, y, z), v.max(0) + (x, y, z)]
            body += [(v + (x, y, z)).astype("<f4").tobytes(), f.astype("<u4").tobytes()]
            head["parts"].append({"name": name, "slot": slot, "corners": len(v), "triangles": len(f)})
    lo, hi = np.min(lo, 0), np.max(hi, 0)
    head["from"], head["size"] = lo.round(2).tolist(), (hi - lo).round(1).tolist()
    head["whole"] = (np.max(far, 0) - np.minimum(np.min(far, 0), 0)).round(1).tolist()      # with flags, frames and a loose title plaque
    h = json.dumps(head).encode()
    h += b" " * (-len(h) % 4)
    return struct.pack("<I", len(h)) + h + b"".join(body)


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


def as_3mf(plates, name, bed, printer=None, colors=None, layer=None):
    """One file. With printer settings it's a full project with every plate; without, it's a single plate of parts."""
    esc = lambda t: str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    n = len(plates)
    cols = math.ceil(math.sqrt(n)) if math.sqrt(n) > round(math.sqrt(n)) else round(math.sqrt(n))      # how the slicer lines plates up
    corner = printer[3] if printer else (0, 0)
    file, build, config, listed, new = io.BytesIO(), [], [], [], 1
    with zipfile.ZipFile(file, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/><Default Extension="config" ContentType="application/xml"/></Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        with z.open("3D/3dmodel.model", "w", force_zip64=True) as out:
            say = lambda t: out.write(t.encode())
            say('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" xmlns:BambuStudio="http://schemas.bambulab.com/package/2021">\n'
                f'<metadata name="Application">{esc(printer[1] if printer else "immichcyclist")}</metadata>\n' + ('<metadata name="BambuStudio:3mfVersion">1</metadata>\n' if printer else "") +
                f'<metadata name="Title">{esc(name)}</metadata>\n<resources>\n')
            for k, (items, _) in enumerate(plates):
                ox, oy, mine = (k % cols) * bed[0] * 1.2 + corner[0], -(k // cols) * bed[1] * 1.2 + corner[1], []
                for piece, x, y in items:
                    low, ids = extent(piece)[0], []
                    for part, slot, (v, f) in piece["parts"]:
                        say(f'<object id="{new}" name="{esc(part)}" type="model"><mesh><vertices>\n')
                        for c in range(0, len(v), 50000):
                            say("".join('<vertex x="%.3f" y="%.3f" z="%.3f"/>\n' % tuple(p) for p in v[c:c + 50000].tolist()))
                        say("</vertices><triangles>\n")
                        for c in range(0, len(f), 50000):
                            say("".join('<triangle v1="%d" v2="%d" v3="%d"/>\n' % tuple(t) for t in f[c:c + 50000].tolist()))
                        say("</triangles></mesh></object>\n")
                        ids.append((new, part, slot))
                        new += 1
                    say(f'<object id="{new}" name="{esc(piece["name"])}" type="model"><components>' + "".join(f'<component objectid="{a}"/>' for a, _, _ in ids) + "</components></object>\n")
                    build.append(f'<item objectid="{new}" transform="1 0 0 0 1 0 0 0 1 {ox + x - low[0]:.3f} {oy + y - low[1]:.3f} 0" printable="1"/>')
                    # Which filament each part uses, in the form Orca, Bambu Studio and Snapmaker Orca read
                    config.append(f'<object id="{new}">\n<metadata key="name" value="{esc(piece["name"])}"/>\n<metadata key="extruder" value="1"/>\n' + "".join(
                        f'<part id="{a}" subtype="normal_part">\n<metadata key="name" value="{esc(b)}"/>\n<metadata key="extruder" value="{c}"/>\n</part>\n' for a, b, c in ids) + "</object>\n")
                    mine.append(new)
                    new += 1
                listed.append((k, mine))
            say("</resources>\n<build>\n" + "\n".join(build) + "\n</build>\n</model>\n")
        if printer:
            for k, mine in listed:
                config.append(f'<plate>\n<metadata key="plater_id" value="{k + 1}"/>\n<metadata key="plater_name" value=""/>\n<metadata key="locked" value="false"/>\n' + "".join(
                    f'<model_instance>\n<metadata key="object_id" value="{o}"/>\n<metadata key="instance_id" value="0"/>\n<metadata key="identify_id" value="{o * 10}"/>\n</model_instance>\n' for o in mine) + "</plate>\n")
            c = dict(printer[0])
            towers = [t for _, t in plates]
            c["enable_prime_tower"] = "1" if all(towers) else "0"
            if all(towers):
                c["wipe_tower_x"], c["wipe_tower_y"] = ([f"{corner[i] + t[i]:.1f}" for t in towers] for i in (0, 1))
            else:                                                              # the slicer expects a spot for each plate even when there's no tower
                c["wipe_tower_x"], c["wipe_tower_y"] = ((list(c.get(k) or ["15"]) * n)[:n] if isinstance(c.get(k), list) else ["15"] * n for k in ("wipe_tower_x", "wipe_tower_y"))
            c["filament_colour"] = [x.upper() for x in colors[:4]] + list(c["filament_colour"][4:]) if colors else c["filament_colour"]
            if layer:
                c["layer_height"] = layer
                changed = list(c.get("different_settings_to_system") or [""])
                changed[0] = ";".join(sorted({*filter(None, changed[0].split(";")), "layer_height"}))
                c["different_settings_to_system"] = changed
            z.writestr("Metadata/project_settings.config", json.dumps(c, indent=4))
        z.writestr("Metadata/model_settings.config", '<?xml version="1.0" encoding="UTF-8"?>\n<config>\n' + "".join(config) + "</config>\n")
    return file.getvalue()


def bundle(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
        for name, data in files:
            z.writestr(name, data)
    return out.getvalue()
