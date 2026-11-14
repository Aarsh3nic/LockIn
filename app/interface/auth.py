"""JWT handling (interface layer = the 'door').

Authentication happens here (who is calling?).
Authorization (may they do THIS to THAT object?) happens in the domain service.
"""
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

ALGORITHM = "HS256"
bearer_scheme = HTTPBearer(auto_error=False, description="JWT from POST /auth/login")


class AuthError(Exception):
    """Missing / malformed / forged / expired token -> HTTP 401."""


def create_token(user_id: str, role: str, secret: str, expire_minutes: int) -> tuple[str, int]:
    now = datetime.now(timezone.utc)
    payload = {"sub": user_id, "role": role, "iat": now,
               "exp": now + timedelta(minutes=expire_minutes)}
    return jwt.encode(payload, secret, algorithm=ALGORITHM), expire_minutes * 60


def decode_token(token: str, secret: str) -> str:
    try:
        payload = jwt.decode(
            token, secret,
            algorithms=[ALGORITHM],            # pinned: blocks the "alg: none" forgery trick
            options={"require": ["exp", "sub"]})
    except jwt.PyJWTError as exc:
        raise AuthError("Invalid or expired token") from exc
    return str(payload["sub"])


def current_user_id(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> str:
    """FastAPI dependency: returns the authenticated user's id (from the token only)."""
    if credentials is None:
        raise AuthError("Missing bearer token")
    return decode_token(credentials.credentials, request.app.state.settings.jwt_secret)
