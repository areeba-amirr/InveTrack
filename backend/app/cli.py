"""Administrative commands.

Bootstrap the first Super Admin (there is no default account and no hardcoded password):

    python -m uv run python -m app.cli create-superadmin --email admin@example.com --name "Jane Doe"

The password is read interactively, or from INVTRACK_BOOTSTRAP_PASSWORD for automation.
"""

import argparse
import getpass
import os
import sys

from sqlalchemy import func, select

from app.core.permissions import SUPER_ADMIN
from app.core.security import hash_password
from app.db.session import get_sessionmaker
from app.models.identity import Role, User
from app.schemas.common import _email
from app.services import audit
from app.services.audit import AuditAction
from app.services.auth import validate_password_policy
from app.services.context import RequestMeta
from app.services.errors import DomainError


def _read_password() -> str:
    env = os.environ.get("INVTRACK_BOOTSTRAP_PASSWORD")
    if env:
        return env
    first = getpass.getpass("Password: ")
    if first != getpass.getpass("Repeat password: "):
        raise SystemExit("Passwords do not match.")
    return first


def create_superadmin(email: str, name: str, allow_additional: bool) -> int:
    try:
        email = _email(email.strip()) or ""
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    with get_sessionmaker()() as db:
        role = db.scalar(select(Role).where(Role.code == SUPER_ADMIN))
        if role is None:
            print("Error: roles are not seeded. Run `alembic upgrade head` first.", file=sys.stderr)
            return 2
        existing = db.scalar(select(func.count()).select_from(User).where(User.role_id == role.id))
        if existing and not allow_additional:
            print(
                "A Super Admin already exists. Use --allow-additional to add another.",
                file=sys.stderr,
            )
            return 1
        if db.scalar(select(User.id).where(User.email == email)):
            print(f"Error: a user with email {email} already exists.", file=sys.stderr)
            return 1
        password = _read_password()
        try:
            validate_password_policy(password, email)
        except DomainError as exc:
            print(f"Error: {exc.message}", file=sys.stderr)
            return 2
        user = User(
            email=email,
            full_name=name.strip(),
            password_hash=hash_password(password),
            role_id=role.id,
            all_warehouses=True,
        )
        db.add(user)
        db.flush()
        audit.record(
            db, action=AuditAction.CREATE, entity_type="user", entity_id=user.id, actor_id=None,
            meta=RequestMeta(user_agent="invtrack-cli"),
            after=audit.snapshot(user) | {"role": SUPER_ADMIN, "via": "cli"},
        )  # fmt: skip
        db.commit()
        print(f"Created Super Admin {email}")
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("create-superadmin", help="Create a Super Admin account")
    p.add_argument("--email", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--allow-additional", action="store_true")
    o = sub.add_parser("openapi", help="Write the OpenAPI schema (used to generate TS types)")
    o.add_argument("--out", required=True)
    e = sub.add_parser("evaluate-alerts", help="Evaluate alert rules (for scheduled runs)")
    e.add_argument("--if-stale", action="store_true", help="Skip if evaluated recently")
    args = parser.parse_args(argv)
    if args.command == "create-superadmin":
        return create_superadmin(args.email, args.name, args.allow_additional)
    if args.command == "openapi":
        return export_openapi(args.out)
    if args.command == "evaluate-alerts":
        return evaluate_alerts(args.if_stale)
    return 1


def evaluate_alerts(only_if_stale: bool) -> int:
    """Run the alert rules once (Windows Task Scheduler / cron). Writes alerts only."""
    from app.db.session import get_sessionmaker
    from app.services import alert_engine

    with get_sessionmaker()() as db:
        ran, ev = alert_engine.evaluate(
            db, actor_id=None, source="CLI", only_if_stale=only_if_stale
        )
        db.commit()
    if not ran or ev is None:
        print("Skipped: alerts were evaluated recently.")
        return 0
    print(
        f"Alerts evaluated: {ev.raised} raised, {ev.updated} still open,"
        f" {ev.resolved} auto-resolved."
    )
    return 0


def export_openapi(out: str) -> int:
    import json
    from pathlib import Path

    from app.main import create_app

    spec = create_app().openapi()
    Path(out).write_text(json.dumps(spec, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {out} ({len(spec['paths'])} paths)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
