"""Friends who use this dashboard with their own Immich account and their own Strava.

Each one gets a dashboard process of their own, with their own folders, that only answers this one.
So nothing that's kept in memory or on disk for one rider can turn up for another."""
import http.client, json, os, re, shutil, socket, subprocess, sys, threading, time

STATE = os.path.join(os.environ.get("STATE_DIR", "/state"), "riders")
SHARES = os.environ.get("SHARES_DIR", "/shares")
FILE = os.path.join(SHARES, "riders.json")
IDLE = 20 * 60                     # a rider's process stops after this long without use
MOST = 9                           # Strava connects 10 people to an app before it wants to review it
MAY = re.compile(r"/api/(config|sync|rides|rides/\d+(/places)?|friends|print|words|photo/[0-9a-f-]{36}/(thumbnail|preview|video))")
lock, running = threading.Lock(), {}


def load():
    try:
        with open(FILE, encoding="utf-8") as f:
            return json.load(f)["invited"]
    except (OSError, ValueError, KeyError):
        return {}


def invite(id, name, on):
    with lock:
        d = load()
        if on:
            if id not in d and len(d) >= MOST:
                raise ValueError(f"Strava allows {MOST} other riders before it wants to review your app.")
            d[id] = {"name": name}
        else:
            d.pop(id, None)
        os.makedirs(SHARES, exist_ok=True)
        with open(FILE + ".new", "w", encoding="utf-8") as f:
            json.dump({"invited": d}, f, ensure_ascii=False)
        os.replace(FILE + ".new", FILE)


def connected(id):
    return os.path.exists(os.path.join(STATE, id, "tokens.json"))


def stop(id):
    with lock:
        w = running.pop(id, None)
    if w:
        w["process"].terminate()
        try:
            w["process"].wait(10)
        except subprocess.TimeoutExpired:
            w["process"].kill()


def forget(id):
    """Deletes what a rider wrote and tagged here. Their rides are deleted by the part that gets them from Strava."""
    stop(id)
    shutil.rmtree(os.path.join(SHARES, "riders", id), ignore_errors=True)


def door(id, server, key):
    """The port of a rider's own process, started if needed."""
    with lock:
        w = running.get(id)
        if w and w["process"].poll() is None:
            w["used"] = time.time()
            return w["port"]
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        mine = os.path.join(SHARES, "riders", id)
        os.makedirs(mine, exist_ok=True)
        env = dict(os.environ, RIDER=id, PORT=str(port), STATE_DIR=os.path.join(STATE, id), SHARES_DIR=mine, APPLE_PHOTOS_DIR="", SYNC_KEY_FILE=key, DASHBOARD_PASSWORD="")
        process = subprocess.Popen([sys.executable, server], env=env)
        running[id] = {"process": process, "port": port, "used": time.time()}
        for _ in range(300):
            if process.poll() is not None:
                break
            try:
                socket.create_connection(("127.0.0.1", port), 1).close()
                return port
            except OSError:
                time.sleep(0.1)
        running.pop(id, None)
        process.kill()
        raise OSError("a rider's dashboard didn't start")


def tidy():
    while True:
        time.sleep(60)
        with lock:
            old = [k for k, w in running.items() if time.time() - w["used"] > IDLE or w["process"].poll() is not None]
        for k in old:
            stop(k)


def pass_on(handler, port, body):
    """Hands a request to a rider's own process, and its answer back."""
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=600)
    try:
        keep = {k: handler.headers[k] for k in ("Host", "Cookie", "Content-Type", "Range", "Accept-Encoding", "X-Forwarded-Proto") if handler.headers.get(k)}
        c.request(handler.command, handler.path, body, keep)
        r = c.getresponse()
        handler.send_response(r.status)
        length = False
        for k, v in r.getheaders():
            if k.lower() in ("connection", "transfer-encoding", "server", "date", "set-cookie"):
                continue
            length = length or k.lower() == "content-length"
            handler.send_header(k, v)
        if not length:
            handler.send_header("Connection", "close")
            handler.close_connection = True
        handler.end_headers()
        while True:
            b = r.read(65536)
            if not b:
                return
            handler.wfile.write(b)
    finally:
        c.close()
