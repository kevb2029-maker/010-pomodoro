"""Application configuration.

Every secret and connection string comes from the environment. Nothing
sensitive is ever hardcoded here or given a usable default.
"""

from __future__ import annotations

import os
import secrets
from datetime import timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
_TRUTHY = {"1", "true", "yes", "on"}


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in _TRUTHY


def env_int(name: str, default: int, *, lo: int, hi: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(lo, min(hi, value))


def normalize_database_url(url: str) -> str:
    """Render hands out ``postgres://`` URLs; SQLAlchemy 2.x wants a driver.

    Rewrites the scheme only. Credentials and query string are left untouched
    so we never risk mangling a password that contains ``:`` or ``@``.
    """
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


class Config:
    """Base config. Instantiated (not used as a class) so env reads happen late."""

    def __init__(self) -> None:
        self.ENV_NAME = os.environ.get("APP_ENV", "development").strip().lower()
        self.IS_PRODUCTION = self.ENV_NAME == "production"

        secret = os.environ.get("SECRET_KEY", "").strip()
        if not secret:
            if self.IS_PRODUCTION:
                raise RuntimeError(
                    "SECRET_KEY is required in production. Set it in the Render "
                    "dashboard (or let render.yaml generate one) and redeploy."
                )
            # Development only: ephemeral key, so restarting invalidates sessions.
            secret = secrets.token_urlsafe(48)
        elif len(secret) < 32:
            raise RuntimeError("SECRET_KEY must be at least 32 characters.")
        self.SECRET_KEY = secret

        raw_db = os.environ.get("DATABASE_URL", "").strip()
        if not raw_db:
            if self.IS_PRODUCTION:
                raise RuntimeError("DATABASE_URL is required in production.")
            raw_db = f"sqlite:///{BASE_DIR / 'pomodoro-dev.db'}"
        self.SQLALCHEMY_DATABASE_URI = normalize_database_url(raw_db)
        self.SQLALCHEMY_TRACK_MODIFICATIONS = False
        self.SQLALCHEMY_ENGINE_OPTIONS = {
            "pool_pre_ping": True,
            "pool_recycle": 280,
        }

        # --- Cookies -----------------------------------------------------
        # The __Host- prefix pins the cookie to this exact origin, path=/, and
        # requires Secure. It only works over HTTPS, so it is production-only.
        self.SESSION_COOKIE_NAME = "__Host-session" if self.IS_PRODUCTION else "session"
        self.SESSION_COOKIE_SECURE = self.IS_PRODUCTION
        self.SESSION_COOKIE_HTTPONLY = True
        self.SESSION_COOKIE_SAMESITE = "Lax"
        self.SESSION_COOKIE_PATH = "/"
        self.PERMANENT_SESSION_LIFETIME = timedelta(days=14)
        self.SESSION_REFRESH_EACH_REQUEST = False

        # --- CSRF --------------------------------------------------------
        self.WTF_CSRF_TIME_LIMIT = None  # tied to session lifetime instead
        self.WTF_CSRF_SSL_STRICT = self.IS_PRODUCTION

        # --- Request limits ----------------------------------------------
        self.MAX_CONTENT_LENGTH = 64 * 1024  # 64 KiB; this API only takes small JSON
        self.JSON_SORT_KEYS = False

        # --- Rate limiting -------------------------------------------------
        # Memory storage is correct for a single worker. Point
        # RATELIMIT_STORAGE_URI at Redis before scaling past one instance.
        self.RATELIMIT_STORAGE_URI = os.environ.get(
            "RATELIMIT_STORAGE_URI", "memory://"
        ).strip()

        # --- Behaviour toggles ---------------------------------------------
        self.TRUST_PROXY = env_bool("TRUST_PROXY", default=self.IS_PRODUCTION)
        self.FORCE_HTTPS = env_bool("FORCE_HTTPS", default=self.IS_PRODUCTION)
        self.AUTO_CREATE_TABLES = env_bool("AUTO_CREATE_TABLES", default=True)
        self.ALLOW_SIGNUP = env_bool("ALLOW_SIGNUP", default=True)

        # --- Argon2id parameters (OWASP baseline, tunable for small dynos) ---
        self.ARGON2_TIME_COST = env_int("ARGON2_TIME_COST", 2, lo=1, hi=10)
        self.ARGON2_MEMORY_KIB = env_int(
            "ARGON2_MEMORY_KIB", 19456, lo=8192, hi=262144
        )
        self.ARGON2_PARALLELISM = env_int("ARGON2_PARALLELISM", 1, lo=1, hi=8)
