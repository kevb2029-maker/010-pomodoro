"""Password hashing, session handling, and response hardening."""

from __future__ import annotations

import secrets
from functools import wraps
from typing import Optional

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from flask import current_app, g, jsonify, redirect, request, session, url_for

from .extensions import db
from .models import User, utcnow

# Argon2id. A dummy hash lets us spend the same CPU on a missing account as on a
# real one, so login timing does not leak whether an email is registered.
_hasher: Optional[PasswordHasher] = None
_dummy_hash: Optional[str] = None

MAX_PASSWORD_BYTES = 1024

CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'none'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data:",
        "font-src 'self'",
        "connect-src 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
        "base-uri 'none'",
        "object-src 'none'",
        "manifest-src 'self'",
    ]
)


def init_security(app) -> None:
    global _hasher, _dummy_hash
    _hasher = PasswordHasher(
        time_cost=app.config["ARGON2_TIME_COST"],
        memory_cost=app.config["ARGON2_MEMORY_KIB"],
        parallelism=app.config["ARGON2_PARALLELISM"],
        hash_len=32,
        salt_len=16,
    )
    _dummy_hash = _hasher.hash(secrets.token_urlsafe(32))

    app.before_request(_require_https)
    app.after_request(_set_security_headers)


def hash_password(password: str) -> str:
    assert _hasher is not None, "init_security() must run first"
    return _hasher.hash(password)


def verify_password(user: Optional[User], password: str) -> bool:
    """Constant-ish time credential check.

    When ``user`` is None we still verify against a dummy hash so the response
    time does not distinguish "no such account" from "wrong password".
    """
    assert _hasher is not None and _dummy_hash is not None
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        return False

    stored = user.password_hash if user is not None else _dummy_hash
    try:
        _hasher.verify(stored, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False

    if user is None:
        return False

    # Transparently upgrade hashes when the cost parameters change.
    try:
        if _hasher.check_needs_rehash(stored):
            user.password_hash = _hasher.hash(password)
            db.session.commit()
    except Exception:  # pragma: no cover - never block a valid login on this
        db.session.rollback()
    return True


def login_user(user: User) -> None:
    """Start a fresh server-verifiable session.

    ``session.clear()`` plus a regenerated identity defeats session fixation:
    any value an attacker planted before login is discarded.
    """
    session.clear()
    user.rotate_session_token()
    user.last_login_at = utcnow()
    db.session.commit()
    session["uid"] = user.id
    session["stok"] = user.session_token
    session.permanent = True


def logout_user() -> None:
    user = current_user()
    if user is not None:
        # Rotating server-side invalidates the cookie even if it was copied.
        user.rotate_session_token()
        db.session.commit()
    session.clear()


def current_user() -> Optional[User]:
    if "current_user" in g:
        return g.current_user

    user = None
    uid = session.get("uid")
    token = session.get("stok")
    if isinstance(uid, str) and isinstance(token, str):
        candidate = db.session.get(User, uid)
        if candidate is not None and secrets.compare_digest(
            candidate.session_token, token
        ):
            user = candidate
        else:
            session.clear()

    g.current_user = user
    return user


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = current_user()
        if user is None:
            if request.path.startswith("/api/"):
                return jsonify({"error": "authentication_required"}), 401
            return redirect(url_for("auth.login_page", next=_safe_next(request.path)))
        return view(*args, **kwargs)

    return wrapped


def _safe_next(target: Optional[str]) -> Optional[str]:
    """Only ever redirect to a same-site absolute path.

    Rejects scheme-relative (``//evil.com``) and absolute URLs, which is the
    open-redirect class of bug.
    """
    if not target or not isinstance(target, str):
        return None
    if not target.startswith("/") or target.startswith("//"):
        return None
    if "\\" in target or "\n" in target or "\r" in target:
        return None
    return target


safe_next = _safe_next


def _require_https():
    if not current_app.config.get("FORCE_HTTPS"):
        return None
    proto = request.headers.get("X-Forwarded-Proto", request.scheme).split(",")[0]
    if proto.strip().lower() != "https":
        if request.method not in ("GET", "HEAD"):
            return jsonify({"error": "https_required"}), 403
        return redirect(request.url.replace("http://", "https://", 1), code=308)
    return None


def _set_security_headers(response):
    headers = response.headers
    headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
    headers.setdefault("X-Content-Type-Options", "nosniff")
    headers.setdefault("X-Frame-Options", "DENY")
    headers.setdefault("Referrer-Policy", "no-referrer")
    headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    headers.setdefault(
        "Permissions-Policy",
        "accelerometer=(), camera=(), geolocation=(), gyroscope=(), "
        "magnetometer=(), microphone=(), payment=(), usb=(), interest-cohort=()",
    )
    if current_app.config.get("IS_PRODUCTION"):
        headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    # Never let a proxy or browser cache an authenticated response. This checks
    # the cookie rather than loading the user, so static assets and error paths
    # do not trigger a database query just to set a header.
    if request.path.startswith("/api/") or session.get("uid") is not None:
        headers.setdefault("Cache-Control", "no-store")
    return response
