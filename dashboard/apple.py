"""Photos from an Apple Photos library: the folder that Photos keeps on a Mac, opened here read-only.

apple_read.py makes the list. This keeps it up to date, finds the picture and video files,
and leaves out photos that are in Immich too."""
import bisect, collections, io, json, os, re, subprocess, sys, threading, time
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from PIL import Image, ImageOps
try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:
    pass

LIBRARY = os.environ.get("APPLE_PHOTOS_DIR", "/apple")                        # empty: not used at all
KEEP = os.path.join(os.environ.get("CACHE_DIR", "/cache"), "apple")
LIST = os.path.join(KEEP, "list.json")
RAW = {".orf", ".arw", ".cr2", ".cr3", ".nef", ".raf", ".dng", ".rw2"}
AGAIN = 30 * 60                     # look for new photos at most this often
SPACE = 1500 * 1024 * 1024          # for finished pictures
try:
    HOME_ZONE = ZoneInfo(os.environ.get("HOME_ZONE", ""))                       # where the Mac is, like America/New_York
except (ZoneInfoNotFoundError, ValueError, OSError):
    HOME_ZONE = None
lock, making, filming = threading.Lock(), threading.Lock(), threading.Lock()
state = {"photos": [], "ids": {}, "read": 0, "seen": None, "problem": ""}
folders = {}                        # folder: (when it was read, {photo: [endings]})


def here():
    return bool(LIBRARY) and os.path.isfile(os.path.join(LIBRARY, "database", "Photos.sqlite"))


def used():
    """Whether this dashboard is set up for Apple Photos, even if the drive is away right now."""
    return bool(LIBRARY) and (here() or os.path.exists(LIST))


def changed():
    out = []
    for name in ("Photos.sqlite", "Photos.sqlite-wal"):
        try:
            s = os.stat(os.path.join(LIBRARY, "database", name))
            out.append([s.st_mtime, s.st_size])
        except OSError:
            out.append(None)
    return out


def take_in():
    """Reads the finished list."""
    with open(LIST, encoding="utf-8") as f:
        d = json.load(f)
    out = []
    for p in d["photos"]:
        base, ext = os.path.splitext(p["name"])
        out.append({"id": p["id"], "when": p["when"], "lat": p["lat"], "lon": p["lon"], "video": p["video"], "edited": p["edited"], "base": base.lower(), "raw": ext.lower() in RAW,
                    "camera": p["camera"].strip(), "people": [" ".join(n.split())[:60] for n in p["people"]], "w": p["w"], "h": p["h"], "size": p["size"], "from": "apple",
                    "name": p["name"], "zone": p.get("zone", 0), "favorite": p.get("favorite", False)})
    with lock:
        state.update(photos=out, ids={p["id"]: p for p in out}, read=d["made"])


def refresh():
    """Makes a new list if the library changed. The last good list stays in use until then."""
    os.makedirs(KEEP, exist_ok=True)
    if not state["read"] and os.path.exists(LIST):
        try:
            take_in()
        except (OSError, ValueError, KeyError):
            pass
    if not here():
        if state["read"]:
            state["problem"] = "Your Apple Photos library can't be reached. Its photos are listed, but may not open until its drive is connected."
        return
    now = changed()
    if state["read"] and now == state["seen"]:
        state["problem"] = ""
        return
    if not state["read"]:
        state["problem"] = "Reading your Apple Photos for the first time. Reload the page in a minute."
    try:
        done = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "apple_read.py"), LIBRARY, LIST], capture_output=True, text=True, timeout=1800)
        if done.returncode:
            raise ValueError((done.stderr.strip().splitlines() or ["no reason given"])[-1][:300])
        take_in()
        state.update(seen=now, problem="")
        print("Apple Photos:", done.stdout.strip(), flush=True)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as e:
        print("Apple Photos couldn't be read:", type(e).__name__, str(e)[:300], flush=True)
        state["problem"] = ("New Apple Photos can't be read right now, so you're seeing the last good list. " if state["read"] else "Your Apple Photos library can't be read right now. ") + "This can happen after a macOS update, or while Photos is busy."


def watch():
    """Runs in the background for as long as the dashboard does."""
    while True:
        if used():
            refresh()
        time.sleep(AGAIN if state["read"] and not state["problem"] else 300)


def photos():
    with lock:
        return state["photos"]


def find(id):
    with lock:
        return state["ids"].get(id)


# ---------- the same photo in both places ----------
CAMERA = re.compile(r"[a-z_]{2,5}_?[a-z]?\d{3,}|\d{8}_\d{6}.*|gopr\d+|g[hxl]\d{6}")      # a name a camera gives, like IMG_1234


