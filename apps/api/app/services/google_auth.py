"""Verify a Google ID token (the `credential` from Google Identity Services).

The browser gets a signed ID token from Google; the API checks it here: the
RS256 signature against Google's published keys, the audience (our client id),
the issuer, the expiry, and that Google has verified the email address. No
client secret is involved: this is the ID-token flow, not the OAuth code flow.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Any

import jwt

GOOGLE_CERTS = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = ("accounts.google.com", "https://accounts.google.com")


class GoogleTokenError(ValueError):
    """The token is not a valid Google ID token for this app."""


@lru_cache(maxsize=1)
def jwks_client() -> jwt.PyJWKClient:
    # Keys are cached in the client and refetched when Google rotates them (unknown kid).
    return jwt.PyJWKClient(GOOGLE_CERTS, cache_keys=True, lifespan=3600)


def verify_id_token(token: str, client_id: str, keys: Any = None) -> dict[str, Any]:
    """The token's claims if it is valid for this client id; GoogleTokenError otherwise.
    `keys` is a PyJWKClient-like object (get_signing_key_from_jwt), for tests."""
    if not client_id:
        raise GoogleTokenError("Google sign-in is not configured.")
    try:
        signing_key = (keys or jwks_client()).get_signing_key_from_jwt(token)
        claims = jwt.decode(token, signing_key.key, algorithms=["RS256"], audience=client_id, leeway=60,
                            options={"require": ["exp", "iat", "iss", "aud", "sub"]})
    except jwt.PyJWTError as exc:
        raise GoogleTokenError(f"Invalid Google token: {exc}") from exc
    if claims.get("iss") not in GOOGLE_ISSUERS:
        raise GoogleTokenError("Invalid Google token: wrong issuer.")
    if not claims.get("email") or claims.get("email_verified") not in (True, "true"):
        raise GoogleTokenError("This Google account has no verified email address.")
    return claims
