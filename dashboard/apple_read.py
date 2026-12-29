"""Reads what's in an Apple Photos library, and never writes to it: python apple_read.py LIBRARY OUTPUT.json

The dashboard runs this on its own now and then, so the memory it needs is given back afterwards.
osxphotos knows how the library is laid out in each version of macOS."""
import json, os, shutil, sys, tempfile, time
import osxphotos

UNKNOWN = "_UNKNOWN_"


def main(library, output):
    began = time.time()
    with tempfile.TemporaryDirectory(dir=os.path.dirname(output) or ".", prefix="apple-") as work:
        read(library, output, work, began)


def read(library, output, work, began):
    # Photos keeps its database busy, so this works on a copy
    os.mkdir(os.path.join(work, "database"))
    for name in ("photos.db", "Photos.sqlite", "Photos.sqlite-wal"):
        source = os.path.join(library, "database", name)
        if os.path.exists(source):
            shutil.copyfile(source, os.path.join(work, "database", name))
    db = osxphotos.PhotosDB(dbfile=os.path.join(work, "database", "photos.db"), library_path=library, _skip_searchinfo=True)
    out, skipped = [], 0
    for p in db.photos(images=True, movies=True, intrash=False):
        # leave out what isn't really yours, what you've hidden, and pictures of the screen
        if p.hidden or p.shared or p.shared_moment or p.screenshot or p.screen_recording or (p.syndicated and not p.saved_to_library) or not p.visible:
            skipped += 1
            continue
        lat, lon = p.location
        try:
            camera = (p.exif_info and p.exif_info.camera_model) or ""
        except Exception:
            camera = ""
        out.append({"id": p.uuid.lower(), "name": p.original_filename or "", "when": p.date.timestamp(), "zone": p.date.utcoffset().total_seconds() if p.date.tzinfo else 0, "favorite": bool(p.favorite), "lat": lat, "lon": lon, "video": bool(p.ismovie),
                    "edited": p.date_modified.isoformat() if p.date_modified else None, "camera": camera,
                    "w": p.original_width or 0, "h": p.original_height or 0, "size": p.original_filesize or 0,
                    "people": sorted({n for n in p.persons if n and n != UNKNOWN})})
    with open(output + ".new", "w", encoding="utf-8") as f:
        json.dump({"made": time.time(), "model": str(db.db_version), "photos": out}, f, ensure_ascii=False)
    os.replace(output + ".new", output)
    print(f"{len(out)} photos and videos, {skipped} left out, {time.time() - began:.0f} s", flush=True)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