def same(a, b):
    """Whether two photos taken at about the same moment are one: a from Apple, b from Immich."""
    apart, size = abs(a["when"] - b["when"]), sorted((a["w"], a["h"])) == sorted((b["w"], b["h"])) and a["w"] > 0
    if a["size"] > 10000 and a["size"] == b["size"]:
        return True
    if a["base"] == b["base"] and (size or apart < 1.5 or a["camera"] and a["camera"] == b["camera"].strip()):
        return True
    return size and apart < 1.0 and not (CAMERA.fullmatch(a["base"]) and CAMERA.fullmatch(b["base"]))


# ---------- cameras without GPS ----------
def home(when):
    return datetime.fromtimestamp(when, HOME_ZONE).utcoffset().total_seconds()


def on_time(own, immich, rides):
    """Corrects photos from cameras that don't know their time zone. Apple Photos takes their time as the Mac's own,
    so photos from abroad end up hours off. rides: [(start, end)], in order. Returns a list with changed copies.

    First choice: the shift that most photos of that camera from those days need to match the same photos in Immich.
    Otherwise: the time zone your phone was in, but only if that puts more of those days' photos on rides."""
    lost = [p for p in own if p["lat"] is None and p["camera"] and not p["zone"]]
    if not lost:
        return own
    starts, names = [r[0] for r in rides], {}
    for q in immich:
        names.setdefault((q["base"], q["camera"].strip()), []).append(q)
    known, shift = {}, {}
    for p in lost:
        twins = [q for q in names.get((p["base"], p["camera"]), []) if abs(q["when"] - p["when"]) < 14.1 * 3600]
        if twins:
            q = min(twins, key=lambda q: abs(q["size"] - p["size"]))
            shift[p["id"]] = q["when"] - p["when"]
            known.setdefault(p["camera"], []).append((p["when"], shift[p["id"]]))
    for v in known.values():
        v.sort()
    phones = sorted((p["when"], p["zone"]) for p in own if p["lat"] is not None and p["zone"] and not p["video"])
    times, maybe = [p[0] for p in phones], collections.defaultdict(list)
    for p in lost:
        if p["id"] in shift:
            continue
        near = known.get(p["camera"], [])
        close = near[bisect.bisect_left(near, (p["when"] - 2 * 86400,)):bisect.bisect_right(near, (p["when"] + 2 * 86400,))]
        if close:                                                              # most of them agree; a few pairs are never the same photo
            shift[p["id"]] = 60 * collections.Counter(round(n[1] / 60) for n in close).most_common(1)[0][0]
        elif HOME_ZONE and phones:
            wall = p["when"] + home(p["when"])                                 # what the camera's clock said
            some = phones[bisect.bisect_left(times, wall - 26 * 3600):bisect.bisect_right(times, wall + 24 * 3600)]
            best = min(some, key=lambda n: abs(n[0] + n[1] - wall), default=None)
            if best and abs(best[0] + best[1] - wall) < 12 * 3600:
                s = wall - best[1] - p["when"]
                if s:
                    maybe[(p["camera"], s, int(p["when"] // (14 * 86400)))].append(p)

    def riding(when):
        k = bisect.bisect_right(starts, when)
        return any(when <= r[1] for r in rides[max(0, k - 4):k])
    for (_, s, _), group in maybe.items():
        if sum(riding(p["when"] + s) for p in group) > sum(riding(p["when"]) for p in group):
            shift.update({p["id"]: s for p in group})
    return [dict(p, when=p["when"] + shift[p["id"]], zone=(home(p["when"]) if HOME_ZONE else 0) - shift[p["id"]], moved=True) if abs(shift.get(p["id"], 0)) > 60 else p for p in own]


def merge(immich, own):
    """Everything from Immich, plus what's only in Apple Photos. Names of people Immich doesn't know are kept."""
    if not own:
        return immich
    if not immich:
        return own
    names, sizes, times = {}, {}, sorted(immich, key=lambda p: p["when"])
    whens = [p["when"] for p in times]
    for p in immich:
        names.setdefault((p["video"], p["base"]), []).append(p)
        if p["size"] > 10000:
            sizes.setdefault((p["video"], p["size"]), []).append(p)
    out, extra = [], {}
    for a in own:
        k = bisect.bisect_left(whens, a["when"] - 1.5)
        near = []
        while k < len(times) and whens[k] <= a["when"] + 1.5:
            near.append(times[k]); k += 1
        # a clock or time zone can be read differently, so names and sizes count up to 14 hours apart
        far = [p for p in names.get((a["video"], a["base"]), []) + sizes.get((a["video"], a["size"]), []) if abs(p["when"] - a["when"]) < 14.1 * 3600]
        twin = next((p for p in near + far if p["video"] == a["video"] and same(a, p)), None)
        if not twin:
            out.append(a)
        elif a["people"] and not twin["people"]:
            extra[twin["id"]] = a["people"]
    return sorted([dict(p, people=extra[p["id"]]) if p["id"] in extra else p for p in immich] + out, key=lambda p: p["when"])


# ---------- files ----------
def endings(sub, id):
    """The endings of a photo's files in a folder of the library, like _1_105_c.jpeg."""
    with lock:
        at, names = folders.get(sub, (0, {}))
    if time.time() - at > 600 or id not in names and time.time() - at > 20:
        names = {}
        try:
            for n in os.listdir(os.path.join(LIBRARY, sub)):
                names.setdefault(n[:36].lower(), []).append(n[36:])
        except OSError:
            pass
        with lock:
            folders[sub] = (time.time(), names)
    return names.get(id, [])


def files(id, wanted):
    """Paths for the first kinds of file that exist. wanted: [(folder, pattern for the ending)]"""
    d, out = id[0].upper(), []
    for folder, pattern in wanted:
        for end in sorted(endings(f"{folder}/{d}", id)):
            if re.fullmatch(pattern, end, re.I):
                out.append(os.path.join(LIBRARY, folder, d, id.upper() + end))
    return out


EDITED = ("resources/renders", r"_1_201_a\.\w+")
ORIGINAL = ("originals", r"\.(heic|heif|jpe?g|png|webp|tiff?|gif)")
READY = [("resources/derivatives", r"_1_10[0-3]_\w\.jpe?g"), ("resources/derivatives", r"_1_10[4-9]_\w\.jpe?g"), ("resources/derivatives/masters", r"_4_5005_c\.jpe?g")]
SMALL = [("resources/derivatives/masters", r"_4_5005_c\.jpe?g")] + READY[1::-1]


def picture(id, small=False):
    """A JPEG of a photo, or of a video's first moment. None if there's no file for it."""
    p = find(id)
    if not p:
        return None
    if small:
        for path in files(id, SMALL):
            try:
                with open(path, "rb") as f:
                    return f.read()
            except OSError:
                pass
        return None
    done = os.path.join(KEEP, id + ".jpg")
    stamp = str(p["edited"]) + "\n"
    try:
        with open(done, "rb") as f, open(done + ".at") as g:
            if g.read() == stamp:
                return f.read()
    except OSError:
        pass
    own = files(id, [EDITED])                                                  # with your edits, if you made any
    edits = any(e.lower().endswith(".aae") and e != "_5.aae" for e in endings(f"originals/{id[0].upper()}", id))
    wanted = READY if p["video"] else [EDITED] if own else READY if edits else [ORIGINAL] + READY
    for path in files(id, wanted):
        try:
            with making:                                                       # one at a time: a full-size photo needs a lot of memory
                with Image.open(path) as im:
                    im.draft("RGB", (2880, 2880))
                    im = ImageOps.exif_transpose(im).convert("RGB")
                im.thumbnail((1440, 1440), Image.LANCZOS)
            out = io.BytesIO()
            im.save(out, "JPEG", quality=85)
        except (OSError, ValueError, Image.DecompressionBombError):
            continue
        try:
            os.makedirs(KEEP, exist_ok=True)
            with open(done, "wb") as f:
                f.write(out.getvalue())
            with open(done + ".at", "w") as f:
                f.write(stamp)
            tidy()
        except OSError:
            pass
        return out.getvalue()
    return None


def movie(id):
    """The path of a video, with your edits if you made any. None if only iCloud has it."""
    return next(iter(files(id, [("resources/renders", r"_2_0_a\.\w+"), ("originals", r"\.(mov|mp4|m4v|avi)")])), None)


def plain_movie(id):
    """The video in a format every browser plays. Made the first time it's asked for, which takes a while."""
    source, done = movie(id), os.path.join(KEEP, id + ".mp4")
    if os.path.exists(done) or not source:
        return done if source else None
    import imageio_ffmpeg
    with filming:
        if not os.path.exists(done):
            size = "scale='if(gt(iw,ih),min(1280,iw),-2)':'if(gt(iw,ih),-2,min(1280,ih))',scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p"
            made = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-nostdin", "-y", "-i", source, "-map", "0:v:0", "-map", "0:a:0?", "-vf", size, "-c:v", "libx264", "-preset", "veryfast",
                                   "-crf", "24", "-c:a", "aac", "-ac", "2", "-movflags", "+faststart", "-f", "mp4", done + ".new"], capture_output=True, timeout=1200)
            if made.returncode:
                return None
            os.replace(done + ".new", done)
            tidy()
    return done


tidied = [0.0]


def tidy():
    """Removes the oldest finished pictures when they take up too much space."""
    if time.time() - tidied[0] < 600:
        return
    tidied[0] = time.time()
    kept = []
    for f in os.scandir(KEEP):
        if f.name.endswith((".jpg", ".mp4")) and time.time() - f.stat().st_mtime > 3600:
            s = f.stat()
            kept.append((s.st_mtime, s.st_size, f.path))
    total = sum(k[1] for k in kept)
    for _, size, path in sorted(kept):
        if total <= SPACE:
            break
        os.remove(path)
        total -= size
