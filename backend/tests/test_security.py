"""Unit tests: password hashing and JWT handling (no database)."""

import uuid
from datetime import timedelta

import jwt
import pytest

from app.core import security
from app.core.security import (
    InvalidTokenError,
    create_access_token,
    decode_access_token,
    hash_password,
    hash_refresh_token,
    new_refresh_token,
    verify_password,
)
from app.core.time import utcnow


def test_password_hash_is_argon2id_and_never_plaintext() -> None:
    h = hash_password("Correct-Horse-9")
    assert h.startswith("$argon2id$")
    assert "Correct-Horse-9" not in h
    assert hash_password("Correct-Horse-9") != h  # random salt


def test_verify_password() -> None:
    h = hash_password("Correct-Horse-9")
    assert verify_password(h, "Correct-Horse-9")
    assert not verify_password(h, "correct-horse-9")
    assert not verify_password(None, "anything")  # unknown user path
    assert not verify_password("not-a-hash", "anything")


def test_access_token_round_trip() -> None:
    uid, fid = uuid.uuid4(), uuid.uuid4()
    token, expires_in = create_access_token(uid, fid)
    assert expires_in == 15 * 60
    claims = decode_access_token(token)
    assert claims.user_id == uid
    assert claims.family_id == fid


def test_tampered_token_rejected() -> None:
    token, _ = create_access_token(uuid.uuid4(), uuid.uuid4())
    head, payload, sig = token.split(".")
    with pytest.raises(InvalidTokenError):
        decode_access_token(f"{head}.{payload}.{sig[::-1]}")


def test_token_signed_with_other_secret_rejected() -> None:
    forged = jwt.encode(
        {"sub": str(uuid.uuid4()), "sid": str(uuid.uuid4()), "typ": "access",
         "iss": security.JWT_ISSUER, "aud": security.JWT_AUDIENCE,
         "iat": utcnow(), "exp": utcnow() + timedelta(minutes=5)},
        "some-other-secret-that-is-long-enough-123456",
        algorithm="HS256",
    )  # fmt: skip
    with pytest.raises(InvalidTokenError):
        decode_access_token(forged)


def test_expired_token_rejected() -> None:
    from app.core.config import get_settings

    expired = jwt.encode(
        {"sub": str(uuid.uuid4()), "sid": str(uuid.uuid4()), "typ": "access",
         "iss": security.JWT_ISSUER, "aud": security.JWT_AUDIENCE,
         "iat": utcnow() - timedelta(hours=1), "exp": utcnow() - timedelta(minutes=1)},
        get_settings().jwt_secret,
        algorithm="HS256",
    )  # fmt: skip
    with pytest.raises(InvalidTokenError):
        decode_access_token(expired)


def test_refresh_tokens_are_random_and_stored_hashed() -> None:
    a, b = new_refresh_token(), new_refresh_token()
    assert a != b and len(a) >= 60
    assert hash_refresh_token(a) != a and len(hash_refresh_token(a)) == 64
