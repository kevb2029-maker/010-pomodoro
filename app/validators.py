"""Strict input validation at the HTTP boundary.

Every value that arrives from a client passes through here before it reaches a
model. Nothing is coerced silently: a bad value raises ValidationError, which
the app turns into a 400 with a message we authored (never an echo of input).
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import request

MAX_EMAIL_LEN = 254
MAX_EMAIL_LOCAL_LEN = 64
MIN_PASSWORD_LEN = 12
MAX_PASSWORD_LEN = 128

# Deliberately conservative: this is an identity key, not an RFC 5322 parser.
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9](?:[A-Za-z0-9\-.]*[A-Za-z0-9])?\.[A-Za-z]{2,63}$")

_COMMON_PASSWORDS = frozenset(
    {
        "123456789012", "password1234", "qwertyuiop12", "111111111111",
        "passwordpassword", "letmeinletmein", "administrator", "iloveyou1234",
        "pomodorotimer", "changemenow12",
    }
)


class ValidationError(ValueError):
    """Raised for any invalid client input; rendered as a 400."""

    def __init__(self, message: str, field: Optional[str] = None) -> None:
        super().__init__(message)
        self.message = message
        self.field = field


def _strip_controls(value: str) -> str:
    """Drop control characters and normalise, so stored text is display-safe."""
    value = unicodedata.normalize("NFKC", value)
    return "".join(ch for ch in value if ch == " " or unicodedata.category(ch)[0] != "C")


def json_body() -> dict:
    if not request.is_json:
        raise ValidationError("Expected a JSON request body.")
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValidationError("Expected a JSON object.")
    if len(data) > 16:
        raise ValidationError("Too many fields in request.")
    return data


def get_str(
    data: dict,
    key: str,
    *,
    max_len: int,
    min_len: int = 1,
    required: bool = True,
    default: Optional[str] = None,
) -> Optional[str]:
    raw = data.get(key)
    if raw is None:
        if required:
            raise ValidationError(f"{key} is required.", key)
        return default
    if not isinstance(raw, str):
        raise ValidationError(f"{key} must be a string.", key)
    value = _strip_controls(raw).strip()
    if len(value) < min_len:
        if not required and not value:
            return default
        raise ValidationError(f"{key} must be at least {min_len} characters.", key)
    if len(value) > max_len:
        raise ValidationError(f"{key} must be at most {max_len} characters.", key)
    return value


def get_int(
    data: dict, key: str, *, lo: int, hi: int, required: bool = True, default: int = 0
) -> int:
    raw = data.get(key)
    if raw is None:
        if required:
            raise ValidationError(f"{key} is required.", key)
        return default
    # bool is a subclass of int; reject it explicitly.
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValidationError(f"{key} must be an integer.", key)
    if raw < lo or raw > hi:
        raise ValidationError(f"{key} must be between {lo} and {hi}.", key)
    return raw


def get_bool(data: dict, key: str, *, required: bool = True, default: bool = False) -> bool:
    raw = data.get(key)
    if raw is None:
        if required:
            raise ValidationError(f"{key} is required.", key)
        return default
    if not isinstance(raw, bool):
        raise ValidationError(f"{key} must be true or false.", key)
    return raw


def get_enum(data: dict, key: str, allowed: Iterable[str], *, required: bool = True,
             default: Optional[str] = None) -> Optional[str]:
    allowed = tuple(allowed)
    raw = data.get(key)
    if raw is None:
        if required:
            raise ValidationError(f"{key} is required.", key)
        return default
    if not isinstance(raw, str) or raw not in allowed:
        raise ValidationError(f"{key} must be one of: {', '.join(allowed)}.", key)
    return raw


def get_id(data: dict, key: str, *, required: bool = False) -> Optional[str]:
    """A UUID string, or None. Never trusted as a lookup key without a user filter."""
    raw = data.get(key)
    if raw is None:
        if required:
            raise ValidationError(f"{key} is required.", key)
        return None
    if not isinstance(raw, str) or not re.fullmatch(r"[0-9a-fA-F\-]{36}", raw):
        raise ValidationError(f"{key} must be a valid id.", key)
    return raw


def clean_email(raw: Any) -> str:
    if not isinstance(raw, str):
        raise ValidationError("Enter a valid email address.", "email")
    value = _strip_controls(raw).strip().lower()
    if not value or len(value) > MAX_EMAIL_LEN:
        raise ValidationError("Enter a valid email address.", "email")
    if value.count("@") != 1:
        raise ValidationError("Enter a valid email address.", "email")
    local, _, domain = value.partition("@")
    if not local or len(local) > MAX_EMAIL_LOCAL_LEN or ".." in value:
        raise ValidationError("Enter a valid email address.", "email")
    if domain.startswith("-") or domain.endswith("-") or len(domain) > 253:
        raise ValidationError("Enter a valid email address.", "email")
    if not _EMAIL_RE.fullmatch(value):
        raise ValidationError("Enter a valid email address.", "email")
    return value


def check_password(raw: Any, *, email: str = "") -> str:
    if not isinstance(raw, str):
        raise ValidationError("Enter a password.", "password")
    # Do not strip: leading/trailing spaces are legitimate password characters.
    if len(raw) < MIN_PASSWORD_LEN:
        raise ValidationError(
            f"Password must be at least {MIN_PASSWORD_LEN} characters.", "password"
        )
    if len(raw) > MAX_PASSWORD_LEN:
        raise ValidationError(
            f"Password must be at most {MAX_PASSWORD_LEN} characters.", "password"
        )
    lowered = raw.lower()
    if lowered in _COMMON_PASSWORDS:
        raise ValidationError("That password is too common. Choose another.", "password")
    if len(set(raw)) < 5:
        raise ValidationError("Password is too repetitive. Choose another.", "password")
    local = email.partition("@")[0]
    if local and len(local) >= 4 and local in lowered:
        raise ValidationError(
            "Password must not contain your email address.", "password"
        )
    return raw


def clean_timezone(raw: Any, *, default: str = "UTC") -> str:
    """Validate against the system tz database. Rejects anything unknown.

    zoneinfo reads files from disk by key, so an unvalidated key is a path
    traversal risk; the explicit character allowlist closes that off before
    ZoneInfo ever sees it.
    """
    if raw is None or not isinstance(raw, str) or not raw.strip():
        return default
    value = raw.strip()
    if len(value) > 64 or not re.fullmatch(r"[A-Za-z0-9+_\-/]+", value):
        return default
    if value.startswith("/") or ".." in value:
        return default
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return default
    return value


def clean_started_at(raw: Any, *, actual_seconds: int, now: datetime) -> datetime:
    """Accept an optional client start time, clamped into a believable window.

    The client's clock is not trusted: the value must land inside the last 24
    hours and never in the future. Anything outside that is replaced with a
    server-derived time, so a manipulated clock cannot backdate or pre-date
    sessions to distort analytics.
    """
    fallback = now - timedelta(seconds=actual_seconds)
    if raw is None:
        return fallback
    if not isinstance(raw, str) or len(raw) > 40:
        raise ValidationError("started_at must be an ISO-8601 timestamp.", "started_at")
    text = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ValidationError("started_at must be an ISO-8601 timestamp.", "started_at")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    parsed = parsed.astimezone(timezone.utc)

    earliest = now - timedelta(hours=24)
    if parsed > now or parsed < earliest:
        return fallback
    return parsed
