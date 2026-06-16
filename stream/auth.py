from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
from datetime import timedelta, timezone
from typing import Any

import reflex as rx
from sqlmodel import Session, select

from stream.models import AuthSession, User, utc_now
from stream.rate_limit import is_login_limited

SESSION_COOKIE_NAME = "stream_session"
SESSION_MAX_AGE_SECONDS = 60 * 60 * 24 * 30
PASSWORD_MIN_LENGTH = 12
PBKDF2_ITERATIONS = 390_000


def normalize_email(email: str) -> str:
    return email.strip().lower()


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def validate_password_strength(password: str) -> str:
    if len(password) < PASSWORD_MIN_LENGTH:
        return f"Password must be at least {PASSWORD_MIN_LENGTH} characters."
    if password.strip() != password:
        return "Password cannot start or end with whitespace."
    return ""


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${_b64encode(salt)}${_b64encode(digest)}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algorithm, iterations, salt_b64, digest_b64 = stored_hash.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        expected = _b64decode(digest_b64)
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), _b64decode(salt_b64), int(iterations)
        )
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def generate_session_token() -> str:
    return secrets.token_urlsafe(48)


def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _aware_utc(dt):
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def create_auth_session(db: Session, user_id: int) -> str:
    token = generate_session_token()
    now = utc_now()
    auth_session = AuthSession(
        user_id=user_id,
        token_hash=hash_session_token(token),
        expires_at=now + timedelta(seconds=SESSION_MAX_AGE_SECONDS),
        created_at=now,
        updated_at=now,
    )
    db.add(auth_session)
    db.commit()
    return token


def revoke_auth_session(db: Session, token: str) -> None:
    if not token:
        return
    row = db.exec(
        select(AuthSession).where(AuthSession.token_hash == hash_session_token(token))
    ).first()
    if row is None or row.revoked_at is not None:
        return
    now = utc_now()
    row.revoked_at = now
    row.updated_at = now
    db.add(row)
    db.commit()


def get_user_from_token(db: Session, token: str) -> User | None:
    if not token:
        return None
    now = utc_now()
    row = db.exec(
        select(AuthSession).where(AuthSession.token_hash == hash_session_token(token))
    ).first()
    if row is None or row.revoked_at is not None:
        return None
    if _aware_utc(row.expires_at) <= now:
        return None
    user = db.get(User, row.user_id)
    if user is None or not user.is_active:
        return None
    return user


def require_current_user(db: Session, token: str) -> User | None:
    return get_user_from_token(db, token)


def create_user_account(db: Session, email: str, password: str) -> User:
    """Create an active local user account for invite/CLI-only provisioning."""
    normalized_email = normalize_email(email)
    if not normalized_email or "@" not in normalized_email:
        raise ValueError("Enter a valid email address.")

    password_error = validate_password_strength(password)
    if password_error:
        raise ValueError(password_error)

    existing = db.exec(select(User).where(User.email == normalized_email)).first()
    if existing is not None:
        raise ValueError("An account with that email already exists.")

    now = utc_now()
    user = User(
        email=normalized_email,
        password_hash=hash_password(password),
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


class AuthenticatedState(rx.State):
    """Base state for pages that need the authenticated user."""

    auth_token: str = rx.Cookie(
        "",
        name=SESSION_COOKIE_NAME,
        path="/",
        max_age=SESSION_MAX_AGE_SECONDS,
        same_site="strict",
        secure=os.environ.get("STREAM_COOKIE_SECURE", "false").lower() == "true",
    )

    def _current_user(self, db: Session) -> User | None:
        return get_user_from_token(db, self.auth_token)

    def _current_user_id(self, db: Session) -> int | None:
        user = self._current_user(db)
        return user.id if user and user.id is not None else None


class AuthState(AuthenticatedState):
    email: str = ""
    auth_error: str = ""
    auth_success: str = ""

    @rx.var
    def is_authenticated(self) -> bool:
        return self.auth_token != ""

    @rx.event
    def load_current_user(self):
        with rx.session() as db:
            user = self._current_user(db)
            if user is None:
                self.email = ""
                if self.auth_token:
                    self.auth_token = ""
                return
            self.email = user.email

    @rx.event
    def require_auth(self):
        with rx.session() as db:
            user = self._current_user(db)
            if user is None:
                self.email = ""
                if self.auth_token:
                    self.auth_token = ""
                return rx.redirect("/login", replace=True)
            self.email = user.email

    @rx.event
    def register(self, form_data: dict[str, Any]):
        del form_data
        self.auth_error = "Public registration is disabled. Ask an administrator to create an account."
        return rx.redirect("/login", replace=True)

    @rx.event
    def login(self, form_data: dict[str, Any]):
        self.auth_error = ""
        self.auth_success = ""

        email = normalize_email(str(form_data.get("email") or ""))
        password = str(form_data.get("password") or "")
        generic_error = "Invalid email or password."
        rate_limit_error = "Too many login attempts. Please wait and try again."

        client_ip = self.router.session.client_ip if self.router else "unknown"
        if is_login_limited(client_ip):
            self.auth_error = rate_limit_error
            return

        if not email or not password:
            self.auth_error = generic_error
            return

        with rx.session() as db:
            user = db.exec(select(User).where(User.email == email)).first()
            if user is None or not user.is_active:
                self.auth_error = generic_error
                return
            if not verify_password(password, user.password_hash):
                self.auth_error = generic_error
                return
            if user.id is None:
                self.auth_error = generic_error
                return
            if self.auth_token:
                revoke_auth_session(db, self.auth_token)
            self.auth_token = create_auth_session(db, user.id)
            self.email = user.email

        return rx.redirect("/", replace=True)

    @rx.event
    def logout(self):
        with rx.session() as db:
            revoke_auth_session(db, self.auth_token)
        self.auth_token = ""
        self.email = ""
        self.auth_error = ""
        self.auth_success = ""
        return rx.redirect("/login", replace=True)
