"""MAAP offline token -> short-lived access token. Tokens never go into messages or reprs."""
import os
import time

import requests

IAM_URL = "https://iam.maap.eo.esa.int/realms/esa-maap/protocol/openid-connect/token"
# ESA's public client value, published on its knowledge-base page "Using the long
# lasting token to access and download data" (portal.maap.eo.esa.int). Not a user secret.
CLIENT_SECRET = "p1eL7uonXs6MDxtGbgKdPVRAmnGxHpVE"
RETRIES = 3
RETRY_DELAY = 2.0  # seconds; tests set 0
MARGIN = 60  # refresh when fewer seconds than this remain

HINT = "Get a new token at https://portal.maap.eo.esa.int (offline tokens expire after 90 days)."


class AuthError(Exception):
    pass


class NoAnswer(AuthError):
    """MAAP's login does not answer now: worth another try later."""


class Token:
    def __init__(self, offline, url=None, clock=time.monotonic):
        self._offline = offline
        self._url = url or os.environ.get("BPSRUN_IAM_URL") or IAM_URL
        self._clock = clock
        self._access = None
        self._expires = 0.0

    def __repr__(self):
        return "Token(<hidden>)"

    def invalidate(self):
        self._access = None

    def bearer(self):
        if self._access is None or self._expires - self._clock() < MARGIN:
            self._exchange()
        return self._access

    def _exchange(self):
        data = {
            "grant_type": "refresh_token",
            "client_id": "offline-token",
            "client_secret": CLIENT_SECRET,
            "scope": "offline_access openid",
            "refresh_token": self._offline,
        }
        for attempt in range(RETRIES):
            if attempt:
                time.sleep(RETRY_DELAY)
            try:
                r = requests.post(self._url, data=data, timeout=30)
            except requests.RequestException:
                last = "MAAP IAM could not be reached. Check your internet connection."
                continue
            if r.status_code == 429 or r.status_code >= 500:
                last = f"MAAP IAM returned HTTP {r.status_code}. Try again later."
                continue
            break
        else:
            raise NoAnswer(last) from None
        if r.status_code != 200:
            raise AuthError(f"Your MAAP token is invalid or expired (HTTP {r.status_code}). {HINT}") from None
        try:
            body = r.json()
            self._access, expires_in = body["access_token"], float(body["expires_in"])
        except (ValueError, KeyError, TypeError):
            raise AuthError("MAAP IAM sent an unexpected reply.") from None
        self._expires = self._clock() + expires_in
