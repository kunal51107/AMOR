"""Local setup and ownership migration commands."""

import argparse
import base64
import re
import secrets
from pathlib import Path

from sqlalchemy import func, select, update

from .config import Settings
from .storage import RunRow, Store, UserRow


def init_secrets():
    path = Path(".env")
    original = path.read_text(encoding="utf-8") if path.exists() else Path(".env.example").read_text(encoding="utf-8")
    text = original
    for name, value in {
        "CREDENTIAL_ENCRYPTION_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
        "SESSION_SECRET_KEY": secrets.token_urlsafe(48),
    }.items():
        line = re.compile(rf"(?m)^\s*{name}=(?P<value>[^\r\n]*)$")
        match = line.search(text)
        if not match or not match["value"].strip().strip("'\""):
            text = line.sub(lambda _: f"{name}={value}", text, count=1) if match else f"{text.rstrip()}\n{name}={value}\n"
    if text != original or not path.exists():
        path.write_text(text, encoding="utf-8")
        print("Configured missing backend secrets in .env.")
    else:
        print("Both backend secrets are already configured in .env.")


def assign_legacy(email: str, apply: bool):
    settings = Settings()
    if settings.environment != "development" or not settings.database_url.startswith("sqlite"):
        raise SystemExit("Legacy assignment is available only for a local development SQLite database.")
    store = Store(settings.database_url)
    try:
        store.start()
        with store.sessions.begin() as session:
            user = session.scalar(select(UserRow).where(UserRow.email == email.casefold()))
            if user is None:
                raise SystemExit("Create the destination account first.")
            count = session.scalar(select(func.count()).select_from(RunRow).where(RunRow.user_id.is_(None)))
            if apply:
                session.execute(update(RunRow).where(RunRow.user_id.is_(None)).values(user_id=user.id))
            print(f"{'Assigned' if apply else 'Eligible'} legacy runs: {count}")
    finally:
        store.engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init-secrets")
    assign = commands.add_parser("assign-legacy")
    assign.add_argument("--email", required=True)
    assign.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.command == "init-secrets":
        init_secrets()
    else:
        assign_legacy(args.email, args.apply)
