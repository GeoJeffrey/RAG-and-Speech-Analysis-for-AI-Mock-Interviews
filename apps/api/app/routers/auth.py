from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..models import User
from ..schemas import GoogleIn, LoginIn, RefreshIn, RegisterIn, TokenOut
from ..security import auth_rate_limit, decode_token, hash_password, issue_tokens, verify_password
from ..services import google_auth
from ..settings import get_settings

router = APIRouter(prefix="/auth", tags=["auth"], dependencies=[Depends(auth_rate_limit)])
# Read by the sign-in page on every visit, so it is not rate limited.
public = APIRouter(prefix="/auth", tags=["auth"])


@public.get("/config")
async def auth_config() -> dict:
    """Which sign-in methods the web app should offer."""
    return {"google_client_id": get_settings().google_client_id or None}


@router.post("/register", response_model=TokenOut, status_code=status.HTTP_201_CREATED)
async def register(body: RegisterIn, db: AsyncSession = Depends(get_db)) -> dict:
    if not body.consent:
        raise HTTPException(400, "Please accept the data notice to create an account.")
    email = body.email.lower()
    if await db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(409, "An account with this email already exists.")
    user = User(email=email, password_hash=hash_password(body.password), name=body.name,
                consented_at=datetime.now(timezone.utc))
    db.add(user)
    await db.commit()
    return issue_tokens(user.id)


@router.post("/login", response_model=TokenOut)
async def login(body: LoginIn, db: AsyncSession = Depends(get_db)) -> dict:
    user = (await db.execute(select(User).where(User.email == body.email.lower()))).scalar_one_or_none()
    # Same message whether the email exists or not, so accounts cannot be probed.
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong email or password.")
    return issue_tokens(user.id)


@router.post("/refresh", response_model=TokenOut)
async def refresh(body: RefreshIn, db: AsyncSession = Depends(get_db)) -> dict:
    user_id = decode_token(body.refresh_token, "refresh")
    if await db.get(User, user_id) is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Account no longer exists.")
    return issue_tokens(user_id)


@router.post("/google", response_model=TokenOut)
async def google(body: GoogleIn, db: AsyncSession = Depends(get_db)) -> dict:
    """Sign in (or sign up) with a Google ID token. An existing account with the same, Google-verified
    email is signed in; a new one needs the data notice accepted, as with email sign-up."""
    client_id = get_settings().google_client_id
    if not client_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Google sign-in is not enabled on this server.")
    try:
        claims = google_auth.verify_id_token(body.credential, client_id)
    except google_auth.GoogleTokenError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc
    email = claims["email"].lower()
    user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if user is None:
        if not body.consent:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                "There is no account for this Google address yet. Choose \"Create an account\", "
                                "accept the data notice, then continue with Google.")
        # No password: this account signs in with Google only.
        user = User(email=email, password_hash=None, name=(claims.get("name") or "")[:200],
                    consented_at=datetime.now(timezone.utc))
        db.add(user)
        await db.commit()
    return issue_tokens(user.id)
