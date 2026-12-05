"""Request-scoped dependencies: DB session, request metadata, authentication, RBAC, writes."""

import ipaddress
import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.logging import request_id_var
from app.core.permissions import P
from app.core.security import (
    AccessClaims,
    AuthNotConfiguredError,
    InvalidTokenError,
    decode_access_token,
)
from app.db.session import get_db
from app.services import auth as auth_service
from app.services.context import Actor, RequestMeta
from app.services.errors import Forbidden, ServiceUnavailable, Unauthorized
from app.services.idempotency import WriteContext, request_fingerprint

DbSession = Annotated[Session, Depends(get_db)]


def _client_ip(request: Request) -> str | None:
    host = request.client.host if request.client else None
    try:
        return str(ipaddress.ip_address(host)) if host else None
    except ValueError:
        return None  # not an IP (e.g. unix socket, test client): store nothing


def get_request_meta(request: Request) -> RequestMeta:
    rid = request_id_var.get()
    return RequestMeta(
        request_id=None if rid == "-" else rid,
        ip=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )


Meta = Annotated[RequestMeta, Depends(get_request_meta)]


def _bearer(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


def optional_claims(request: Request) -> AccessClaims | None:
    token = _bearer(request)
    if token is None:
        return None
    try:
        return decode_access_token(token)
    except (InvalidTokenError, AuthNotConfiguredError):
        return None


def get_actor(request: Request, db: DbSession) -> Actor:
    token = _bearer(request)
    if token is None:
        raise Unauthorized("Not signed in.")
    try:
        claims = decode_access_token(token)
    except AuthNotConfiguredError as exc:
        raise ServiceUnavailable("Authentication is not configured on the server.") from exc
    except InvalidTokenError as exc:
        raise Unauthorized("Session expired. Please sign in again.") from exc
    return auth_service.load_actor(db, claims)


CurrentActor = Annotated[Actor, Depends(get_actor)]


def require(*permissions: P) -> Callable[[Actor], Actor]:
    """Dependency: the signed-in user must hold ALL listed permissions."""

    def checker(actor: CurrentActor) -> Actor:
        missing = [p for p in permissions if not actor.has(p)]
        if missing:
            raise Forbidden("You do not have permission to perform this action.")
        return actor

    return checker


def idempotency_key(
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> uuid.UUID:
    """Required on every state-changing endpoint. Clients reuse the same key on retries."""
    if idempotency_key is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Idempotency-Key header is required")
    try:
        return uuid.UUID(idempotency_key)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Idempotency-Key must be a UUID") from exc


IdempotencyKey = Annotated[uuid.UUID, Depends(idempotency_key)]


def writer(*permissions: P) -> Callable[..., Awaitable[WriteContext]]:
    """Dependency for write endpoints: permission check + idempotency + request metadata."""
    checker = require(*permissions)

    async def dep(
        request: Request,
        db: DbSession,
        meta: Meta,
        key: IdempotencyKey,
        actor: Annotated[Actor, Depends(checker)],
    ) -> WriteContext:
        body = await request.body()
        return WriteContext(
            db=db,
            actor=actor,
            meta=meta,
            idempotency_key=key,
            method=request.method,
            path=request.url.path,
            request_hash=request_fingerprint(request.method, request.url.path, body),
        )

    return dep
