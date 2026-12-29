"""Adds locations from Strava rides to Immich photos that have none.

  python main.py preview   look only: writes report.csv and changes nothing
  python main.py apply     add the locations (only after a preview)
  python main.py prepare   get ride details, routes and stats for the ride dashboard
  python main.py serve     keep running: gets new rides every 15 minutes, or when you ask
                           for them in the dashboard. Adds locations to photos when there's
                           a new ride and every 6 hours (only once "apply" has been run).
                           Slowly downloads the full route and the stats (power, heart rate
                           and so on) of every ride for the dashboard. Does the same for
                           friends who connected their Strava in the dashboard, each in
                           their own folder in state/riders

Where a location comes from, in this order:
  strava  your position on the Strava ride at the moment the photo was taken
  gpx     the same, from any .gpx file you put in strava-sync/state/gpx
  phone   your own phone's photos taken just before and after

A photo that already has a location is never changed.

Optional settings go in state/settings.json:
  {"phones": ["iPhone 17 Pro"],
   "clocks": [["E-M5MarkIII", "2025-11-28", "2026-02-01", 30]]}
phones: your own phones, whose photos can place other photos taken around the same time.
clocks: cameras whose clock was off: model, from, to, seconds to add.
"""
import bisect, contextvars, csv, glob, gzip, hmac, http.server, json, math, os, re, secrets, shutil, sys, threading, time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
import requests

STATE = os.environ.get("STATE_DIR", "/state")
USERS = os.environ.get("USERS_FILE", "/config/users.json")
STRAVA = os.environ.get("STRAVA_URL", "https://www.strava.com")
EVERY = 6 * 3600     # photos
SOON = 930           # rides. Strava counts requests in 15-minute blocks
PORT = int(os.environ.get("SYNC_PORT", "3035"))
MAX_GAP_S = 600      # skip a photo if the GPS recording has a longer hole around it...
MAX_GAP_KM = 0.5     # ...unless you had barely moved in between
VERSION = 2
PHONE_NEAR_S = 300       # one phone photo this close in time is enough
PHONE_BETWEEN_S = 3600   # or one before and one after within this time...
PHONE_BETWEEN_KM = 0.5   # ...if you had stayed in one place


base = contextvars.ContextVar("base", default=STATE)      # whose folder: yours, or a friend's
tokens_lock = threading.Lock()


def path(name):
    return os.path.join(base.get(), name)


def room(name):
    """Makes the folder for a file. A friend who disconnected gets nothing written anymore."""
    if base.get() != STATE and not os.path.exists(path("tokens.json")):
        raise SystemExit("This rider disconnected.")
    os.makedirs(os.path.dirname(path(name)), exist_ok=True)


def load(name, default):
    try:
        with open(path(name)) as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return default


def save(name, data):
    if name != "tokens.json":
        room(name)
    tmp = path(name) + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path(name))


def utc(s):
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def km(a, b):
    p = math.radians((a[0] + b[0]) / 2)
    dlon = (a[1] - b[1] + 180) % 360 - 180
    return 111.2 * math.hypot(a[0] - b[0], dlon * math.cos(p))


class Refused(SystemExit):
    """Strava no longer accepts the sign-in: it was withdrawn, or the password changed."""


