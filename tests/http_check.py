"""Smoke test actual HTTP endpoints with an isolated, generated ISO fixture."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from fixture import make_iso

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "http://127.0.0.1:18740"


def request(path, payload=None, token="", extra=None):
    headers = {"Origin": ORIGIN, **(extra or {})}
    if token:
        headers["Authorization"] = "Bearer " + token
    if payload is not None:
        headers["Content-Type"] = "application/json"
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(ORIGIN + path, headers=headers, data=data)
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            body = response.read()
            return response.status, json.loads(body) if "application/json" in response.headers["Content-Type"] else body, response.headers
    except urllib.error.HTTPError as response:
        return response.code, json.load(response), response.headers


def main():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        library = root / "library"
        library.mkdir()
        source = make_iso(root / "game.iso")
        with zipfile.ZipFile(library / "Tekken 5.zip", "w") as output:
            output.write(source, "game.iso")
        mirror = root / "selector.html"
        mirror.write_text("const games = " + (ROOT / "catalog.seed.json").read_text())
        env = dict(os.environ, GP_PRIMARY=str(library), GP_DATA=str(root / "state"), GP_CATALOG_URL=mirror.as_uri())
        proc = subprocess.Popen([sys.executable, "server.py", "--demo", "--port", "18740"], env=env, cwd=ROOT)
        try:
            for _ in range(50):
                try:
                    assert request("/")[0] == 200
                    break
                except OSError:
                    time.sleep(.05)
            assert len(request("/api/catalog")[1]["games"]) == 776
            assert request("/api/libraries")[0] == 403
            a = request("/api/register", {})[1]["token"]
            b = request("/api/register", {})[1]["token"]
            result = subprocess.run(
                [sys.executable, "manage_access_keys.py", "--data-dir", str(root / "state"), "issue", "trial"],
                cwd=ROOT, capture_output=True, text=True, check=True,
            )
            code = next(line.removeprefix("Customer access key: ") for line in result.stdout.splitlines()
                        if line.startswith("Customer access key: "))
            assert request("/api/redeem-key", {"code": code})[0] == 403
            assert request("/api/redeem-key", {"code": code}, a, {"Origin": "https://invalid.example"})[0] == 403
            assert request("/api/redeem-key", {"code": code}, a)[0] == 200
            assert request("/api/status", token=a)[1]["active"]
            assert request("/api/redeem-key", {"code": code}, b)[0] == 400
            assert not request("/api/status", token=b)[1]["active"]
            assert request("/api/libraries", token=a)[1]["primary"] == ["tekken5"]
            created = request("/api/prepare", {"name": "Tekken 5.iso", "source": "primary"}, a)
            assert created[0] == 200, created[:2]
            job = created[1]["id"]
            assert request("/api/job/" + job, token=b)[0] == 403
            for _ in range(40):
                metadata = request("/api/job/" + job, token=a)[1]
                if metadata.get("ready"):
                    break
                time.sleep(.025)
            assert metadata["serial"] == "SLUS_123.45", metadata
            status, body, headers = request("/api/bytes/" + job, token=a, extra={"Range": "bytes=0-49151"})
            assert status == 206 and body == source.read_bytes()
            assert hashlib.sha256(body).hexdigest() == headers["X-Chunk-SHA256"] == metadata["sha256"]
            assert request("/api/bytes/" + job, token=a, extra={"Range": "bytes=0-49152"})[0] == 400
            assert request("/api/register", {}, extra={"Origin": "https://invalid.example"})[0] == 403
            assert request("/webhooks/razorpay", {"event": "payment_link.paid"})[0] == 403
            print("HTTP check passed for one-time key redemption, catalog, origin, job ownership, ISO/ZIP, ranges, checksums and webhook rejection.")
        finally:
            proc.terminate()
            proc.wait(timeout=5)


if __name__ == "__main__":
    main()
