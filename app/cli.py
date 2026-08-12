"""Flask CLI commands."""

from __future__ import annotations

import click
from flask import Flask

from .extensions import db


def register_cli(app: Flask) -> None:
    @app.cli.command("init-db")
    def init_db() -> None:
        """Create any missing tables. Idempotent; never drops or alters."""
        from . import models  # noqa: F401

        db.create_all()
        click.echo(f"Schema ready on {app.config['SQLALCHEMY_DATABASE_URI'].split('@')[-1]}")

    @app.cli.command("stats")
    def stats() -> None:
        """Print row counts, for checking a deploy actually has data."""
        from sqlalchemy import func, select

        from .models import FocusSession, Task, User

        for model in (User, Task, FocusSession):
            count = db.session.scalar(select(func.count()).select_from(model))
            click.echo(f"{model.__tablename__}: {count}")