class Strava:
    def __init__(self, cfg, i, user, patient=True):
        self.patient = patient                              # whether to wait when Strava's limit is reached
        with tokens_lock:
            tokens = load("tokens.json", {})
            if base.get() != STATE and not tokens:
                raise SystemExit("This rider disconnected.")
            r = requests.post(f"{STRAVA}/oauth/token", timeout=30, data={
                "client_id": cfg["strava_client_id"], "client_secret": cfg["strava_client_secret"],
                "refresh_token": tokens.get(str(i), user["strava_refresh_token"]), "grant_type": "refresh_token"})
            if r.status_code in (400, 401):
                raise Refused("Strava needs you to connect again. Open Settings and choose Connect Strava.")
            if r.status_code != 200:
                raise SystemExit(f"Strava didn't answer as expected (error {r.status_code}). It'll try again by itself.")
            tokens[str(i)] = r.json()["refresh_token"]      # Strava can replace this at any time
            save("tokens.json", tokens)
        self.h = {"Authorization": "Bearer " + r.json()["access_token"]}
        self.used, self.cap = [0, 0], [100, 1000]

    def get(self, url, **params):
        while True:
            r = requests.get(f"{STRAVA}/api/v3{url}", headers=self.h, params=params, timeout=60)
            self.used = [int(x) for x in r.headers.get("X-ReadRateLimit-Usage", "0,0").split(",")]
            self.cap = [int(x) for x in r.headers.get("X-ReadRateLimit-Limit", "100,1000").split(",")]
            if r.status_code != 429:
                break
            if not self.patient:
                raise SystemExit("Strava's limit is reached for now. The rest comes by itself.")
            if self.used[1] >= self.cap[1]:
                raise SystemExit("Strava's daily limit is reached. Run this again tomorrow; it continues where it stopped.")
            wait = 900 - time.time() % 900 + 5
            print(f"  Strava's 15-minute limit is reached. Waiting {wait / 60:.0f} min...")
            time.sleep(float(os.environ.get("TEST_WAIT", wait)))
        if r.status_code == 404:
            return None
        if r.status_code in (401, 403):
            raise SystemExit("Strava says this token can't read your activities. It needs the activity:read_all permission.")
        r.raise_for_status()
        return r.json()

    def rides(self, i):
        """Every activity with GPS. Full list the first time, the last 60 days after that."""
        name = f"activities-{i}.json"
        known = load(name, {})
        params, page = {"per_page": 200}, 1
        if known and all("dist" in a and "who" in a and "hr" in a for a in known.values()):
            params["after"] = int(time.time() - 60 * 86400)
        while True:
            batch = self.get("/athlete/activities", page=page, **params) or []
            for a in batch:
                if a.get("start_latlng"):
                    known[str(a["id"])] = {"id": a["id"], "name": a["name"], "type": a.get("sport_type") or a.get("type"),
                                           "start": utc(a["start_date"]), "end": utc(a["start_date"]) + a["elapsed_time"],
                                           "local": a.get("start_date_local"), "dist": a.get("distance") or 0,
                                           "climb": a.get("total_elevation_gain") or 0, "moving": a.get("moving_time") or 0,
                                           "line": (a.get("map") or {}).get("summary_polyline") or "",
                                           "who": a.get("visibility") or ("only_me" if a.get("private") else None),      # who can see it on Strava
                                           "watts": a.get("average_watts"), "np": a.get("weighted_average_watts"), "wmax": a.get("max_watts"),
                                           "meter": bool(a.get("device_watts")), "kj": a.get("kilojoules"),             # meter: measured, not estimated by Strava
                                           "hr": a.get("average_heartrate"), "hrmax": a.get("max_heartrate"),
                                           "cad": a.get("average_cadence"), "temp": a.get("average_temp"), "vmax": a.get("max_speed")}
            if len(batch) < 200:
                break
            page += 1
        for a in known.values():
            a.setdefault("dist", 0)
            a.setdefault("who", "only_me")                                     # gone from Strava: treat as private
            a.setdefault("hr", None)
        save(name, known)
        return sorted(known.values(), key=lambda a: a["start"])

    def track(self, a, full=False):
        """The route: seconds, positions and altitude. full=True insists on having altitude."""
        t = load_track(a["id"])
        if t is None or (full and "a" not in t):
            s = self.get(f"/activities/{a['id']}/streams", keys="time,latlng,altitude", key_by_type="true") or {}
            ok = "time" in s and "latlng" in s
            t = {"t": s["time"]["data"] if ok else [], "p": [[round(x, 5) for x in p] for p in s["latlng"]["data"]] if ok else [],
                 "a": s["altitude"]["data"] if ok and "altitude" in s else []}
            save_track(a["id"], t)
        return t


    def stats(self, a):
        """Speed, power, heart rate, cadence and temperature through the ride. Saved even when empty, so it isn't asked for again."""
        s = self.get(f"/activities/{a['id']}/streams", keys="time," + ",".join(STREAMS.values()), key_by_type="true") or {}
        t = (s.get("time") or {}).get("data") or []
        out = {"t": t}
        for k, name in STREAMS.items():
            v = (s.get(name) or {}).get("data") or []
            if t and len(v) == len(t) and any(x is not None for x in v):
                out[k] = v
        pack(f"stats/{a['id']}.json.gz", out)


