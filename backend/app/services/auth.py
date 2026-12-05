"""Authentication: login, refresh-token rotation, logout, password changes.

Sessions: each successful login starts a token *family* (auth_sessions.family_id). Every
refresh rotates the refresh token: the old row is revoked ('rotated') and a new row joins
the same family. Access tokens carry the family id, and are valid only while the family has
an unrevoked, unexpired row, so logout takes effect immediately.

Reuse detection: presenting an already-rotated refresh token (outside a short grace window
for concurrent tabs) revokes the whole family, since it indicates the token was copied.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.permissions import SUPER_ADMIN, P
from app.core.security import (
    AccessClaims,
    create_access_token,
    hash_password,
    hash_refresh_token,
    new_refresh_token,
    password_needs_rehash,
    refresh_expiry,
    verify_password,
)
from app.core.time import utcnow
from app.models.identity import AuthSession, User
from app.services import audit
from app.services.audit import AuditAction
from app.services.context import Actor, RequestMeta
from app.services.errors import Unauthorized, Unprocessable

INVALID_CREDENTIALS = "Invalid email or password."
#: A rotated token presented within this window is treated as a benign race between tabs.
ROTATION_GRACE = timedelta(seconds=20)


@dataclass
class IssuedTokens:
    user: User
    family_id: uuid.UUID
    access_token: str
    expires_in: int
    refresh_token: str


def validate_password_policy(password: str, email: str | None = None) -> None:
    s = get_settings()
    if len(password) < s.password_min_length:
        raise Unprocessable(
            f"Password must be at least {s.password_min_length} characters.", field="password"
        )
    if len(password) > 128:
        raise Unprocessable("Password must be at most 128 characters.", field="password")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        raise Unprocessable("Password must contain letters and digits.", field="password")
    if email and password.lower() == email.lower():
        raise Unprocessable("Password must not be the same as the email.", field="password")


def _start_session(
    db: Session, user: User, meta: RequestMeta, family_id: uuid.UUID | None = None
) -> tuple[AuthSession, str]:
    raw = new_refresh_token()
    sess = AuthSession(
        id=uuid.uuid4(),
        user_id=user.id,
        family_id=family_id or uuid.uuid4(),
        refresh_token_hash=hash_refresh_token(raw),
        expires_at=refresh_expiry(),
        ip=meta.ip,
        user_agent=(meta.user_agent or "")[:400] or None,
    )
    db.add(sess)
    return sess, raw


def _issue(db: Session, user: User, sess: AuthSession, raw: str) -> IssuedTokens:
    access, expires_in = create_access_token(user.id, sess.family_id)
    return IssuedTokens(user, sess.family_id, access, expires_in, raw)


def revoke_family(db: Session, family_id: uuid.UUID, reason: str) -> int:
    res = db.execute(
        update(AuthSession)
        .where(AuthSession.family_id == family_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=utcnow(), revoked_reason=reason)
    )
    return int(res.rowcount or 0)  # type: ignore[attr-defined]


def revoke_all_for_user(
    db: Session, user_id: uuid.UUID, reason: str, except_family: uuid.UUID | None = None
) -> int:
    stmt = update(AuthSession).where(
        AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None)
    )
    if except_family is not None:
        stmt = stmt.where(AuthSession.family_id != except_family)
    res = db.execute(stmt.values(revoked_at=utcnow(), revoked_reason=reason))
    return int(res.rowcount or 0)  # type: ignore[attr-defined]


def login(db: Session, email: str, password: str, meta: RequestMeta) -> IssuedTokens:
    settings = get_settings()
    email = email.strip().lower()
    now = utcnow()
    user = db.scalar(select(User).where(User.email == email).with_for_update(of=User))

    if user is not None and user.locked_until is not None and user.locked_until > now:
        audit.record(
            db, action=AuditAction.LOGIN_FAILED, entity_type="user", entity_id=user.id,
            actor_id=None, meta=meta, after={"email": email, "reason": "locked"},
        )  # fmt: skip
        db.commit()
        minutes = max(1, int((user.locked_until - now).total_seconds() // 60) + 1)
        raise Unauthorized(
            f"Account temporarily locked after repeated failed sign-ins. "
            f"Try again in {minutes} minute(s)."
        )

    ok = verify_password(user.password_hash if user else None, password)
    if not ok or user is None:
        reason = "unknown_email" if user is None else "bad_password"
        if user is not None:
            user.failed_login_count += 1
            if user.failed_login_count >= settings.login_max_failed_attempts:
                user.locked_until = now + timedelta(minutes=settings.login_lockout_minutes)
                user.failed_login_count = 0
                reason = "bad_password_locked"
        audit.record(
            db, action=AuditAction.LOGIN_FAILED, entity_type="user",
            entity_id=user.id if user else None, actor_id=None, meta=meta,
            after={"email": email, "reason": reason},
        )  # fmt: skip
        db.commit()
        raise Unauthorized(INVALID_CREDENTIALS)

    if not user.is_active:
        audit.record(
            db, action=AuditAction.LOGIN_FAILED, entity_type="user", entity_id=user.id,
            actor_id=None, meta=meta, after={"email": email, "reason": "inactive"},
        )  # fmt: skip
        db.commit()
        raise Unauthorized("This account is deactivated. Contact an administrator.")

    user.failed_login_count = 0
    user.locked_until = None
    user.last_login_at = now
    if password_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    sess, raw = _start_session(db, user, meta)
    audit.record(
        db, action=AuditAction.LOGIN, entity_type="user", entity_id=user.id,
        actor_id=user.id, meta=meta, after={"session_family": str(sess.family_id)},
    )  # fmt: skip
    db.commit()
    return _issue(db, user, sess, raw)


def refresh(db: Session, raw_token: str | None, meta: RequestMeta) -> IssuedTokens:
    if not raw_token:
        raise Unauthorized("Not signed in.")
    now = utcnow()
    sess = db.scalar(
        select(AuthSession)
        .where(AuthSession.refresh_token_hash == hash_refresh_token(raw_token))
        .with_for_update(of=AuthSession)
    )
    if sess is None:
        raise Unauthorized("Session expired. Please sign in again.")

    if sess.revoked_at is not None:
        if sess.revoked_reason == "rotated" and now - sess.revoked_at > ROTATION_GRACE:
            revoked = revoke_family(db, sess.family_id, "reuse_detected")
            audit.record(
                db, action=AuditAction.TOKEN_REUSE_DETECTED, entity_type="user",
                entity_id=sess.user_id, actor_id=None, meta=meta,
                after={"session_family": str(sess.family_id), "sessions_revoked": revoked},
            )  # fmt: skip
            db.commit()
        raise Unauthorized("Session expired. Please sign in again.")

    if sess.expires_at <= now:
        raise Unauthorized("Session expired. Please sign in again.")

    user = db.get(User, sess.user_id)
    if user is None or not user.is_active:
        revoke_family(db, sess.family_id, "user_inactive")
        db.commit()
        raise Unauthorized("Session expired. Please sign in again.")

    new_sess, raw = _start_session(db, user, meta, family_id=sess.family_id)
    db.flush()
    sess.revoked_at = now
    sess.revoked_reason = "rotated"
    sess.last_used_at = now
    sess.replaced_by_id = new_sess.id
    db.commit()
    return _issue(db, user, new_sess, raw)


def logout(
    db: Session, raw_token: str | None, claims: AccessClaims | None, meta: RequestMeta
) -> None:
    """Revoke the login (token family) identified by the refresh cookie or access token."""
    family_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None
    if raw_token:
        sess = db.scalar(
            select(AuthSession).where(
                AuthSession.refresh_token_hash == hash_refresh_token(raw_token)
            )
        )
        if sess is not None:
            family_id, user_id = sess.family_id, sess.user_id
    if family_id is None and claims is not None:
        family_id, user_id = claims.family_id, claims.user_id
    if family_id is None:
        return  # nothing to revoke; logout is still "successful"
    if revoke_family(db, family_id, "logout"):
        audit.record(
            db, action=AuditAction.LOGOUT, entity_type="user", entity_id=user_id,
            actor_id=user_id, meta=meta, after={"session_family": str(family_id)},
        )  # fmt: skip
    db.commit()


def load_actor(db: Session, claims: AccessClaims) -> Actor:
    alive = db.scalar(
        select(AuthSession.id)
        .where(
            AuthSession.family_id == claims.family_id,
            AuthSession.user_id == claims.user_id,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > utcnow(),
        )
        .limit(1)
    )
    if alive is None:
        raise Unauthorized("Session expired. Please sign in again.")
    user = db.get(User, claims.user_id)
    if user is None or not user.is_active:
        raise Unauthorized("Session expired. Please sign in again.")
    return build_actor(user, claims.family_id)


def build_actor(user: User, family_id: uuid.UUID) -> Actor:
    if user.role.code == SUPER_ADMIN:
        perms = frozenset(p.value for p in P)
        all_wh = True
    else:
        known = {p.value for p in P}
        perms = frozenset(p.code for p in user.role.permissions if p.code in known)
        all_wh = user.all_warehouses
    return Actor(
        user=user,
        family_id=family_id,
        permissions=perms,
        all_warehouses=all_wh,
        warehouse_ids=frozenset(w.id for w in user.warehouses),
    )


def change_password(db: Session, actor: Actor, current: str, new: str, meta: RequestMeta) -> None:
    user = actor.user
    if not verify_password(user.password_hash, current):
        raise Unprocessable("Current password is incorrect.", field="current_password")
    if current == new:
        raise Unprocessable("New password must differ from the current one.", field="new_password")
    validate_password_policy(new, user.email)
    user.password_hash = hash_password(new)
    user.password_changed_at = utcnow()
    revoked = revoke_all_for_user(db, user.id, "password_changed", except_family=actor.family_id)
    audit.record(
        db, action=AuditAction.PASSWORD_CHANGED, entity_type="user", entity_id=user.id,
        actor_id=user.id, meta=meta, after={"other_sessions_revoked": revoked},
    )  # fmt: skip
    db.commit()
