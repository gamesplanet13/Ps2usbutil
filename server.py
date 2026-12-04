"""GamesPlanet catalog, paid access and range-verified image delivery."""
import argparse
import concurrent.futures
import hashlib
import hmac
import json
import logging
import mimetypes
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from accounts import Accounts
from billing import Billing, PLANS
from registration import Registration
from images import CHUNK, Library, ImageError, key, load_map

BASE = Path(__file__).resolve().parent
SELECTOR = "https://gamesplanet13.github.io/gameselector/PS2GAMESELECTOR.html"
COVERS = "https://raw.githubusercontent.com/Luden02/psx-ps2-opl-art-database/main/PS2/{id}/{id}_COV.{ext}"
CHANNELS = [
    "https://www.youtube.com/@gamesplanet13",
    "https://www.youtube.com/@gamesvallah",
]
PUBLIC = {
    "/": "index.html", "/app.js": "app.js", "/opl.js": "opl.js", "/style.css": "style.css",
    "/manifest.webmanifest": "manifest.webmanifest", "/sha.js": "sha.js", "/icon.svg": "icon.svg", "/sw.js": "sw.js",
}


class Catalog:
    def __init__(self, data):
        self.cache = data / "catalog.json"
        self.source = os.environ.get("GP_CATALOG_URL", SELECTOR)
        self.games = json.loads((BASE / "catalog.seed.json").read_text(encoding="utf-8"))
        self.updated = 0
        if self.cache.is_file():
            saved = json.loads(self.cache.read_text(encoding="utf-8"))
            self.games, self.updated = saved["games"], saved["updated"]
        self.attempt = 0
        self.lock = threading.Lock()

    def sync(self, force=False):
        minimum = 30 if force else 600
        with self.lock:
            if time.time() - self.attempt < minimum:
                return
            self.attempt = time.time()

        def update():
            try:
                with urllib.request.urlopen(self.source, timeout=15) as result:
                    raw = result.read(6_000_000).decode("utf-8")
                match = re.search(r"\bconst\s+games\s*=\s*(\[)", raw)
                if not match:
                    raise ValueError("Game array missing from selector")
                games, _ = json.JSONDecoder().raw_decode(raw[match.start(1):])
                verified = [{"name": g["name"], "size": float(g["size"]), "sizeLabel": str(g["sizeLabel"]),
                             "gameID": str(g.get("gameID", ""))} for g in games]
                if not verified or len({g["name"] for g in verified}) != len(verified):
                    raise ValueError("Invalid game catalog")
                updated = int(time.time())
                temp = self.cache.with_suffix(".tmp")
                temp.write_text(json.dumps({"games": verified, "updated": updated}), encoding="utf-8")
                temp.replace(self.cache)
                with self.lock:
                    self.games, self.updated = verified, updated
            except (OSError, ValueError, TypeError, KeyError) as error:
                logging.warning("Catalog sync retained previous snapshot: %s", error)
        threading.Thread(target=update, daemon=True).start()

    def snapshot(self):
        with self.lock:
            return {"games": self.games, "updated": self.updated}


