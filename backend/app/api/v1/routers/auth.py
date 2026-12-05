from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Response, status
from fastapi.responses import JSONResponse

from app.api.deps import CurrentActor, DbSession, Meta, optional_claims
from app.core.config import get_settings
from app.core.ratelimit import login_limit, refresh_limit
from app.core.security import AccessClaims
from app.schemas.identity import (
    ChangePasswordIn,
    LoginIn,
    MeOut,
    RoleBrief,
    TokenOut,
    WarehouseBrief,
)
from app.services import auth as auth_service
from app.services.auth import IssuedTokens
from app.services.context import Actor
from app.services.errors import Unauthorized

router = APIRouter(prefix="/auth", tags=["auth"])

REFRESH_COOKIE = "invtrack_refresh"
COOKIE_PATH = "/api/v1/auth"


def me_from_actor(actor: Actor) -> MeOut:
    u = actor.user
    return MeOut(
        id=u.id,
        email=u.email,
        full_name=u.full_name,
        role=RoleBrief.model_validate(u.role),
        permissions=sorted(actor.permissions),
        all_warehouses=actor.all_warehouses,
        warehouses=[
            WarehouseBrief.model_validate(w) for w in sorted(u.warehouses, key=lambda w: w.name)
        ],
        last_login_at=u.last_login_at,
    )


def _set_refresh_cookie(response: Response, tokens: IssuedTokens) -> None:
    s = get_settings()
    response.set_cookie(
        REFRESH_COOKIE,
        tokens.refresh_token,
        max_age=s.refresh_token_days * 86400,
        path=COOKIE_PATH,
        httponly=True,
        secure=s.cookie_secure,
        samesite="strict",
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        REFRESH_COOKIE,
        path=COOKIE_PATH,
        httponly=True,
        secure=get_settings().cookie_secure,
        samesite="strict",
    )


def _token_response(tokens: IssuedTokens) -> JSONResponse:
    actor = auth_service.build_actor(tokens.user, tokens.family_id)
    body = TokenOut(
        access_token=tokens.access_token, expires_in=tokens.expires_in, user=me_from_actor(actor)
    )
    resp = JSONResponse(body.model_dump(mode="json"), headers={"Cache-Control": "no-store"})
    _set_refresh_cookie(resp, tokens)
    return resp


RefreshCookie = Annotated[str | None, Cookie(alias=REFRESH_COOKIE)]


@router.post(
    "/login",
    response_model=TokenOut,
    summary="Sign in with email and password",
    dependencies=[Depends(login_limit)],
)
def login(body: LoginIn, db: DbSession, meta: Meta) -> JSONResponse:
    return _token_response(auth_service.login(db, body.email, body.password, meta))


@router.post(
    "/refresh",
    response_model=TokenOut,
    summary="Rotate the refresh token (cookie)",
    dependencies=[Depends(refresh_limit)],
)
def refresh(db: DbSession, meta: Meta, refresh_token: RefreshCookie = None) -> JSONResponse:
    try:
        return _token_response(auth_service.refresh(db, refresh_token, meta))
    except Unauthorized as exc:
        resp = JSONResponse(exc.body(), status_code=401)
        _clear_refresh_cookie(resp)
        return resp


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, summary="End this session")
def logout(
    db: DbSession,
    meta: Meta,
    claims: Annotated[AccessClaims | None, Depends(optional_claims)],
    refresh_token: RefreshCookie = None,
) -> Response:
    auth_service.logout(db, refresh_token, claims, meta)
    resp = Response(status_code=204)
    _clear_refresh_cookie(resp)
    return resp


@router.get("/me", response_model=MeOut, summary="Current user, permissions and warehouses")
def me(actor: CurrentActor) -> MeOut:
    return me_from_actor(actor)


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(
    body: ChangePasswordIn, actor: CurrentActor, db: DbSession, meta: Meta
) -> Response:
    """Change own password. Other sessions of this user are signed out."""
    auth_service.change_password(db, actor, body.current_password, body.new_password, meta)
    return Response(status_code=204)
