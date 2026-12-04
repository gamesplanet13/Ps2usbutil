"""Server-side device entitlements and verified Razorpay Payment Links."""
import base64
import calendar
import hashlib
import json
import re
import secrets
import sqlite3
import time
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

PLANS = {
    "trial": ("1-hour trial", 25, 3600, 0),
    "week": ("1 week", 299, 7 * 86400, 0),
    "month": ("1 month", 999, 0, 1),
    "quarter": ("3 months", 2299, 0, 3),
    "half": ("6 months", 3999, 0, 6),
    "nine": ("9 months", 5499, 0, 9),
    "year": ("1 year", 6599, 0, 12),
    "two": ("2 years", 10499, 0, 24),
}
IST = timezone(timedelta(hours=5, minutes=30))

def new_access_key():
    token = secrets.token_hex(16).upper()
    return "GP-" + "-".join(token[i:i + 4] for i in range(0, len(token), 4))


def access_key_digest(code):
    if not isinstance(code, str) or len(code) > 100:
        raise ValueError("Enter a valid GamesPlanet access key")
    token = re.sub(r"[\s-]", "", code).upper().removeprefix("GP")
    if not re.fullmatch(r"[0-9A-F]{32}", token):
        raise ValueError("Enter a valid GamesPlanet access key")
    return hashlib.sha256(("gamesplanet-access:" + token).encode()).hexdigest()


def expiry(start, plan):
    _, _, seconds, months = PLANS[plan]
    if not months:
        return start + seconds
    date = datetime.fromtimestamp(start, IST)
    year, month = divmod(date.year * 12 + date.month - 1 + months, 12)
    return int(date.replace(year=year, month=month + 1,
                            day=min(date.day, calendar.monthrange(year, month + 1)[1])).timestamp())