class State:
    def __init__(self, args):
        data = Path(os.environ.get("GP_DATA", str(BASE / "data"))).resolve()
        data.mkdir(parents=True, exist_ok=True)
        self.library = Library(Path(os.environ.get("GP_PRIMARY", r"D:\PS2 ISO")),
                               data / "archive.json", data / "references.json", data / "staging")
        self.data = data
        self.catalog = Catalog(data)
        self.billing = Billing(data / "billing.sqlite3", os.environ.get("GP_RAZORPAY_KEY", ""),
                               os.environ.get("GP_RAZORPAY_SECRET", ""))
        self.webhook_secret = os.environ.get("GP_RAZORPAY_WEBHOOK", "").encode()
        self.demo = args.demo
        self.source_only = args.source_only
        self.origin = os.environ.get("GP_APP_ORIGIN", f"http://127.0.0.1:{args.port}").rstrip("/")
        self.accounts = Accounts(self.origin)
        self.registration = Registration(self.billing, self.accounts.signing)
        if not self.demo:
            self.billing.registration = self.registration
        self.admin_password = os.environ.get("GP_ADMIN_PASSWORD", "").encode()
        self.admin_tag = "owner-" + self.accounts.sign("admin:" + self.admin_password.hex())
        self.admin_ready = bool(len(self.admin_password) >= 20 and len(self.accounts.signing) >= 32
                                and self.origin.startswith("https://"))
        self.whatsapp = os.environ.get("GP_WHATSAPP", "917983624797")
        self.android_releases = data / "android-releases"
        self.upstream = os.environ.get("GP_PRIMARY_BRIDGE", "").rstrip("/")
        self.bridge_key = os.environ.get("GP_BRIDGE_KEY", "")
        if (self.source_only or self.upstream) and len(self.bridge_key) < 32:
            raise SystemExit("Set GP_BRIDGE_KEY to a random secret of at least 32 characters.")
        if self.upstream and urlsplit(self.upstream).scheme != "https":
            raise SystemExit("GP_PRIMARY_BRIDGE requires HTTPS.")
        self.covers = os.environ.get("GP_COVER_TEMPLATE", COVERS)
        self.jobs = {}
        self.worker = concurrent.futures.ThreadPoolExecutor(max_workers=2)
        self.lock = threading.Lock()
        self.index_time = 0
        self.index = ({}, {})

    def inventory(self, force=False):
        with self.lock:
            if force or self.index_time + 20 < time.time():
                self.index = self.library.index()
                self.index_time = time.time()
            return self.index

    def make_job(self, token, name, source):
        first, second = self.inventory()
        slug = key(name)
        value = first.get(slug) if source == "primary" else second.get(slug)
        if value is None:
            raise FileNotFoundError("This title is unavailable from the selected library")
        now = time.time()
        with self.lock:
            self.jobs = {k: v for k, v in self.jobs.items() if not v[1].done() or now - v[2] < 6 * 3600}
            for job_id, (owner, future, _, job_name, job_source) in self.jobs.items():
                if (owner, job_name, job_source) == (token, name, source) and not future.done():
                    return job_id
            pending = [v for v in self.jobs.values() if not v[1].done()]
            if len(pending) >= 12 or sum(v[0] == token for v in pending) >= 2:
                raise ValueError("The library is processing other images. Retry this title shortly.")
            job_id = secrets.token_urlsafe(18)
            self.jobs[job_id] = (token, self.worker.submit(self.library.prepare, name, value, source), now, name, source)
        return job_id

    def job(self, token, job_id):
        with self.lock:
            result = self.jobs.get(job_id)
        if not result:
            raise FileNotFoundError("Transfer session expired. Start this title again.")
        if result[0] != token:
            raise PermissionError("Transfer belongs to another device")
        future = result[1]
        return (future.result(), result[3]) if future.done() else (None, result[3])


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "GamesPlanetUSB/1.0"

    @property
    def state(self):
        return self.server.state

    def log_message(self, format, *args):
        logging.debug(format, *args)

    def send(self, code, data, content_type="application/json", headers=None):
        if content_type == "application/json":
            data = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; img-src 'self' data:; connect-src 'self' http://127.0.0.1:8741; "
                         "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        for k, v in (headers or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(data)

    def raw_body(self, maximum=8192):
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 <= length <= maximum:
            raise ValueError("Request too large")
        return self.rfile.read(length)

    def body(self):
        body = json.loads(self.raw_body() or b"{}")
        if not isinstance(body, dict):
            raise ValueError("Invalid request")
        return body

    def device(self, paid=False):
        token = (self.headers.get("Authorization", "").removeprefix("Bearer ") if self.state.demo
                 else self.state.accounts.session(self))
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            raise PermissionError("Sign in to continue")
        status = self.state.billing.status(token)
        if paid and not self.state.demo and (not status["active"] or not self.state.registration.status(token)["approved"]):
            self.send(402, {"error": "An approved registration and active pass are required."})
            return None
        return token

    def verify_admin(self):
        state = self.state
        if not state.admin_ready:
            raise PermissionError("Owner login is awaiting HTTPS and private password setup")
        ticket = state.accounts.cookie(self, "gp_owner")
        if not hmac.compare_digest(state.accounts.validate(ticket), state.admin_tag):
            raise PermissionError("Owner sign-in required")

    def android_release(self, path):
        releases = self.state.android_releases
        latest = releases / "latest.json"
        if not latest.is_file():
            return self.send(404, {"error": "No Android update is published yet"})
        manifest = json.loads(latest.read_text(encoding="utf-8"))
        apk = manifest["apk"]
        if not re.fullmatch(r"/updates/android/[0-9]+-[a-f0-9]{64}\.apk", apk):
            raise ValueError("Invalid Android release manifest")
        if path == "/updates/android/latest.json":
            return self.send(200, manifest)
        if path != apk:
            return self.send(404, {"error": "Android update was superseded"})
        return self.send(200, (releases / apk.rsplit("/", 1)[1]).read_bytes(), "application/vnd.android.package-archive")

    def bridge(self):
        provided = self.headers.get("X-GP-Bridge", "")
        if not self.state.source_only or not hmac.compare_digest(provided, self.state.bridge_key):
            raise PermissionError("Private library bridge access required")
        owner = self.headers.get("X-GP-Owner", "")
        if not re.fullmatch(r"[0-9a-f]{64}", owner):
            raise PermissionError("Invalid bridge session")
        return owner

    def proxy(self, path, token, body=None, *, raw=False):
        headers = {"X-GP-Bridge": self.state.bridge_key, "X-GP-Owner": hashlib.sha256(token.encode()).hexdigest()}
        if raw:
            headers["Range"] = self.headers.get("Range", "")
            headers["X-GP-Allow-Modified"] = self.headers.get("X-GP-Allow-Modified", "")
        request = urllib.request.Request(self.state.upstream + path, headers=headers, data=body)
        with urllib.request.urlopen(request, timeout=20) as response:
            if raw:
                if response.status != 206:
                    raise OSError("Primary library returned an invalid byte range")
                self.send(206, response.read(CHUNK + 1), "application/octet-stream",
                          {"Content-Range": response.headers["Content-Range"], "X-Chunk-SHA256": response.headers["X-Chunk-SHA256"]})
                return None
            return json.load(response)

    def range(self, owner, job_id):
        meta, _ = self.state.job(owner, job_id)
        if not meta:
            raise ValueError("ISO validation is still running")
        if meta["health"] == "hash_mismatch" and self.headers.get("X-GP-Allow-Modified") != "yes":
            raise ValueError("ISO differs from the verified reference. Explicit approval is required.")
        match = re.fullmatch(r"bytes=(\d{1,12})-(\d{1,12})", self.headers.get("Range", ""))
        if not match:
            raise ValueError("A range of up to 4 MiB is required")
        first, last = map(int, match.groups())
        size = meta["size"]
        if not first <= last < size or last - first + 1 > CHUNK:
            raise ValueError("Invalid byte range")
        file = meta["file"]
        with file.open("rb") as source:
            info = os.fstat(source.fileno())
            if info.st_size != size or info.st_mtime_ns != meta["mtime_ns"]:
                raise ValueError("ISO changed while copying. Start the title again.")
            source.seek(first)
            data = source.read(last - first + 1)
        if len(data) != last - first + 1:
            raise OSError("Incomplete read from source")
        self.send(206, data, "application/octet-stream",
                  {"Content-Range": f"bytes {first}-{last}/{size}", "X-Chunk-SHA256": hashlib.sha256(data).hexdigest()})

    def handle_get(self, path):
        state = self.state
        if path.startswith("/bridge/"):
            owner = self.bridge()
            if path == "/bridge/index":
                first, _ = state.inventory()
                return self.send(200, {"keys": list(first), "online": state.library.root.is_dir()})
            match = re.fullmatch(r"/bridge/(job|bytes)/([A-Za-z0-9_-]{24})", path)
            if match:
                action, job_id = match.groups()
                return self.range(owner, job_id) if action == "bytes" else self.job_info(owner, job_id)
        if state.source_only:
            return self.send(404, {"error": "Unknown library endpoint"})
        if path == "/auth/login":
            location, cookie = state.accounts.login()
            return self.send(302, b"", "text/plain", {"Location": location, "Set-Cookie": cookie})
        if path == "/auth/return":
            token, email, cookie = state.accounts.finish(self, parse_qs(urlsplit(self.path).query))
            state.billing.ensure_device(token)
            state.registration.account_email(token, email)
            return self.send(302, b"", "text/plain", {"Location": "/", "Set-Cookie": cookie})
        if path.startswith("/updates/android/"):
            return self.android_release(path)
        if path in {"/admin", "/admin.js"}:
            filename = "admin.html" if path == "/admin" else "admin.js"
            return self.send(200, (BASE / "public" / filename).read_bytes(),
                             "text/html; charset=utf-8" if path == "/admin" else "text/javascript")
        if path == "/api/admin/registrations":
            self.verify_admin()
            query = parse_qs(urlsplit(self.path).query)
            return self.send(200, {"items": state.registration.queue(query.get("status", ["pending"])[0]),
                                   "plans": PLANS})
        if path in PUBLIC:
            file = BASE / "public" / PUBLIC[path]
            return self.send(200, file.read_bytes(), ("text/javascript" if file.suffix == ".js" else
                                                              "application/manifest+json" if file.suffix == ".webmanifest" else
                                                              mimetypes.guess_type(file)[0] or "application/octet-stream"))
        if path == "/api/catalog":
            state.catalog.sync()
            return self.send(200, state.catalog.snapshot())
        if path == "/api/config":
            return self.send(200, {"plans": PLANS, "demo": state.demo, "accountConfigured": state.accounts.enabled,
                                   "whatsapp": state.whatsapp if re.fullmatch(r"[0-9]{10,15}", state.whatsapp) else "",
                                   "channels": CHANNELS + [x for x in os.environ.get("GP_THIRD_CHANNEL", "").split()
                                                           if x.startswith("https://www.youtube.com/")][:1]})
        if path == "/api/status":
            token = self.device()
            status = state.billing.status(token)
            registration = state.registration.status(token)
            if not state.demo:
                status["active"] = status["active"] and registration["approved"]
            return self.send(200, {**status, **registration, "demo": state.demo})
        token = self.device(paid=True)
        if not token:
            return
        if path == "/api/references":
            refs = load_map(state.library.hashes)
            return self.send(200, [{"name": name, "sha256": value["sha256"].lower(),
                                    "serial": value.get("serial", "").upper()}
                                   for name, value in refs.items()
                                   if isinstance(value, dict) and re.fullmatch(r"[0-9a-fA-F]{64}", value.get("sha256", ""))])
        if path == "/api/libraries":
            first, second = state.inventory()
            primary = list(first)
            available = state.library.root.is_dir()
            if state.upstream:
                try:
                    result = self.proxy("/bridge/index", token)
                    primary, available = result["keys"], result["online"]
                except (OSError, ValueError):
                    primary, available = [], False
            return self.send(200, {"primary": primary, "archive": list(second), "primaryOnline": available})
        match = re.fullmatch(r"/api/(job|bytes)/([br])([A-Za-z0-9_-]{24})", path)
        if match:
            action, route, job_id = match.groups()
            if route == "b":
                if not state.upstream:
                    raise FileNotFoundError("Owner PC bridge is unavailable")
                if action == "bytes":
                    return self.proxy("/bridge/bytes/" + job_id, token, raw=True)
                return self.send(200, self.proxy("/bridge/job/" + job_id, token))
            return self.range(token, job_id) if action == "bytes" else self.job_info(token, job_id)
        match = re.fullmatch(r"/api/cover/([A-Z]{4}_[0-9]{3}\.[0-9]{2})", path)
        if match:
            serial = match[1]
            for ext in ("png", "jpg"):
                url = state.covers.format(id=serial, ext=ext)
                try:
                    with urllib.request.urlopen(url, timeout=10) as response:
                        data = response.read(3 * 1024**2 + 1)
                    signature = b"\x89PNG\r\n\x1a\n" if ext == "png" else b"\xff\xd8\xff"
                    if data.startswith(signature) and len(data) <= 3 * 1024**2:
                        return self.send(200, data, "image/png" if ext == "png" else "image/jpeg",
                                         {"X-Cover-Extension": ext})
                except urllib.error.HTTPError as error:
                    if error.code != 404:
                        raise
            raise FileNotFoundError("No cover available for " + serial)
        return self.send(404, {"error": "Unknown endpoint"})

    def job_info(self, owner, job_id):
        meta, name = self.state.job(owner, job_id)
        if meta is None:
            return self.send(200, {"ready": False})
        return self.send(200, {k: v for k, v in meta.items() if k not in {"file", "mtime_ns", "name"}}
                         | {"ready": True, "name": name})

    def handle_post(self, path):
        state = self.state
        if path == "/bridge/prepare":
            owner = self.bridge()
            return self.send(200, {"id": state.make_job(owner, self.body()["name"], "primary")})
        if state.source_only:
            return self.send(404, {"error": "Unknown library endpoint"})
        if path == "/webhooks/razorpay":
            raw = self.raw_body(128 * 1024)
            expected = hmac.new(state.webhook_secret, raw, hashlib.sha256).hexdigest()
            if not state.webhook_secret or not hmac.compare_digest(expected, self.headers.get("X-Razorpay-Signature", "")):
                raise PermissionError("Invalid payment notification signature")
            event = json.loads(raw)
            if event.get("event") == "payment_link.paid":
                state.billing.confirm_event(event["payload"]["payment_link"]["entity"]["id"])
            return self.send(200, {"ok": True})
        if self.headers.get("Origin") != state.origin:
            raise PermissionError("Request origin does not match the app")
        body = self.body()
        if path == "/api/admin/login":
            password = body.get("password", "")
            if (not state.admin_ready or not isinstance(password, str)
                    or not hmac.compare_digest(password.encode(), state.admin_password)):
                raise PermissionError("Invalid owner password, or owner login is awaiting setup")
            session = state.accounts.ticket(state.admin_tag, 4 * 3600)
            cookie = state.accounts.set_cookie("gp_owner", session, 4 * 3600)
            return self.send(200, {"ok": True}, headers={"Set-Cookie": cookie})
        if path.startswith("/api/admin/"):
            self.verify_admin()
            if path == "/api/admin/review":
                return self.send(200, state.registration.review(body.get("id"), body.get("action")))
            if path == "/api/admin/issue-key":
                reference, code = state.billing.issue_access_key(body.get("plan"))
                return self.send(201, {"reference": reference, "code": code})
            if path == "/api/admin/logout":
                cookie = state.accounts.set_cookie("gp_owner", "", 0)
                return self.send(200, {"ok": True}, headers={"Set-Cookie": cookie})
            return self.send(404, {"error": "Unknown owner action"})
        if path == "/api/register-customer":
            return self.send(201, state.registration.submit(self.device(), body))
        if path == "/api/logout":
            return self.send(200, {"ok": True}, headers={"Set-Cookie": state.accounts.set_cookie("gp_session", "", 0)})
        if path == "/api/register" and state.demo:
            return self.send(201, {"token": state.billing.register()})
        if path == "/api/sync":
            state.catalog.sync(force=True)
            return self.send(200, state.catalog.snapshot())
        if path == "/api/redeem-key" and state.demo:
            return self.send(200, state.billing.redeem_access_key(self.device(), body.get("code")))
        if path == "/api/checkout":
            return self.send(200, state.billing.checkout(self.device(), body["plan"]))
        if path == "/api/confirm":
            return self.send(200, state.billing.confirm(self.device(), body["id"]))
        if path == "/api/prepare":
            token = self.device(paid=True)
            if not token:
                return
            name, source = body["name"], body["source"]
            if not isinstance(name, str) or not 1 <= len(name) <= 300 or source not in {"primary", "archive"}:
                raise ValueError("Invalid library selection")
            if source == "primary" and state.upstream:
                job = self.proxy("/bridge/prepare", token, json.dumps({"name": name}).encode())
                return self.send(200, {"id": "b" + job["id"]})
            return self.send(200, {"id": "r" + state.make_job(token, name, source)})
        return self.send(404, {"error": "Unknown endpoint"})

    def dispatch(self, method):
        path = urlsplit(self.path).path
        try:
            method(path)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except urllib.error.HTTPError as error:
            self.close_connection = True
            if path.startswith("/api/") and self.state.upstream and error.code in {400, 404} and path != "/api/checkout":
                try:
                    return self.send(error.code, json.load(error))
                except (OSError, ValueError):
                    pass
            logging.warning("Upstream request failed at %s: HTTP %s", path, error.code)
            self.send(502, {"error": "The library or payment provider returned an error. Try again."})
        except FileNotFoundError as error:
            self.send(404, {"error": str(error) if error.errno is None else "Source file is no longer available"})
        except PermissionError as error:
            self.close_connection = True
            self.send(403, {"error": str(error) if error.errno is None else "Permission denied"})
        except (ImageError, ValueError, TypeError, KeyError, zipfile.BadZipFile) as error:
            self.close_connection = True
            self.send(400, {"error": str(error)})
        except Exception:
            logging.exception("Failed request at %s", path)
            self.close_connection = True
            self.send(503, {"error": "The library or service is currently unavailable"})

    def do_GET(self):
        self.dispatch(self.handle_get)

    def do_POST(self):
        self.dispatch(self.handle_post)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8740)
    parser.add_argument("--demo", action="store_true", help="Local testing with synthetic fixtures only")
    parser.add_argument("--source-only", action="store_true")
    args = parser.parse_args()
    if args.demo and (os.environ.get("GP_RAZORPAY_KEY") or os.environ.get("GP_RAZORPAY_SECRET")):
        parser.error("Razorpay credentials must be absent in demo mode.")
    if args.demo and (args.bind != "127.0.0.1" or args.source_only or "GP_APP_ORIGIN" in os.environ):
        parser.error("Demo is restricted to the default loopback origin.")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    with ThreadingHTTPServer((args.bind, args.port), Handler) as server:
        server.state = State(args)
        print(f"GamesPlanet listening on {args.bind}:{args.port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