STREAMS = {"v": "velocity_smooth", "w": "watts", "h": "heartrate", "c": "cadence", "m": "temp"}


def pack(name, data):
    room(name)
    tmp = path(name) + ".tmp"
    with gzip.open(tmp, "wt") as f:
        json.dump(data, f)
    os.replace(tmp, path(name))


def load_track(id):
    try:
        with gzip.open(path(f"tracks/{id}.json.gz"), "rt") as f:
            return json.load(f)
    except (OSError, ValueError, EOFError):
        return load(f"tracks/{id}.json", None)


def save_track(id, t):
    room("tracks/x")
    tmp = path(f"tracks/{id}.tmp")
    with gzip.open(tmp, "wt") as f:
        json.dump(t, f)
    os.replace(tmp, path(f"tracks/{id}.json.gz"))
    if os.path.exists(path(f"tracks/{id}.json")):
        os.remove(path(f"tracks/{id}.json"))      # the older, larger copy of the same route


class Immich:
    def __init__(self, cfg, user):
        self.url = (os.environ.get("IMMICH_URL") or cfg["immich_url"]).rstrip("/") + "/api"
        self.h = {"x-api-key": user["immich_api_key"], "Accept": "application/json"}
        r = requests.get(self.url + "/users/me", headers=self.h, timeout=30)
        if r.status_code != 200:
            raise SystemExit(f"Immich refused the saved API key (error {r.status_code}).")
        self.me = r.json().get("id")

    def photos(self):
        page, out = 1, []
        while page:
            r = requests.post(self.url + "/search/metadata", headers=self.h, timeout=120,
                              json={"withExif": True, "size": 1000, "page": page})
            r.raise_for_status()
            a = r.json()["assets"]
            for x in a["items"]:
                if "exifInfo" not in x:
                    raise SystemExit("Immich didn't say which photos have locations, so nothing was changed.")
                out.append(x)
            page = int(a["nextPage"]) if a.get("nextPage") else None
        return out

    def asset(self, id):
        r = requests.get(f"{self.url}/assets/{id}", headers=self.h, timeout=30)
        return r.json() if r.status_code == 200 else None

    def locate(self, id, lat, lon):
        requests.put(f"{self.url}/assets/{id}", headers=self.h, timeout=60,
                     json={"latitude": lat, "longitude": lon}).raise_for_status()


class NoImmich:
    """For a dashboard that only uses Apple Photos: there are no photos to add locations to."""
    me = "local"

    def photos(self):
        return []


def library(cfg, user):
    return Immich(cfg, user) if user.get("immich_api_key") else NoImmich()


def position(track, s):
    """Where you were s seconds into the ride, or None if the recording can't say."""
    t, p = track["t"], track["p"]
    if not t or s < t[0] - 60 or s > t[-1] + 60:
        return None
    i = bisect.bisect_left(t, s)
    if i == 0 or i == len(t):
        return p[min(i, len(t) - 1)]
    a, b = i - 1, i
    if t[b] - t[a] > MAX_GAP_S and km(p[a], p[b]) > MAX_GAP_KM:
        return None
    f = (s - t[a]) / ((t[b] - t[a]) or 1)
    return [p[a][0] + f * (p[b][0] - p[a][0]), p[a][1] + f * (p[b][1] - p[a][1])]


def gpx_rides():
    """Rides from .gpx files, for anything that isn't on Strava. Points without a real GPS fix are dropped."""
    out = []
    for f in sorted(glob.glob(path("gpx/*.[gG][pP][xX]"))):
        if os.path.basename(f).startswith("._"):
            continue
        t, p = [], []
        try:
            for _, el in ET.iterparse(f):
                if el.tag.rsplit("}", 1)[-1] != "trkpt":
                    continue
                when = next((c.text for c in el if c.tag.rsplit("}", 1)[-1] == "time"), None)
                la, lo = float(el.get("lat")), float(el.get("lon"))
                if when and (abs(la) > 0.001 or abs(lo) > 0.001):
                    ts = utc(when.strip())
                    if not t or ts > t[-1]:
                        t.append(ts); p.append([la, lo])
                el.clear()
        except (ET.ParseError, ValueError, TypeError) as e:
            print(f"  Skipped {os.path.basename(f)}: it can't be read ({e})")
            continue
        if len(t) > 1:
            out.append({"id": f, "name": os.path.basename(f), "start": t[0], "end": t[-1], "track": {"t": [x - t[0] for x in t], "p": p}})
        else:
            print(f"  Skipped {os.path.basename(f)}: it has no usable times and positions")
    return sorted(out, key=lambda a: a["start"])


