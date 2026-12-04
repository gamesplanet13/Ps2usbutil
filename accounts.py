"""Google sign-in for a single redeemable trial per customer account."""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import urllib.request
from http.cookies import SimpleCookie
from urllib.parse import urlencode


class Accounts:
    def __init__(self, origin):
        self.origin = origin
        self.client = os.environ.get("GP_GOOGLE_CLIENT", "")
        self.secret = os.environ.get("GP_GOOGLE_SECRET", "")
        self.signing = os.environ.get("GP_ACCOUNT_KEY", "").encode()
        self.enabled = bool(self.client and self.secret and len(self.signing) >= 32 and origin.startswith("https://"))

    def sign(self, payload):
        return hmac.new(self.signing, payload.encode(), hashlib.sha256).hexdigest()

    def ticket(self, value, lifespan):
        payload = value + "." + str(int(time.time()) + lifespan)
        return payload + "." + self.sign(payload)

    def validate(self, ticket):
        try:
            value, until, signature = ticket.split(".")
            if int(until) >= time.time() and hmac.compare_digest(self.sign(value + "." + until), signature):
                return value
        except ValueError:
            pass
        return ""

    @staticmethod
    def cookie(request, name):
        cookie = SimpleCookie(request.headers.get("Cookie", ""))
        return cookie[name].value if name in cookie else ""

    @staticmethod
    def set_cookie(name, value, lifespan):
        return f"{name}={value}; Path=/; Max-Age={lifespan}; Secure; HttpOnly; SameSite=Lax"

    def login(self):
        if not self.enabled:
            raise ValueError("Google sign-in is awaiting store setup")
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(56)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        ticket = self.ticket(state + "~" + verifier, 600)
        query = urlencode({"client_id": self.client, "redirect_uri": self.origin + "/auth/return",
                           "scope": "openid email", "response_type": "code", "state": state,
                           "code_challenge": challenge, "code_challenge_method": "S256"})
        return "https://accounts.google.com/o/oauth2/v2/auth?" + query, self.set_cookie("gp_flow", ticket, 600)

    def finish(self, request, query):
        if not self.enabled:
            raise PermissionError("Google sign-in is unavailable")
        ticket = self.validate(self.cookie(request, "gp_flow"))
        state, separator, verifier = ticket.partition("~")
        if not separator or not hmac.compare_digest(state, query.get("state", [""])[0]):
            raise PermissionError("Sign-in session expired. Start again.")
        code = query.get("code", [""])[0]
        if not code:
            raise PermissionError("Google sign-in was cancelled")
        exchange = urllib.request.Request("https://oauth2.googleapis.com/token", data=urlencode({
            "code": code, "client_id": self.client, "client_secret": self.secret,
            "code_verifier": verifier, "grant_type": "authorization_code",
            "redirect_uri": self.origin + "/auth/return",
        }).encode(), headers={"Content-Type": "application/x-www-form-urlencoded"})
        with urllib.request.urlopen(exchange, timeout=15) as response:
            credential = json.load(response)["access_token"]
        profile = urllib.request.Request("https://openidconnect.googleapis.com/v1/userinfo",
                                         headers={"Authorization": "Bearer " + credential})
        with urllib.request.urlopen(profile, timeout=15) as response:
            user = json.load(response)
        subject, email = user["sub"], user.get("email", "").strip().lower()
        if not user.get("email_verified") or not email or len(email) > 254:
            raise PermissionError("Sign in with a verified Google email")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", subject):
            raise ValueError("Google did not return an account identifier")
        # Never store the Google token. Derive a stable, pseudonymous billing identity.
        identity = base64.urlsafe_b64encode(bytes.fromhex(self.sign("google:" + subject))).decode().rstrip("=")
        return identity, email, self.set_cookie("gp_session", self.ticket(identity, 30 * 86400), 30 * 86400)

    def session(self, request):
        return self.validate(self.cookie(request, "gp_session")) if self.enabled else ""
