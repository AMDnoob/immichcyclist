#!/usr/bin/env python3
"""Sets up immichcyclist: asks a few questions, connects your Strava, and starts the dashboard.

    python3 setup.py            set up, or change the answers
    python3 setup.py strava     only connect Strava again

It needs Docker and Python 3, and nothing else. Your keys are saved in users.json and .env, on this computer only."""
import getpass, glob, http.server, json, os, platform, re, secrets, shutil, subprocess, sys, threading, time, urllib.error, urllib.parse, urllib.request, webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
ENV, USERS = os.path.join(HERE, ".env"), os.path.join(HERE, "users.json")
PORT = 8642


def ask(question, default=""):
    answer = input(f"{question}{f' [{default}]' if default else ''}: ").strip()
    return answer or default


def choose(question, options):
    print("\n" + question)
    for i, o in enumerate(options, 1):
        print(f"  {i}. {o}")
    while True:
        a = input("Number: ").strip()
        if a.isdigit() and 1 <= int(a) <= len(options):
            return int(a) - 1


def get(url, headers=None, data=None):
    """Returns (status, answer). Status 0 means nobody answered."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data, headers or {}), timeout=20) as r:
            text = r.read().decode("utf-8", "replace")
            return r.status, json.loads(text) if text[:1] in "{[" else {}
    except urllib.error.HTTPError as e:
        return e.code, {}
    except (OSError, ValueError):
        return 0, {}


def save(path, text):
    """Only you can read these files."""
    fd = os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(path + ".new", path)


def compose(*args, **more):
    return subprocess.run(["docker", "compose", *args], cwd=HERE, **more)


def check_docker():
    if not shutil.which("docker"):
        raise SystemExit("Docker isn't installed. Get it at https://docs.docker.com/get-docker/ and run this again.")
    if subprocess.run(["docker", "info"], capture_output=True).returncode:
        raise SystemExit("Docker isn't running. Start it, and run this again.")
    if compose("version", capture_output=True).returncode:
        raise SystemExit("This Docker is missing Compose. Update Docker, and run this again.")


def immich():
    """Returns (address for this computer, address for the containers, API key)."""
    while True:
        url = ask("\nImmich's address, as you open it on this network", "http://localhost:2283").rstrip("/")
        url = url if re.match(r"https?://", url) else "http://" + url
        if get(url + "/api/server/ping")[1].get("res") == "pong":
            break
        print("Immich didn't answer there. Check the address and try again.")
    print("\nMake an API key in Immich: click your picture, Account Settings, API Keys, New API Key.\nIt needs these permissions: user.read, asset.read, asset.update")
    while True:
        key = getpass.getpass("Paste the key (you won't see it): ").strip()
        code, me = get(url + "/api/users/me", {"x-api-key": key})
        if code == 200:
            print(f"Hello, {me.get('name') or 'there'}.")
            break
        print("Immich didn't accept that key. Try again.")
    inside = re.sub(r"^(https?://)(localhost|127\.0\.0\.1|\[::1\])(?=[:/]|$)", r"\1host.docker.internal", url)
    return url, inside, key


def apple():
    """The folder of an Apple Photos library."""
    found = sorted((p for p in glob.glob(os.path.expanduser("~/Pictures/*.photoslibrary")) + glob.glob("/Volumes/*/*.photoslibrary") + glob.glob("/Volumes/*/*/*.photoslibrary")
                    if os.path.exists(os.path.join(p, "database", "Photos.sqlite"))), key=lambda p: -os.path.getmtime(os.path.join(p, "database", "Photos.sqlite")))
    if found:
        k = choose("Which Apple Photos library? The one that changed last comes first.", found + ["Another one"])
        if k < len(found):
            return found[k]
    while True:
        p = os.path.expanduser(ask("Where is it? You can drag it into this window").strip("'\"").replace("\\ ", " ")).rstrip("/")
        if os.path.exists(os.path.join(p, "database")):
            return p
        print("That isn't a photo library, or this window isn't allowed to open it. Try again.")


def zone():
    """This computer's time zone, like America/New_York. Used for photos from cameras that don't know theirs."""
    try:
        return os.path.realpath("/etc/localtime").split("zoneinfo/")[1]
    except IndexError:
        return ""


def strava(old=None):
    """Connects Strava in the browser. Returns (client id, client secret, refresh token, first name)."""
    if old:
        client, secret = old
    else:
        print("\nNow Strava. Everyone who runs this needs their own API app at Strava, which takes a paid Strava subscription.\n"
              "  1. Open https://www.strava.com/settings/api\n  2. Create an app with any name and website\n  3. Set Authorization Callback Domain to: localhost\n")
        client = ask("Client ID")
        while not client.isdigit():
            client = ask("That should be a number. Client ID")
        secret = getpass.getpass("Client secret (you won't see it): ").strip()
    state, got, done = secrets.token_urlsafe(24), {}, threading.Event()

    class Back(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            mine = q.get("state") == [state]
            self.send_response(200 if mine else 404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"<p style='font:18px sans-serif;margin:40px'>Done. You can close this and go back to the other window.</p>" if mine else b"")
            if mine:
                got.update({k: v[0] for k, v in q.items()})
                done.set()

        def log_message(self, *a):
            pass
    try:
        server = http.server.HTTPServer(("127.0.0.1", PORT), Back)
    except OSError:
        raise SystemExit(f"Another program is using port {PORT}. Close it and run this again.")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = "https://www.strava.com/oauth/authorize?" + urllib.parse.urlencode({"client_id": client, "response_type": "code", "redirect_uri": f"http://localhost:{PORT}/", "approval_prompt": "force", "scope": "read,activity:read_all", "state": state})
    print("\nYour browser opens Strava now. Click Authorize there. If it doesn't open, go to:\n" + url + "\n")
    webbrowser.open(url)
    if not done.wait(600):
        raise SystemExit("Nothing came back from Strava. Run this again when you're ready.")
    server.shutdown()
    if "code" not in got:
        raise SystemExit("Strava wasn't connected. Run this again when you're ready.")
    if "activity:read" not in got.get("scope", ""):
        raise SystemExit("Strava was connected without your activities. Run this again, and leave the boxes about activities ticked.")
    code, d = get("https://www.strava.com/oauth/token", data=urllib.parse.urlencode({"client_id": client, "client_secret": secret, "code": got["code"], "grant_type": "authorization_code"}).encode())
    if code != 200:
        raise SystemExit("Strava didn't accept the Client ID and secret. Check both on https://www.strava.com/settings/api and run this again.")
    return client, secret, d["refresh_token"], (d.get("athlete") or {}).get("firstname") or "You"


def new_token():
    """The saved copy of an older sign-in would win over a new one, so it goes."""
    try:
        os.remove(os.path.join(HERE, "state", "tokens.json"))
    except FileNotFoundError:
        pass
    except PermissionError:
        compose("run", "--rm", "--entrypoint", "rm", "sync", "-f", "/state/tokens.json")


def start():
    print("\nBuilding it. The first time takes a few minutes.")
    if compose("build").returncode:
        raise SystemExit("Docker couldn't build it. The lines above say why.")
    compose("stop", "sync", capture_output=True)
    print("\nGetting your rides from Strava. This can take a few minutes too.")
    if compose("run", "--rm", "sync", "prepare").returncode:
        raise SystemExit("That didn't finish. Run python3 setup.py again; it continues where it stopped.")
    if compose("up", "-d").returncode:
        raise SystemExit("Docker couldn't start it. The lines above say why.")
    for _ in range(30):
        if get("http://localhost:3033/api/signin")[0]:
            break
        time.sleep(1)
    webbrowser.open("http://localhost:3033")


def main():
    os.chdir(HERE)
    check_docker()
    old = json.load(open(USERS, encoding="utf-8")) if os.path.exists(USERS) else None
    if sys.argv[1:] == ["strava"]:
        if not old:
            raise SystemExit("Run python3 setup.py first.")
        _, _, token, _ = strava((old["strava_client_id"], old["strava_client_secret"]))
        old["users"][0]["strava_refresh_token"] = token
        save(USERS, json.dumps(old, indent=2))
        compose("stop", "sync", capture_output=True)
        new_token()
        compose("up", "-d", "sync")
        return print("Strava is connected again.")

    print("immichcyclist: your Strava rides on a map, with your photos.")
    mac = platform.system() == "Darwin"
    k = choose("Where are your photos?", ["Immich", "Apple Photos on this Mac", "Both"]) if mac else 0
    env = {"IMMICH_URL": "", "APPLE_PHOTOS": "", "DASHBOARD_PASSWORD": "", "HOME_ZONE": zone()}
    if os.path.exists(ENV):                                                    # keep what was set by hand
        with open(ENV, encoding="utf-8") as f:
            env = {**{a: b.strip().strip('"') for a, _, b in (l.partition("=") for l in f if "=" in l and not l.lstrip().startswith("#"))}, **env}
    key = ""
    if k != 1:
        _, env["IMMICH_URL"], key = immich()
    if k:
        env["APPLE_PHOTOS"] = apple()
    if k == 1:
        while len(env["DASHBOARD_PASSWORD"]) < 10 or re.search(r"[\"$\\#]", env["DASHBOARD_PASSWORD"]):
            env["DASHBOARD_PASSWORD"] = getpass.getpass("\nMake up a password for the dashboard, at least 10 letters and numbers (you won't see it): ")
    if old and choose("Strava is connected already.", ["Keep it", "Connect again"]) == 0:
        old["users"][0]["immich_api_key"] = key
        users = old
    else:
        client, secret, token, name = strava()
        users = {"strava_client_id": client, "strava_client_secret": secret, "immich_url": env["IMMICH_URL"], "users": [{"name": name, "strava_refresh_token": token, "immich_api_key": key}]}
        if old:
            compose("stop", "sync", capture_output=True)
        new_token()
    save(USERS, json.dumps(users, indent=2))
    save(ENV, "# Made by setup.py. Every setting is explained in .env.example\n" + "".join(f'{a}="{b}"\n' for a, b in env.items()))
    start()
    print("\nDone. Your dashboard is at http://localhost:3033" + ("\nSign in with your Immich account." if k != 1 else "\nSign in with the password you made up."))
    if key:
        print("\nIt can also add locations to photos in Immich that have none, using your rides.\nTo see what it would do, without changing anything:  docker compose run --rm sync preview")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        raise SystemExit("\nStopped. Nothing was lost; run it again when you like.")
