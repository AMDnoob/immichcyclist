"""What covers the land: forest, open land, towns, rock and snow, for the colors of 3D prints.

From ESA WorldCover 2021 (CC BY 4.0), a free map of the world in 10 meter squares. It's stored as big GeoTIFF files that hold
smaller and smaller copies of themselves, so only the few pieces a print needs are downloaded. They're kept on disk."""
import io, math, os, struct, threading, time, zlib
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import requests
from PIL import Image

URL = os.environ.get("LANDCOVER_URL", "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/ESA_WorldCover_10m_2021_v200_{name}_Map.tif")
CACHE = os.environ.get("CACHE_DIR", "/cache")
MOST = 260                               # files one print may touch
TREES, OPEN, TOWN, ROCK, SNOW, WATER = (10, 95), (20, 30, 40, 90), (50,), (60, 100), (70,), (0, 80)
heads, lock = {}, threading.Lock()


class CoverDown(Exception):
    """The land cover couldn't be downloaded."""


def fetch(name, start, count):
    """Part of a file, or None if there's no such file, which means open sea."""
    for last in (False, True):
        try:
            r = requests.get(URL.format(name=name), timeout=25, headers={"Range": f"bytes={start}-{start + count - 1}", "User-Agent": "immichcyclist/1.0 (self-hosted ride dashboard)"}, stream=True)
            if r.status_code == 404:
                return None
            if r.status_code == 206:
                return r.content
            r.close()                                                          # 200 would be the whole file
        except requests.RequestException:
            pass
        if last:
            raise CoverDown
        time.sleep(1)


def head(name):
    """The copies inside a file, the sharpest first: [(pixels across, pixels per block, where the blocks start, their sizes)]"""
    with lock:
        if name in heads:
            return heads[name]
    data = fetch(name, 0, 32768)
    out = []
    if data is not None:
        def part(at, n):
            return data[at:at + n] if at + n <= len(data) else fetch(name, at, n)
        if data[:4] != b"II*\0":
            raise CoverDown
        at = struct.unpack_from("<I", data, 4)[0]
        while at and len(out) < 12:
            count = struct.unpack("<H", part(at, 2))[0]
            raw, tags = part(at + 2, count * 12 + 4), {}
            for k in range(count):
                tag, kind, n = struct.unpack_from("<HHI", raw, k * 12)
                code = {3: "H", 4: "I"}.get(kind)
                if code:
                    size = n * struct.calcsize(code)
                    tags[tag] = struct.unpack(f"<{n}{code}", raw[k * 12 + 8:k * 12 + 8 + size] if size <= 4 else part(struct.unpack_from("<I", raw, k * 12 + 8)[0], size))
            if tags[259][0] not in (8, 32946) or tags.get(317, (1,))[0] != 1 or tags[258][0] != 8:
                raise CoverDown
            out.append((tags[256][0], tags[322][0], tags[324], tags[325]))
            at = struct.unpack_from("<I", raw, count * 12)[0]
    with lock:
        heads[name] = out
    return out


def block(name, across, size, k, start, count):
    path = os.path.join(CACHE, f"cover-{name}-{across}-{k}.png")
    try:
        return np.asarray(Image.open(path))
    except OSError:
        pass
    a = np.zeros((size, size), np.uint8)
    if count:
        data = fetch(name, start, count)
        try:
            a = np.frombuffer(zlib.decompress(data), np.uint8).reshape(size, size)
        except (zlib.error, ValueError, TypeError):
            raise CoverDown
    os.makedirs(CACHE, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}"
    Image.fromarray(a).save(tmp, "PNG")
    os.replace(tmp, path)
    return a


def sample(lat, lon, spacing):
    """The kind of land at each point, as WorldCover's numbers. 0: no data, which is open sea. spacing: meters between points."""
    try:
        return look_up(np.asarray(lat, float), np.asarray(lon, float), spacing)
    except (struct.error, KeyError, OSError) as e:
        print("land cover:", type(e).__name__, flush=True)
        raise CoverDown


def look_up(lat, lon, spacing):
    lon = (lon + 180) % 360 - 180
    a, b = np.floor(lat / 3).astype(int) * 3, np.floor(lon / 3).astype(int) * 3
    out, keys = np.zeros(lat.shape, np.uint8), (a + 90) * 1000 + b + 180
    some = [int(k) for k in np.unique(keys) if -60 <= k // 1000 - 90 < 84]
    if len(some) > MOST:
        raise CoverDown
    names = {k: f"{'S' if k // 1000 < 90 else 'N'}{abs(k // 1000 - 90):02d}{'W' if k % 1000 < 180 else 'E'}{abs(k % 1000 - 180):03d}" for k in some}
    with ThreadPoolExecutor(8) as pool:
        copies = dict(zip(some, pool.map(lambda k: head(names[k]), some)))
        jobs = {}
        for k in some:
            if not copies[k]:
                continue
            fits = [c for c in copies[k] if 333500 / c[0] <= spacing * 1.3] or copies[k][:1]
            across, size, starts, counts = fits[-1]
            here = np.nonzero(keys == k)
            x = np.clip(((lon[here] - (k % 1000 - 180)) / 3 * across).astype(int), 0, across - 1)
            y = np.clip(((k // 1000 - 90 + 3 - lat[here]) / 3 * across).astype(int), 0, across - 1)
            n = y // size * math.ceil(across / size) + x // size
            for q in np.unique(n).tolist():
                m = n == q
                jobs[k, q] = (names[k], across, size, q, starts[q], counts[q]), tuple(h[m] for h in here), y[m] % size, x[m] % size
        for (_, at, y, x), got in zip(jobs.values(), pool.map(lambda j: block(*j[0]), jobs.values())):
            out[at] = got[y, x]
    return out