class Billing:
    def __init__(self, path, key, secret):
        self.path = path
        self.registration = None
        self.credential = base64.b64encode(f"{key}:{secret}".encode()).decode() if key and secret else ""
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS devices (
                    token TEXT PRIMARY KEY, expires INTEGER NOT NULL DEFAULT 0, trial INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS access_keys (
                    digest TEXT PRIMARY KEY, id TEXT NOT NULL UNIQUE, plan TEXT NOT NULL,
                    created INTEGER NOT NULL, redeemed_by TEXT, redeemed_at INTEGER, revoked_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS orders (
                    id TEXT PRIMARY KEY, device TEXT NOT NULL, plan TEXT NOT NULL, url TEXT NOT NULL,
                    valid INTEGER NOT NULL, state TEXT NOT NULL, created INTEGER NOT NULL
                );
            """)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=20)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def digest(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def register(self):
        token = secrets.token_urlsafe(32)
        self.ensure_device(token)
        return token

    def ensure_device(self, token):
        with self.db() as db:
            db.execute("INSERT OR IGNORE INTO devices(token) VALUES (?)", (self.digest(token),))

    def status(self, token):
        with self.db() as db:
            row = db.execute("SELECT expires, trial FROM devices WHERE token=?", (self.digest(token),)).fetchone()
        if row is None:
            raise PermissionError("Open the app again to register this device")
        return {"expires": row["expires"], "trialUsed": bool(row["trial"]),
                "active": row["expires"] > time.time(), "configured": bool(self.credential)}

    def register_access_key(self, digest, plan):
        if plan not in PLANS or not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise ValueError("Invalid access key fingerprint or duration")
        key_id = digest[:16]
        with self.db() as db:
            inserted = db.execute(
                "INSERT INTO access_keys(digest, id, plan, created) VALUES (?, ?, ?, ?) ON CONFLICT(digest) DO NOTHING",
                (digest, key_id, plan, int(time.time())),
            ).rowcount
        return key_id, bool(inserted)

    def issue_access_key(self, plan):
        code = new_access_key()
        key_id, issued = self.register_access_key(access_key_digest(code), plan)
        if not issued:
            raise RuntimeError("Access key already generated. Generate a fresh key.")
        return key_id, code

    def list_access_keys(self):
        with self.db() as db:
            return db.execute(
                "SELECT id, plan, created, redeemed_at, revoked_at FROM access_keys ORDER BY created DESC, id"
            ).fetchall()

    def revoke_access_key(self, key_id):
        with self.db() as db:
            return bool(db.execute(
                "UPDATE access_keys SET revoked_at=? WHERE id=? AND redeemed_at IS NULL AND revoked_at IS NULL",
                (int(time.time()), key_id),
            ).rowcount)

    def redeem_access_key(self, token, code):
        digest = access_key_digest(code)
        identity = self.digest(token)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            now = int(time.time())
            key = db.execute(
                "SELECT plan FROM access_keys WHERE digest=? AND redeemed_at IS NULL AND revoked_at IS NULL",
                (digest,),
            ).fetchone()
            if not key:
                raise ValueError("This access key is invalid, already used, or revoked")
            account = db.execute("SELECT expires FROM devices WHERE token=?", (identity,)).fetchone()
            if account is None:
                raise PermissionError("Sign in before redeeming an access key")
            until = expiry(max(now, account["expires"]), key["plan"])
            db.execute("UPDATE devices SET expires=? WHERE token=?", (until, identity))
            db.execute("UPDATE access_keys SET redeemed_by=?, redeemed_at=? WHERE digest=?", (identity, now, digest))
            return {"expires": until}

    def razorpay(self, endpoint, payload=None):
        if not self.credential:
            raise ValueError("Razorpay is awaiting merchant setup")
        request = urllib.request.Request("https://api.razorpay.com/v1/" + endpoint,
                                         headers={"Authorization": "Basic " + self.credential,
                                                  "Content-Type": "application/json"},
                                         data=json.dumps(payload).encode() if payload is not None else None)
        with urllib.request.urlopen(request, timeout=15) as result:
            return json.load(result)

    def checkout(self, token, plan):
        if plan not in PLANS:
            raise ValueError("Unknown plan")
        status = self.status(token)
        identity = self.digest(token)
        if plan == "trial" and (status["trialUsed"] or status["active"]):
            raise ValueError("The trial is available once before an active plan on this account")
        now = int(time.time())
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            order = db.execute("SELECT * FROM orders WHERE device=? AND plan=? AND state='pending' ORDER BY created DESC LIMIT 1",
                               (identity, plan)).fetchone()
            if order:
                if order["valid"] <= now:
                    state = self.confirm_locked(db, order)["state"]
                    if state == "paid":
                        return {"id": order["id"], "paid": True, "url": order["url"]}
                else:
                    return {"id": order["id"], "url": order["url"]}
            if plan == "trial" and db.execute(
                "SELECT trial OR expires > ? FROM devices WHERE token=?", (now, identity)
            ).fetchone()[0]:
                raise ValueError("This account has already started access")
            label, price, _, _ = PLANS[plan]
            valid = now + 1800
            result = self.razorpay("payment_links", {
                "amount": price * 100, "currency": "INR", "accept_partial": False,
                "expire_by": valid, "reference_id": secrets.token_hex(16),
                "description": "GamesPlanet PS2 USB · " + label,
            })
            if not re.fullmatch(r"plink_[A-Za-z0-9]+", result.get("id", "")) or not result.get("short_url", "").startswith("https://"):
                raise ValueError("Payment provider returned an invalid link")
            db.execute("INSERT INTO orders VALUES (?, ?, ?, ?, ?, 'pending', ?)",
                       (result["id"], identity, plan, result["short_url"], valid, now))
            return {"id": result["id"], "url": result["short_url"]}

    def confirm_locked(self, db, order):
        current = db.execute("SELECT expires, trial FROM devices WHERE token=?", (order["device"],)).fetchone()
        if order["state"] != "pending":
            return {"state": order["state"], "expires": current["expires"]}
        result = self.razorpay("payment_links/" + order["id"])
        state = result.get("status")
        price = PLANS[order["plan"]][1] * 100
        if result.get("id") != order["id"]:
            raise ValueError("Payment link identity mismatch")
        if state in {"expired", "cancelled"}:
            db.execute("UPDATE orders SET state=? WHERE id=?", (state, order["id"]))
            return {"state": state, "expires": current["expires"]}
        if state != "paid":
            return {"state": "pending", "expires": current["expires"]}
        if result.get("currency") != "INR" or result.get("amount") != price or result.get("amount_paid") != price:
            raise ValueError("Payment amount mismatch")
        db.execute("UPDATE orders SET state='paid' WHERE id=?", (order["id"],))
        if self.registration:
            self.registration.payment_settled(db, order)
            return {"state": "paid", "expires": current["expires"]}
        until = expiry(max(int(time.time()), current["expires"]), order["plan"])
        db.execute("UPDATE devices SET expires=?, trial=trial OR ? WHERE token=?",
                   (until, order["plan"] == "trial", order["device"]))
        return {"state": "paid", "expires": until}

    def confirm_event(self, order_id):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            order = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
            if order and self.confirm_locked(db, order)["state"] == "pending":
                raise RuntimeError("Payment provider has not finalized the event yet")

    def confirm(self, token, order_id):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            order = db.execute("SELECT * FROM orders WHERE id=? AND device=?",
                               (order_id, self.digest(token))).fetchone()
            if not order:
                raise PermissionError("Payment link belongs to a different device")
            return self.confirm_locked(db, order)
