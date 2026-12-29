"""Connects your Strava account once and writes users.json. Needs only Python 3."""
import getpass, json, os, urllib.error, urllib.parse, urllib.request

if os.path.exists("users.json"):
    raise SystemExit("users.json is already here. Move it away first if you want to start over.")
print("Create an API app at https://www.strava.com/settings/api with the callback domain set to: localhost\n")
client = input("Client ID: ").strip()
secret = getpass.getpass("Client secret (hidden): ").strip()
print("\nOpen this address and click Authorize:\n")
print("https://www.strava.com/oauth/authorize?" + urllib.parse.urlencode(
    {"client_id": client, "response_type": "code", "redirect_uri": "http://localhost", "approval_prompt": "force", "scope": "read,activity:read_all"}))
back = input("\nYour browser then shows a page that won't load. Paste its whole address here: ").strip()
code = urllib.parse.parse_qs(urllib.parse.urlparse(back).query).get("code", [back])[0]
data = urllib.parse.urlencode({"client_id": client, "client_secret": secret, "code": code, "grant_type": "authorization_code"}).encode()
try:
    token = json.load(urllib.request.urlopen("https://www.strava.com/oauth/token", data, timeout=30))
except urllib.error.HTTPError as e:
    raise SystemExit(f"Strava refused that (error {e.code}). Codes work once, so run this again for a new one.")
key = getpass.getpass("Immich API key (hidden). If you only use Apple Photos, press Enter: ").strip()
fd = os.open("users.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as f:
    json.dump({"strava_client_id": client, "strava_client_secret": secret, "immich_url": "http://immich-server:2283",
               "users": [{"name": token.get("athlete", {}).get("firstname") or "You", "strava_refresh_token": token["refresh_token"], "immich_api_key": key}]}, f, indent=2)
print("Saved users.json. Keep it private.")
