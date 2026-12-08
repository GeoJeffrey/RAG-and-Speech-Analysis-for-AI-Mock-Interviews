"""Google sign-in: ID-token checks (apps/api/app/services/google_auth.py) and POST /auth/google.
Tokens are signed here with a test RSA key; no request goes to Google."""
import asyncio
import os
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("cryptography")
pytest.importorskip("fastapi")
pytest.importorskip("aiosqlite")

import jwt  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))

CLIENT_ID = "1234-test.apps.googleusercontent.com"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeKeys:
    """Stands in for PyJWKClient: returns the test key's public half."""

    class _Key:
        key = KEY.public_key()

    def get_signing_key_from_jwt(self, token):
        return self._Key()


def token(key=KEY, **override) -> str:
    now = int(time.time())
    claims = {"iss": "https://accounts.google.com", "aud": CLIENT_ID, "sub": "1098765", "iat": now,
              "exp": now + 3600, "email": "Asha.Kumar@gmail.com", "email_verified": True, "name": "Asha Kumar"}
    claims.update(override)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "test"})


def test_a_valid_token_gives_its_claims():
    from app.services.google_auth import verify_id_token

    claims = verify_id_token(token(), CLIENT_ID, keys=FakeKeys())
    assert claims["email"] == "Asha.Kumar@gmail.com" and claims["sub"] == "1098765"


@pytest.mark.parametrize("bad, why", [
    ({"key": OTHER_KEY}, "signature"),
    ({"aud": "someone-else.apps.googleusercontent.com"}, "audience"),
    ({"iss": "https://evil.example.com"}, "issuer"),
    ({"exp": int(time.time()) - 3600}, "expired"),
    ({"email_verified": False}, "verified email"),
    ({"email": None}, "verified email"),
])
def test_invalid_tokens_are_refused(bad, why):
    from app.services.google_auth import GoogleTokenError, verify_id_token

    with pytest.raises(GoogleTokenError) as err:
        verify_id_token(token(**bad), CLIENT_ID, keys=FakeKeys())
    assert why in str(err.value).lower() or why == "signature"
    with pytest.raises(GoogleTokenError):
        verify_id_token(token(), "", keys=FakeKeys())            # not configured


@pytest.fixture
def client(tmp_path, monkeypatch):
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{tmp_path}/test.db"
    os.environ["STORAGE_DIR"] = str(tmp_path / "storage")
    os.environ["JWT_SECRET"] = "test-secret-" + "x" * 40
    os.environ["AUTH_RATE_PER_MINUTE"] = "1000"
    os.environ.pop("REDIS_URL", None)
    for mod in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[mod]

    def make(google_client_id: str):
        os.environ["GOOGLE_CLIENT_ID"] = google_client_id
        from app.settings import get_settings
        get_settings.cache_clear()
        import httpx
        from app.db import Base, engine
        from app.main import app
        from app.services import google_auth
        monkeypatch.setattr(google_auth, "jwks_client", lambda: FakeKeys())

        async def setup():
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)

        asyncio.run(setup())
        return lambda: httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

    yield make
    os.environ.pop("GOOGLE_CLIENT_ID", None)
    os.environ.pop("AUTH_RATE_PER_MINUTE", None)


def test_hidden_and_refused_when_not_configured(client):
    make = client("")

    async def flow():
        async with make() as c:
            assert (await c.get("/auth/config")).json() == {"google_client_id": None}
            r = await c.post("/auth/google", json={"credential": token(), "consent": True})
            assert r.status_code == 404
    asyncio.run(flow())


def test_sign_up_sign_in_and_linking_by_email(client):
    make = client(CLIENT_ID)

    async def flow():
        async with make() as c:
            assert (await c.get("/auth/config")).json() == {"google_client_id": CLIENT_ID}

            # A new Google user must accept the data notice, as with email sign-up.
            r = await c.post("/auth/google", json={"credential": token()})
            assert r.status_code == 409 and "Create an account" in r.json()["detail"]
            r = await c.post("/auth/google", json={"credential": token(), "consent": True})
            assert r.status_code == 200, r.text
            me = (await c.get("/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"})).json()
            assert me["email"] == "asha.kumar@gmail.com" and me["name"] == "Asha Kumar"

            # Next time no consent flag is needed; the same account is used.
            r2 = await c.post("/auth/google", json={"credential": token()})
            me2 = (await c.get("/me", headers={"Authorization": f"Bearer {r2.json()['access_token']}"})).json()
            assert me2["id"] == me["id"]
            # The Google-only account has no password to sign in with.
            r = await c.post("/auth/login", json={"email": "asha.kumar@gmail.com", "password": "anything123"})
            assert r.status_code == 401

            # An email/password account with the same (Google-verified) address is signed in, not duplicated.
            reg = await c.post("/auth/register", json={"email": "ravi@example.com", "password": "password123",
                                                       "consent": True})
            ravi = (await c.get("/me", headers={"Authorization": f"Bearer {reg.json()['access_token']}"})).json()
            g = await c.post("/auth/google", json={"credential": token(email="Ravi@example.com", sub="2")})
            via_google = (await c.get("/me", headers={"Authorization": f"Bearer {g.json()['access_token']}"})).json()
            assert via_google["id"] == ravi["id"]

            # Forged or foreign tokens are refused.
            r = await c.post("/auth/google", json={"credential": token(key=OTHER_KEY), "consent": True})
            assert r.status_code == 401
            r = await c.post("/auth/google", json={"credential": token(aud="other"), "consent": True})
            assert r.status_code == 401
    asyncio.run(flow())
