import json
import tempfile
import time
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from billing import Billing, IST, PLANS, access_key_digest, expiry
from images import ImageError, Library, inspect_iso, key, sha256
from fixture import make_iso


class Core(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_iso_and_zip_validation(self):
        title = "Tekken 5.iso"
        raw = make_iso(self.root / title)
        self.assertEqual(inspect_iso(raw), "SLUS_123.45")
        archive = self.root / "Tekken 5.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as target:
            target.write(raw, "../unknown.iso")
        library = Library(self.root, self.root / "archive.json", self.root / "refs.json", self.root / "stage")
        self.assertEqual(library.index()[0][key(title)], raw)
        self.assertEqual(library.prepare(title, archive, "primary")["health"], "structural")
        digest = sha256(raw)
        (self.root / "refs.json").write_text(json.dumps({title: {"sha256": digest}}))
        self.assertEqual(library.prepare(title, archive, "primary")["health"], "verified")
        changed = bytearray(raw.read_bytes())
        changed[-1] = 123
        raw.write_bytes(changed)
        self.assertEqual(library.prepare(title, raw, "primary")["health"], "hash_mismatch")
        raw.write_bytes(changed[:40000])
        with self.assertRaises(ImageError):
            inspect_iso(raw)

    def test_plan_prices_and_expiry_math(self):
        self.assertEqual([p[1] for p in PLANS.values()], [25, 299, 999, 2299, 3999, 5499, 6599, 10499])
        start = int(datetime(2026, 1, 31, 13, 0, tzinfo=IST).timestamp())
        self.assertEqual(expiry(start, "trial"), start + 3600)
        self.assertEqual(datetime.fromtimestamp(expiry(start, "month"), IST).day, 28)

    def test_entitlement_belongs_to_account_and_is_idempotent(self):
        billing = Billing(self.root / "billing.sqlite", "test", "secret")
        owner = billing.register()
        other = billing.register()
        def gateway(path, payload=None):
            if payload:
                self.assertEqual(payload["amount"], 2500)
                return {"id": "plink_test", "short_url": "https://example.test/pay"}
            return {"id": "plink_test", "status": "paid", "currency": "INR", "amount_paid": 2500, "amount": 2500}
        with patch.object(billing, "razorpay", side_effect=gateway):
            order = billing.checkout(owner, "trial")
            duplicate = billing.checkout(owner, "trial")
            self.assertEqual(order, duplicate)
            self.assertFalse(billing.status(owner)["active"])
            with self.assertRaises(PermissionError):
                billing.confirm(other, order["id"])
            first = billing.confirm(owner, order["id"])
            self.assertEqual(first, billing.confirm(owner, order["id"]))
            billing.confirm_event(order["id"])
            self.assertTrue(billing.status(owner)["active"])
            self.assertFalse(billing.status(other)["active"])
            with self.assertRaises(ValueError):
                billing.checkout(owner, "trial")

    def test_access_key_is_claimed_by_only_one_account(self):
        billing = Billing(self.root / "billing.sqlite", "", "")
        accounts = [billing.register(), billing.register()]
        key_id, code = billing.issue_access_key("trial")
        with billing.db() as db:
            record = db.execute("SELECT digest FROM access_keys WHERE id=?", (key_id,)).fetchone()
        self.assertEqual(record["digest"], access_key_digest(code))

        def claim(token):
            try:
                return billing.redeem_access_key(token, " " + code.lower().replace("-", " ") + " ")
            except ValueError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(claim, accounts))
        self.assertEqual(sum(result is not None for result in results), 1)
        self.assertEqual([billing.status(t)["active"] for t in accounts], [bool(r) for r in results])
        self.assertFalse(billing.revoke_access_key(key_id))
        self.assertEqual(billing.register_access_key(access_key_digest(code), "trial"), (key_id, False))

    def test_key_extension_and_unused_revocation(self):
        billing = Billing(self.root / "billing.sqlite", "", "")
        account = billing.register()
        _, code = billing.issue_access_key("week")
        first = billing.redeem_access_key(account, code)["expires"]
        self.assertTrue(int(time.time()) + 604798 <= first <= int(time.time()) + 604800)
        _, second_code = billing.issue_access_key("trial")
        second = billing.redeem_access_key(account, second_code)["expires"]
        self.assertEqual(second, first + 3600)
        unused, revoked_code = billing.issue_access_key("month")
        self.assertTrue(billing.revoke_access_key(unused))
        with self.assertRaises(ValueError):
            billing.redeem_access_key(account, revoked_code)
        self.assertEqual(billing.status(account)["expires"], second)


if __name__ == "__main__":
    unittest.main()
