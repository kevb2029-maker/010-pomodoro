"""Extension singletons, kept in their own module to avoid circular imports."""

from __future__ import annotations

from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect

db = SQLAlchemy()
csrf = CSRFProtect()

# get_remote_address reads request.remote_addr, which ProxyFix has already
# rewritten to the real client IP from X-Forwarded-For when TRUST_PROXY is on.
limiter = Limiter(
    key_func=get_remote_address,
    default_limits=["600 per hour"],
    headers_enabled=True,
    strategy="fixed-window",
)
