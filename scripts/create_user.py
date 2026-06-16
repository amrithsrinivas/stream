#!/usr/bin/env python3
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path
from typing import Any, cast

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import load_dotenv
from sqlmodel import Session, create_engine

from rxconfig import config
from stream import models as _models  # noqa: F401 - ensure model metadata is imported
from stream.auth import create_user_account


def _read_password(password_arg: str | None) -> str:
    if password_arg is not None:
        return password_arg

    password = getpass.getpass("Password: ")
    confirm = getpass.getpass("Confirm password: ")
    if password != confirm:
        raise ValueError("Passwords do not match.")
    return password


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a Stream user account.")
    parser.add_argument("email", help="Email address for the new user")
    parser.add_argument(
        "--password",
        help="Password for non-interactive use. Prefer interactive prompt when possible.",
    )
    args = parser.parse_args()
    email = cast(str, args.email)
    password_arg = cast(str | None, args.password)

    load_dotenv()
    try:
        password = _read_password(password_arg)
        db_url = config.db_url
        if db_url is None:
            raise ValueError("Database URL is not configured.")
        engine_params = cast(dict[str, Any], getattr(config, "engine_params", {}) or {})
        engine = create_engine(db_url, **engine_params)
        with Session(engine) as session:
            user = create_user_account(session, email, password)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(f"Created user {user.email} with id {user.id}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
