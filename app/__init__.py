"""Application factory."""

from __future__ import annotations

import logging

from flask import Flask, jsonify, render_template, request
from flask_wtf.csrf import CSRFError
from sqlalchemy import event
from sqlalchemy.engine import Engine
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from .config import Config
from .extensions import csrf, db, limiter
from .validators import ValidationError

__all__ = ["create_app"]


@event.listens_for(Engine, "connect")
def _enable_sqlite_foreign_keys(dbapi_connection, connection_record):
    """SQLite ignores FK actions unless this pragma is set per connection.

    Without it, ON DELETE CASCADE / SET NULL silently do nothing in local dev
    while working correctly on Postgres — a difference worth eliminating.
    """
    if dbapi_connection.__class__.__module__.startswith("sqlite3"):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def create_app(config: Config | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_object(config or Config())

    if app.config.get("TRUST_PROXY"):
        # Render terminates TLS at one proxy hop. Trusting exactly one hop keeps
        # a client from forging its own X-Forwarded-For and evading rate limits.
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1)

    db.init_app(app)
    csrf.init_app(app)
    limiter.init_app(app)

    from .security import init_security

    init_security(app)

    from . import analytics, api, auth, main
    from .cli import register_cli

    app.register_blueprint(main.bp)
    app.register_blueprint(auth.bp)
    app.register_blueprint(api.bp)
    app.register_blueprint(analytics.bp)
    register_cli(app)

    _register_error_handlers(app)

    if not app.debug:
        logging.basicConfig(level=logging.INFO)

    if app.config.get("AUTO_CREATE_TABLES"):
        with app.app_context():
            from . import models  # noqa: F401  (ensure metadata is populated)

            db.create_all()

    return app


def _wants_json() -> bool:
    return request.path.startswith("/api/") or request.accept_mimetypes.best == (
        "application/json"
    )


def _register_error_handlers(app: Flask) -> None:
    @app.errorhandler(ValidationError)
    def _invalid(exc: ValidationError):
        payload = {"error": "invalid_request", "message": exc.message}
        if exc.field:
            payload["field"] = exc.field
        if _wants_json():
            return jsonify(payload), 400
        return render_template("error.html", code=400, message=exc.message), 400

    @app.errorhandler(CSRFError)
    def _csrf_failed(exc):
        message = "Your session expired. Reload the page and try again."
        if _wants_json():
            return jsonify({"error": "csrf_failed", "message": message}), 400
        return render_template("error.html", code=400, message=message), 400

    @app.errorhandler(429)
    def _rate_limited(exc):
        message = "Too many requests. Wait a moment and try again."
        if _wants_json():
            return jsonify({"error": "rate_limited", "message": message}), 429
        return render_template("error.html", code=429, message=message), 429

    @app.errorhandler(HTTPException)
    def _http_error(exc: HTTPException):
        # exc.description is Werkzeug's own text, never client input.
        if _wants_json():
            return (
                jsonify({"error": "http_error", "message": exc.description}),
                exc.code or 500,
            )
        return (
            render_template("error.html", code=exc.code, message=exc.description),
            exc.code or 500,
        )

    @app.errorhandler(Exception)
    def _unexpected(exc: Exception):
        # Log the detail server-side; return nothing that describes internals.
        db.session.rollback()
        app.logger.exception("Unhandled error on %s", request.path)
        message = "Something went wrong. Try again."
        if _wants_json():
            return jsonify({"error": "server_error", "message": message}), 500
        return render_template("error.html", code=500, message=message), 500
