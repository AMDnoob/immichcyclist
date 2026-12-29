"""Copies photos that are only in Apple Photos to Immich. Nothing is deleted or changed in either one:
the Apple library is read-only, and Immich ignores a file it already has.

It runs with the sign-in of the person who starts it, and stops when the dashboard restarts. Starting it again continues."""
import http.client, json, os, threading, time, uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
import requests
import apple

DONE = os.path.join(apple.KEEP, "copied.json")
lock = threading.Lock()
state = {"running": False, "stop": False, "phase": "", "done": 0, "total": 0, "failed": 0, "error": ""}


def load():
    try:
        with open(DONE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(d):
    os.makedirs(apple.KEEP, exist_ok=True)
    with open(DONE + ".new", "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(DONE + ".new", DONE)


def iso(when, zone=0):
    return (datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=when)).astimezone(timezone(timedelta(seconds=round(zone / 60) * 60))).isoformat(timespec="milliseconds")


def missing(own, immich):
    """What's only in Apple Photos, and raw files whose photo Immich has. immich: every photo there, raw files and trash too."""
    copied = load()
    new = [p for p in apple.merge(immich, own) if p.get("from") and p["id"] not in copied]
    ids, raws = {p["id"] for p in new}, {}
    for q in immich:
        if q["raw"]:
            raws.setdefault(q["base"], []).append(q["when"])
    pairs = [p for p in own if p["id"] not in ids and p["id"] + "+raw" not in copied and p["id"] not in copied and not p["raw"] and apple.files(p["id"], [RAW]) and not any(abs(t - p["when"]) < 14.1 * 3600 for t in raws.get(p["base"], []))]
    return new, pairs


FILE = ("originals", r"\.\w+")
RAW = ("originals", r"_4\.\w+")
LIVE = ("originals", r"_3\.mov")
PHOTO_EDIT, VIDEO_EDIT = ("resources/renders", r"_1_201_a\.\w+"), ("resources/renders", r"_2_0_a\.\w+")


def send(base, token, path, name, when, **more):
    """Uploads one file in small pieces, so a long video doesn't fill the memory. Returns its Immich id."""
    mark, size = uuid.uuid4().hex, os.path.getsize(path)
    fields = {"fileCreatedAt": iso(when), "fileModifiedAt": iso(when), "filename": name, **{k: str(v).lower() if isinstance(v, bool) else v for k, v in more.items() if v is not None}}
    head = "".join(f'--{mark}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in fields.items())
    safe = name.replace("\\", "_").replace('"', "_").replace("\r", " ").replace("\n", " ")
    head = (head + f'--{mark}\r\nContent-Disposition: form-data; name="assetData"; filename="{safe}"\r\nContent-Type: application/octet-stream\r\n\r\n').encode()
    tail, u = f"\r\n--{mark}--\r\n".encode(), urlsplit(base)
    c = (http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection)(u.hostname, u.port, timeout=600)
    try:
        c.putrequest("POST", u.path + "/assets")
        for k, v in (("Authorization", "Bearer " + token), ("Accept", "application/json"), ("Content-Type", "multipart/form-data; boundary=" + mark), ("Content-Length", str(len(head) + size + len(tail)))):
            c.putheader(k, v)
        c.endheaders(head)
        with open(path, "rb") as f:
            left = size
            while left:
                b = f.read(min(1 << 20, left))
                if not b:
                    raise OSError("the file changed while it was copied")
                c.send(b)
                left -= len(b)
        c.send(tail)
        r = c.getresponse()
        text = r.read()
    finally:
        c.close()
    if r.status in (401, 403):
        raise PermissionError
    if r.status not in (200, 201):
        raise OSError(f"Immich answered {r.status}")
    return json.loads(text)["id"]


def stack(base, token, ids):
    """Shows several files of one photo as one. The first is on top. Not worth stopping for."""
    try:
        requests.post(base + "/stacks", headers={"Authorization": "Bearer " + token}, json={"assetIds": ids}, timeout=30)
    except requests.RequestException:
        pass


def one(base, token, p, raws):
    """Copies a photo with everything that belongs to it. Returns the id of its main file in Immich."""
    stem, ext = os.path.splitext(p["name"])
    main = apple.files(p["id"], [FILE])
    if not main:
        raise FileNotFoundError
    ext, when, live = ext or os.path.splitext(main[0])[1], p["when"], None
    motion = [] if p["video"] else apple.files(p["id"], [LIVE])
    if motion:                                                                 # the moving part of a live photo goes first, and stays out of sight
        live = send(base, token, motion[0], stem + ".MOV", when, visibility="hidden")
    id = send(base, token, main[0], stem + ext, when, isFavorite=p["favorite"], livePhotoVideoId=live)
    parts = [id]
    edit = apple.files(p["id"], [VIDEO_EDIT if p["video"] else PHOTO_EDIT])
    if edit:
        parts.insert(0, send(base, token, edit[0], stem + "_edited" + os.path.splitext(edit[0])[1], when, isFavorite=p["favorite"]))
    raw = apple.files(p["id"], [RAW]) if raws else []
    if raw:
        parts.append(send(base, token, raw[0], stem + os.path.splitext(raw[0])[1].upper(), when))
    if len(parts) > 1:
        stack(base, token, parts)
    return parts


def put_right(base, token, listed, own):
    """Once Immich has read a copied file, gives it the time and place Apple Photos has, if they differ. Returns how many aren't read yet."""
    d, wait = load(), 0
    todo = {k: v for k, v in d.items() if not v.get("ok")}
    if not todo:
        return 0
    there, mine = {x["id"]: x for x in listed()}, {p["id"]: p for p in own}
    for k, v in todo.items():
        p = mine.get(k.split("+")[0])
        for id in v["ids"]:
            x = there.get(id)
            if not p or not x:
                continue
            e = x.get("exifInfo") or {}
            if not e.get("fileSizeInByte"):
                wait += 1
                break
            fix = {}
            if abs(datetime.fromisoformat(x["fileCreatedAt"].replace("Z", "+00:00")).timestamp() - p["when"]) > 2:
                fix["dateTimeOriginal"] = iso(p["when"], p["zone"])
            if e.get("latitude") is None and p["lat"] is not None:
                fix.update(latitude=p["lat"], longitude=p["lon"])
            if fix:
                r = requests.put(f"{base}/assets/{id}", headers={"Authorization": "Bearer " + token}, json=fix, timeout=60)
                if r.status_code in (401, 403):
                    raise PermissionError
                r.raise_for_status()
        else:
            v["ok"] = True
    save(d)
    return wait


def unchecked():
    """Copied photos whose time and place haven't been compared yet."""
    return sum(not v.get("ok") for v in load().values())


def run(base, token, new, pairs, listed, own, done, finished):
    """new: photos to copy. pairs: photos whose raw file to add. listed: gets Immich's list. done: called with (Apple id, Immich ids) for each.
    finished: called when every copied photo has been checked."""
    broken = 0
    try:
        for p, whole in [(p, True) for p in new] + [(p, False) for p in pairs]:
            if state["stop"]:
                break
            try:
                if whole:
                    ids = one(base, token, p, True)
                else:
                    raw = apple.files(p["id"], [RAW])
                    ids = [send(base, token, raw[0], os.path.splitext(p["name"])[0] + os.path.splitext(raw[0])[1].upper(), p["when"])]
                d = load()
                d[p["id"] + ("" if whole else "+raw")] = {"ids": ids}
                save(d)
                if whole:
                    done(p["id"], ids)
                state["done"] += 1
                broken = 0
            except FileNotFoundError:                                          # only in iCloud
                state["failed"] += 1
            except (OSError, ValueError, KeyError, http.client.HTTPException) as e:
                if isinstance(e, PermissionError):
                    raise
                print("copying: one didn't work:", type(e).__name__, str(e)[:200], flush=True)
                state["failed"] += 1
                broken += 1
                if broken >= 5:
                    state["error"] = "Immich stopped taking photos. Check that it's running and that its drive isn't full, then start again."
                    return
                time.sleep(2 * broken)
        state["phase"] = "checking"
        for _ in range(360):                                                   # Immich reads new files in its own time
            if not put_right(base, token, listed, own) or state["stop"]:
                break
            for _ in range(60):
                if state["stop"]:
                    break
                time.sleep(1)
    except PermissionError:
        state["error"] = "Your sign-in ended. Sign in again, then start again to continue."
    except (requests.RequestException, OSError, ValueError, KeyError) as e:
        print("copying stopped:", type(e).__name__, str(e)[:200], flush=True)
        state["error"] = "Immich stopped answering. Start again to continue."
    finally:
        try:
            if not unchecked():
                finished()
        except (requests.RequestException, OSError):
            pass
        state.update(running=False, phase="")


def start(base, token, new, pairs, listed, own, done, finished):
    with lock:
        if state["running"]:
            return
        state.update(running=True, stop=False, phase="copying" if new or pairs else "checking", done=0, total=len(new) + len(pairs), failed=0, error="")
    threading.Thread(target=run, args=(base, token, new, pairs, listed, own, done, finished), daemon=True).start()


def weigh(new, pairs):
    """About how many bytes these are."""
    total = 0
    for p, kinds in [(p, [FILE, LIVE, RAW, PHOTO_EDIT, VIDEO_EDIT]) for p in new] + [(p, [RAW]) for p in pairs]:
        for path in apple.files(p["id"], kinds):
            try:
                total += os.path.getsize(path)
            except OSError:
                pass
    return total