def find_ride(rides, starts, when, track):
    """Returns (was there a ride at that moment, the ride, your position on it)."""
    k, seen = bisect.bisect_right(starts, when), None
    for r in reversed(rides[max(0, k - 4):k]):
        if when <= r["end"]:
            seen = seen or r
            pos = position(track(r), when - r["start"])
            if pos:
                return True, r, pos
    return bool(seen), seen, None


def from_phone(phones, when):
    best = None
    for name, (t, p) in phones.items():
        i = bisect.bisect_left(t, when)
        lo = (when - t[i - 1], p[i - 1]) if i else (1e12, None)
        hi = (t[i] - when, p[i]) if i < len(t) else (1e12, None)
        near = min(lo, hi, key=lambda x: x[0])
        if max(lo[0], hi[0]) <= PHONE_BETWEEN_S and km(lo[1], hi[1]) <= PHONE_BETWEEN_KM or near[0] <= PHONE_NEAR_S:
            if best is None or near[0] < best[0]:
                best = (near[0], near[1], name)
    return best


SETTINGS = load("settings.json", {})
PHONES, CLOCKS = SETTINGS.get("phones", []), SETTINGS.get("clocks", [])


def taken(x):
    when = utc(x["fileCreatedAt"])
    for model, a, b, add in CLOCKS:
        if camera(x) == model and utc(a) <= when < utc(b):
            return when + add
    return when


def camera(x):
    e = x.get("exifInfo") or {}
    return e.get("model") or "unknown camera"


