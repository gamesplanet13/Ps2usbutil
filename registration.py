"""Owner approval queue, access keys and registration details."""
import hmac
import re
import secrets
import time

from billing import PLANS, access_key_digest, expiry


class Registration:
    def __init__(self, billing, signing):
        self.billing, self.signing = billing, signing
        with billing.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS account_emails (owner TEXT PRIMARY KEY, email TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS registrations (
                  id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL, email TEXT NOT NULL,
                  mobile TEXT NOT NULL, key_digest TEXT NOT NULL, plan TEXT NOT NULL, status TEXT NOT NULL,
                  submitted INTEGER NOT NULL, reviewed INTEGER
                );
                CREATE UNIQUE INDEX IF NOT EXISTS queued_key ON registrations(key_digest)
                  WHERE status = 'pending';
                CREATE UNIQUE INDEX IF NOT EXISTS queued_account ON registrations(owner)
                  WHERE status = 'pending';
                CREATE TABLE IF NOT EXISTS payment_keys (
                  payment TEXT PRIMARY KEY, owner TEXT NOT NULL, digest TEXT NOT NULL
                );
            """)

    def account_email(self, token, email):
        with self.billing.db() as db:
            db.execute("INSERT INTO account_emails VALUES (?, ?) ON CONFLICT(owner) DO UPDATE SET email=excluded.email",
                       (self.billing.digest(token), email))

    def status(self, token):
        owner = self.billing.digest(token)
        with self.billing.db() as db:
            latest = db.execute(
                "SELECT id, status FROM registrations WHERE owner=? ORDER BY rowid DESC LIMIT 1", (owner,)
            ).fetchone()
            approved = db.execute(
                "SELECT 1 FROM registrations WHERE owner=? AND status='approved' LIMIT 1", (owner,)
            ).fetchone()
            profile = db.execute("SELECT email FROM account_emails WHERE owner=?", (owner,)).fetchone()
            unused = db.execute("""
                SELECT p.payment FROM payment_keys p JOIN access_keys k ON k.digest=p.digest
                WHERE p.owner=? AND k.redeemed_at IS NULL AND k.revoked_at IS NULL
                  AND NOT EXISTS (SELECT 1 FROM registrations r WHERE r.key_digest=p.digest AND r.status='pending')
                ORDER BY p.rowid DESC LIMIT 1
            """, (owner,)).fetchone()
        return {"registration": latest["status"] if latest else "new", "requestId": latest["id"] if latest else "",
                "approved": bool(approved), "email": profile["email"] if profile else "",
                "paymentKey": self.payment_code(unused["payment"]) if unused else ""}

    def payment_code(self, order):
        token = hmac.new(self.signing, ("payment-access-key:" + order).encode(), "sha256").hexdigest()[:32].upper()
        return "GP-" + "-".join(token[i:i + 4] for i in range(0, len(token), 4))

    def payment_settled(self, db, order):
        digest = access_key_digest(self.payment_code(order["id"]))
        db.execute("INSERT INTO access_keys(digest, id, plan, created) VALUES (?, ?, ?, ?)",
                   (digest, digest[:16], order["plan"], int(time.time())))
        db.execute("INSERT INTO payment_keys VALUES (?, ?, ?)", (order["id"], order["device"], digest))
        if order["plan"] == "trial":
            db.execute("UPDATE devices SET trial=1 WHERE token=?", (order["device"],))

    def submit(self, token, payload):
        owner = self.billing.digest(token)
        name, email, mobile = (payload.get(k, "") for k in ("name", "email", "mobile"))
        if not all(isinstance(field, str) for field in (name, email, mobile)):
            raise ValueError("Enter your name, email and mobile number")
        name, email = " ".join(name.split()), email.strip().lower()
        mobile = re.sub(r"[\s()-]", "", mobile)
        if not 2 <= len(name) <= 100 or len(email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
            raise ValueError("Enter a valid name and email")
        if not re.fullmatch(r"\+?[0-9]{10,15}", mobile):
            raise ValueError("Enter a valid mobile number")
        if len(mobile) == 10:
            mobile = "+91" + mobile
        digest = access_key_digest(payload.get("code"))
        with self.billing.db() as db:
            db.execute("BEGIN IMMEDIATE")
            verified = db.execute("SELECT email FROM account_emails WHERE owner=?", (owner,)).fetchone()
            if not verified or verified["email"] != email:
                raise ValueError("Use the email address of your signed-in Google account")
            previous = db.execute("SELECT id, key_digest FROM registrations WHERE owner=? AND status='pending'", (owner,)).fetchone()
            if previous:
                if previous["key_digest"] == digest:
                    return {"id": previous["id"], "status": "pending"}
                raise ValueError("Your previous registration is awaiting approval")
            key = db.execute("""
                SELECT k.plan FROM access_keys k LEFT JOIN payment_keys p ON p.digest=k.digest
                WHERE k.digest=? AND k.redeemed_at IS NULL AND k.revoked_at IS NULL
                AND (p.owner IS NULL OR p.owner=?)
                AND NOT EXISTS (SELECT 1 FROM registrations r WHERE r.key_digest=k.digest AND r.status='pending')
            """, (digest, owner)).fetchone()
            if not key:
                raise ValueError("This key is unavailable, already used, or awaiting review")
            reference = secrets.token_hex(8)
            db.execute("""INSERT INTO registrations
                          (id, owner, name, email, mobile, key_digest, plan, status, submitted)
                          VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)""",
                       (reference, owner, name, email, mobile, digest, key["plan"], int(time.time())))
        return {"id": reference, "status": "pending"}

    def queue(self, state):
        if state not in {"pending", "approved", "rejected"}:
            raise ValueError("Unknown registration status")
        with self.billing.db() as db:
            rows = db.execute("""
                SELECT id, name, email, mobile, plan, submitted, reviewed,
                  EXISTS(SELECT 1 FROM payment_keys p WHERE p.digest=r.key_digest) AS paid
                FROM registrations r WHERE status=? ORDER BY submitted DESC, id DESC LIMIT 200
            """, (state,)).fetchall()
        return [dict(row) for row in rows]

    def review(self, reference, action):
        if action not in {"approved", "rejected"}:
            raise ValueError("Unknown approval decision")
        with self.billing.db() as db:
            db.execute("BEGIN IMMEDIATE")
            registration = db.execute("SELECT * FROM registrations WHERE id=?", (reference,)).fetchone()
            if not registration or registration["status"] != "pending":
                raise ValueError("This registration has already been reviewed")
            now = int(time.time())
            if action == "approved":
                owner, digest = registration["owner"], registration["key_digest"]
                used = db.execute("""UPDATE access_keys SET redeemed_by=?, redeemed_at=?
                                     WHERE digest=? AND redeemed_at IS NULL AND revoked_at IS NULL""",
                                  (owner, now, digest)).rowcount
                if used != 1:
                    raise ValueError("This key has been revoked or used. Reject the pending request to let the customer submit another.")
                account = db.execute("SELECT expires FROM devices WHERE token=?", (owner,)).fetchone()
                until = expiry(max(now, account["expires"]), registration["plan"])
                db.execute("UPDATE devices SET expires=? WHERE token=?", (until, owner))
            db.execute("UPDATE registrations SET status=?, reviewed=? WHERE id=?", (action, now, reference))
        return {"status": action}
