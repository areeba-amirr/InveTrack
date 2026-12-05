"""Password hashing (Argon2id) and token primitives. No database access here."""

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import get_settings
from app.core.time import utcnow

# argon2-cffi defaults follow RFC 9106 low-memory recommendations (Argon2id).
_hasher = PasswordHasher()

# Verified against when the user does not exist, so response time does not reveal
# whether an email is registered.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))

JWT_ALGORITHM = "HS256"
JWT_ISSUER = "invtrack"
JWT_AUDIENCE = "invtrack-api"


class AuthNotConfiguredError(RuntimeError):
    pass


class InvalidTokenError(Exception):
    pass


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


# --------------------------------------------------------------------------- tokens


@dataclass(frozen=True)
class AccessClaims:
    user_id: uuid.UUID
    #: Login session (refresh-token family). Stays the same across token rotations.
    family_id: uuid.UUID


def _secret() -> str:
    settings = get_settings()
    if not settings.auth_configured:
        raise AuthNotConfiguredError("JWT_SECRET is missing or shorter than 32 characters")
    return settings.jwt_secret


def create_access_token(user_id: uuid.UUID, family_id: uuid.UUID) -> tuple[str, int]:
    """Return (jwt, expires_in_seconds)."""
    minutes = get_settings().access_token_minutes
    now = utcnow()
    payload = {
        "sub": str(user_id),
        "sid": str(family_id),
        "typ": "access",
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "iat": now,
        "nbf": now,
        "exp": now + timedelta(minutes=minutes),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(payload, _secret(), algorithm=JWT_ALGORITHM), minutes * 60


def decode_access_token(token: str) -> AccessClaims:
    try:
        payload = jwt.decode(
            token,
            _secret(),
            algorithms=[JWT_ALGORITHM],
            audience=JWT_AUDIENCE,
            issuer=JWT_ISSUER,
            options={"require": ["exp", "iat", "sub", "sid", "typ"]},
        )
        if payload.get("typ") != "access":
            raise InvalidTokenError("wrong token type")
        return AccessClaims(uuid.UUID(payload["sub"]), uuid.UUID(payload["sid"]))
    except (jwt.PyJWTError, ValueError, KeyError) as exc:
        raise InvalidTokenError(str(exc)) from exc


def new_refresh_token() -> str:
    """Opaque, high-entropy refresh token. Only its SHA-256 is stored server-side."""
    return secrets.token_urlsafe(48)


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def refresh_expiry() -> datetime:
    return utcnow() + timedelta(days=get_settings().refresh_token_days)