def log(row):
    new = not os.path.exists(path("changes.csv"))
    with open(path("changes.csv"), "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["when", "why", "photo id", "file", "old lat", "old lon", "new lat", "new lon"])
        w.writerow([datetime.now().isoformat(timespec="seconds")] + row)


def note_for_dashboard(im, rides, everything):
    """Notes for the ride dashboard: whose rides these are, camera clocks, and which rides have photos."""
    starts, has = [r["start"] for r in rides], {}
    for x in everything:
        if x.get("visibility") == "hidden":
            continue
        when = taken(x)
        k = bisect.bisect_right(starts, when)
        for r in reversed(rides[max(0, k - 4):k]):
            if when <= r["end"]:
                has[r["id"]] = has.get(r["id"], 0) + 1
                break
    save("dashboard.json", {"owner": im.me, "clocks": [[m, utc(a), utc(b), add] for m, a, b, add in CLOCKS],
                            "with_photos": [r["id"] for r in reversed(rides) if r["id"] in has]})


def new_rides(friend=False):
    """Asks Strava for new and renamed rides. Returns the ids of the new ones, latest first."""
    cfg = settings()
    before = set(load("activities-0.json", {}))
    rides = Strava(cfg, 0, {"strava_refresh_token": ""} if friend else cfg["users"][0], patient=not friend).rides(0)
    return [str(r["id"]) for r in reversed(rides) if str(r["id"]) not in before]


asked = threading.Event()


RIDER = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def settings():
    with open(USERS) as f:
        return json.load(f)


def join(rider, code):
    """Finishes connecting Strava for a friend, or again for the owner. Returns a word for what went wrong, or None."""
    cfg = settings()
    r = requests.post(f"{STRAVA}/oauth/token", timeout=30, data={"client_id": cfg["strava_client_id"], "client_secret": cfg["strava_client_secret"], "code": code, "grant_type": "authorization_code"})
    if r.status_code == 403:
        return "full"
    if r.status_code != 200:
        return "refused"
    d, h = r.json(), {"Authorization": "Bearer " + r.json()["access_token"]}
    if rider == "owner":
        known = load("activities-0.json", {})
        if known:                                          # it has to be the same Strava account as before
            last = max(known.values(), key=lambda a: a["start"])
            if requests.get(f"{STRAVA}/api/v3/activities/{last['id']}", headers=h, timeout=30).status_code != 200:
                return "different"
        with tokens_lock:
            tokens = load("tokens.json", {})
            tokens["0"] = d["refresh_token"]
            save("tokens.json", tokens)
        asked.set()
        return None
    athlete = (d.get("athlete") or {}).get("id")
    there = os.path.join(STATE, "riders", rider)
    base.set(there)
    with tokens_lock:
        if load("tokens.json", {}).get("athlete") not in (None, athlete):
            shutil.rmtree(there, ignore_errors=True)       # another Strava account: the old rides aren't theirs
        os.makedirs(there, mode=0o700, exist_ok=True)
        save("tokens.json", {"0": d["refresh_token"], "athlete": athlete})
        save("dashboard.json", {"owner": rider, "clocks": [], "with_photos": []})
    asked.set()
    return None


def leave(rider):
    """Ends a friend's connection at Strava, and deletes everything that came from it."""
    there = os.path.join(STATE, "riders", rider)
    base.set(there)
    if not os.path.exists(path("tokens.json")):
        return
    try:
        st = Strava(settings(), 0, {"strava_refresh_token": ""}, patient=False)
        requests.post(f"{STRAVA}/oauth/deauthorize", headers=st.h, timeout=30)
    except (SystemExit, requests.RequestException, ValueError, KeyError):
        pass                                               # already ended there, or Strava can't be reached: delete it here anyway
    with tokens_lock:
        for _ in range(3):
            shutil.rmtree(there, ignore_errors=True)
            if not os.path.exists(there):
                break
            time.sleep(1)


class Ask(http.server.BaseHTTPRequestHandler):
    """What the dashboard can ask for: a check now, and connecting or disconnecting a friend.
    Only containers in the same setup can reach it, and only the dashboard can read the key."""
    timeout = 60

    def do_POST(self):
        code, out = 404, {}
        try:
            size = int(self.headers.get("Content-Length") or 0)
            want = json.loads(self.rfile.read(size) or b"{}") if 0 <= size < 5000 else {}
            if not hmac.compare_digest(self.headers.get("X-Key", "").encode(), KEY[0].encode()):
                code = 403
            elif self.path == "/check":
                asked.set()
                code = 200
            elif self.path == "/hold":                     # photos are being copied to Immich: no locations until their times are checked
                if want["on"]:
                    open(path("HOLD"), "w").close()
                elif os.path.exists(path("HOLD")):
                    os.remove(path("HOLD"))
                    asked.set()
                code = 200
            elif self.path == "/join" and (want["rider"] == "owner" or RIDER.fullmatch(want["rider"])):
                why = join(want["rider"], str(want["code"]))
                code, out = (400, {"why": why}) if why else (200, {})
            elif self.path == "/leave" and RIDER.fullmatch(want["rider"]):
                leave(want["rider"])
                code = 200
        except (requests.RequestException, OSError) as e:
            print("Problem:", type(e).__name__, flush=True)
            code, out = 502, {"why": "down"}
        except (ValueError, KeyError, TypeError):
            code = 400
        body = json.dumps(out).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


KEY = [""]


def listen():
    try:
        KEY[0] = secrets.token_urlsafe(32)
        save("key.json", KEY[0])
        os.chmod(path("key.json"), 0o600)
        save("strava.json", {"client": str(settings()["strava_client_id"])})        # the app's public number, for the Connect button
        http.server.ThreadingHTTPServer(("", PORT), Ask).serve_forever()
    except (OSError, ValueError, KeyError) as e:
        print("Check now won't work:", type(e).__name__, e, flush=True)


turn = [0]


def friends_rides():
    """New rides, routes and stats for each friend. They share Strava's limit with you, so they get a smaller part of it."""
    home = os.path.join(STATE, "riders")
    try:
        names = sorted(n for n in os.listdir(home) if RIDER.fullmatch(n) and os.path.exists(os.path.join(home, n, "tokens.json")))
    except OSError:
        return
    turn[0] += 1
    for name in names[turn[0] % len(names):] + names[:turn[0] % len(names)] if names else []:       # somebody else goes first each time
        mark = base.set(os.path.join(home, name))
        try:
            status = load("status.json", {})
            try:
                fresh = new_rides(friend=True)
                if fresh:
                    save("status.json", {"at": time.time(), "new": fresh[:50], "problem": "", "left": len(fresh)})
                left = fill_routes(share=0.6, soon=fresh, friend=True)
                status = {"at": time.time(), "new": fresh[:50], "problem": "", "left": left}
            except Refused as e:
                since = status.get("refused") or time.time()
                if time.time() - since > 48 * 3600:        # they ended it at Strava, so what came from there goes too
                    leave(name)
                    continue
                status = {"at": time.time(), "new": [], "problem": str(e), "refused": since}
            except SystemExit as e:
                status = {"at": time.time(), "new": [], "problem": "", "left": status.get("left", 0), "note": str(e)}
            save("status.json", status)
        except (SystemExit, Exception) as e:
            print("Problem with a friend's rides:", type(e).__name__, "- trying again later", flush=True)
        finally:
            base.reset(mark)


def fill_routes(only_photos=False, share=0.8, soon=(), friend=False):
    """Downloads full routes and stats: rides with photos first, then the newest. Leaves part of Strava's limit unused."""
    with open(USERS) as f:
        cfg = json.load(f)
    known = load("activities-0.json", {})
    first = list(dict.fromkeys([*soon, *(str(i) for i in load("dashboard.json", {}).get("with_photos", []))]))
    order = first + ([] if only_photos else sorted((k for k in known if k not in set(first)), key=lambda k: -known[k]["start"]))
    todo = [k for k in order if k in known and not os.path.exists(path(f"tracks/{k}.json.gz"))]
    extra = [k for k in order if k in known and any(known[k].get(x) for x in ("watts", "hr", "cad")) and not os.path.exists(path(f"stats/{k}.json.gz"))]
    if not todo and not extra:
        return 0
    st, got, more = Strava(cfg, 0, {"strava_refresh_token": ""} if friend else cfg["users"][0], patient=not friend), 0, 0
    full = lambda: st.used[0] >= st.cap[0] * share or st.used[1] >= st.cap[1] * share
    for k in todo:
        if full():
            break
        st.track(known[k], full=True)
        got += 1
    for k in extra:
        if full():
            break
        st.stats(known[k])
        more += 1
    if todo:
        print(f"Routes for the dashboard: {got} downloaded, {len(todo) - got} to go", flush=True)
    if extra:
        print(f"Ride stats for the dashboard: {more} downloaded, {len(extra) - more} to go", flush=True)
    return len(todo) - got + len(extra) - more


def prepare():
    with open(USERS) as f:
        cfg = json.load(f)
    im = library(cfg, cfg["users"][0])
    st = Strava(cfg, 0, cfg["users"][0])
    rides = st.rides(0)
    note_for_dashboard(im, rides, im.photos())
    n = len(load("dashboard.json", {})["with_photos"])
    print(f"{len(rides)} activities" + (f", {n} with photos" if not isinstance(im, NoImmich) else ""))
    left = fill_routes(only_photos=not isinstance(im, NoImmich), share=0.95)
    if left:
        print(f"Strava's 15-minute limit was reached. The last {left} downloads will happen by themselves.")


def run(apply):
    with open(USERS) as f:
        cfg = json.load(f)
    rows, summary = [], []
    for i, user in enumerate(cfg["users"]):
        im = library(cfg, user)
        everything = im.photos()
        photos = [x for x in everything if (x["exifInfo"] or {}).get("latitude") is None]
        if isinstance(im, NoImmich):
            rides = Strava(cfg, i, user).rides(i)
            if i == 0:
                note_for_dashboard(im, rides, [])
            print(f"{user['name']}: {len(rides)} rides. No Immich, so there are no locations to add.")
            continue
        print(f"{user['name']}: {len(everything)} items in Immich, {len(photos)} without a location")
        phones = {}
        for x in sorted(everything, key=lambda x: x["fileCreatedAt"]):
            e = x["exifInfo"] or {}
            if e.get("latitude") is not None and e.get("model") in PHONES:
                t, p = phones.setdefault(e["model"], ([], []))
                t.append(utc(x["fileCreatedAt"])); p.append([e["latitude"], e["longitude"]])
        st = Strava(cfg, i, user)
        rides, files = st.rides(i), gpx_rides()
        if i == 0:
            note_for_dashboard(im, rides, everything)
        print(f"  {len(rides)} Strava activities with GPS, {len(files)} GPX files")
        starts, fstarts = [r["start"] for r in rides], [r["start"] for r in files]
        tally, source, done = {}, {"strava": 0, "gpx": 0, "phone": 0}, 0
        for x in sorted(photos, key=lambda x: x["fileCreatedAt"]):
            when = taken(x)
            c = tally.setdefault((camera(x), x["fileCreatedAt"][:7]), [0, 0])
            c[0] += 1
            why, detail = "strava", ""
            _, ride, pos = find_ride(rides, starts, when, st.track)
            if not pos:
                why = "gpx"
                _, ride, pos = find_ride(files, fstarts, when, lambda r: r["track"])
            if pos:
                detail = ride["name"]
            else:
                near = from_phone(phones, when)
                if not near:
                    continue
                why, pos, detail = "phone", near[1], f"{near[2]} photo {near[0] / 60:.0f} min away"
            c[1] += 1
            source[why] += 1
            rows.append([x["originalFileName"], camera(x), x.get("localDateTime", "")[:19], x["fileCreatedAt"], why, detail,
                         round(pos[0], 6), round(pos[1], 6), x["id"]])
            if apply:
                now = im.asset(x["id"])                      # look again right before writing
                if now and (now.get("exifInfo") or {}).get("latitude") is None:
                    im.locate(x["id"], pos[0], pos[1])
                    log([why, x["id"], x["originalFileName"], "", "", pos[0], pos[1]])
                    done += 1
                    if done % 250 == 0:
                        print(f"  {done} added")
        print(f"  {'Added' if apply else 'Would add'} a location to {done if apply else sum(source.values())} of them "
              f"(Strava {source['strava']}, GPX {source['gpx']}, phone {source['phone']})")
        for (cam, month), c in sorted(tally.items(), key=lambda kv: (kv[0][1], kv[0][0])):
            summary.append({"camera": cam, "month": month, "without location": c[0], "located": c[1]})
            print(f"    {month}  {cam:<22} {c[0]:>5} without, {c[1]:>5} matched")
    if not apply:
        with open(path("report.csv"), "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["file", "camera", "photo time (local)", "photo time (UTC)", "source", "ride or phone photo", "lat", "lon", "photo id"])
            w.writerows(rows)
        save("summary.json", {"version": VERSION, "rows": summary})
        print("Nothing was changed. The full list is in report.csv in the state folder")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "preview"
    os.makedirs(path("gpx"), exist_ok=True)
    if mode == "serve":
        try:                              # adding locations to Immich needs approval first; without Immich, nothing gets changed
            with open(USERS) as f:
                approved = not any(u.get("immich_api_key") for u in json.load(f)["users"])
        except (OSError, ValueError, KeyError):
            approved = False
        print("Waiting for approval." if not approved and not os.path.exists(path("APPROVED")) else "Started.", flush=True)
        threading.Thread(target=listen, daemon=True).start()
        last = 0
        while True:
            asked.clear()
            fresh, problem, left = [], "", 0
            try:
                ready = approved or os.path.exists(path("APPROVED"))
                if os.path.exists(path("dashboard.json")):
                    fresh = new_rides()
                    if fresh:
                        print(f"New from Strava: {len(fresh)}", flush=True)
                        fill_routes(soon=fresh)
                        save("status.json", {"at": time.time(), "new": fresh, "problem": ""})    # show them before the photos are done
                if ready and not os.path.exists(path("HOLD")) and (fresh or time.time() - last > EVERY):
                    last = time.time()
                    run(True)
            except (SystemExit, Exception) as e:
                print("Problem:", e, "- trying again later", flush=True)
                problem = str(e) if isinstance(e, SystemExit) else "Strava or Immich didn't answer. It'll try again by itself."
            if not problem and os.path.exists(path("dashboard.json")):
                try:                       # older rides' routes and stats, when Strava's limit leaves room
                    left = fill_routes()
                except (SystemExit, Exception) as e:
                    print("Problem:", e, "- trying again later", flush=True)
            save("status.json", {"at": time.time(), "new": fresh, "problem": problem, "left": left})
            friends_rides()
            asked.wait(SOON)
    elif mode == "prepare":
        prepare()
    elif mode == "apply":
        if not isinstance(load("summary.json", None), dict) or load("summary.json", {}).get("version") != VERSION:
            raise SystemExit("Run the preview first.")
        run(True)
        open(path("APPROVED"), "w").close()
    elif mode == "preview":
        run(False)
    else:
        raise SystemExit("Use preview, apply, prepare or serve.")
