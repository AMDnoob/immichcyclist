"""Your own words: a story for each ride, and captions for photos.

They stay between you and the dashboard until you put them on a shared page."""
import json, os, threading

FILE = os.path.join(os.environ.get("SHARES_DIR", "/shares"), "stories.json")
MOST = {"rides": 4000, "photos": 300}
lock = threading.Lock()


def load():
    try:
        with open(FILE, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    return {k: d.get(k, {}) for k in MOST}


def tidy(kind, text):
    lines = [" ".join(l.split()) for l in str(text).replace("\r", "").split("\n")]
    text = "\n".join(lines) if kind == "rides" else " ".join(l for l in lines if l)
    while "\n\n\n" in text:
        text = text.replace("\n\n\n", "\n\n")
    return text.strip()[:MOST[kind]]


def change(kind, id, text):
    """Saves the words for a ride or a photo. Empty words remove them. Returns what was saved."""
    text = tidy(kind, text)
    with lock:
        d = load()
        if text:
            d[kind][str(id)] = text
        else:
            d[kind].pop(str(id), None)
        os.makedirs(os.path.dirname(FILE), exist_ok=True)
        with open(FILE + ".new", "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(FILE + ".new", FILE)
    return text
