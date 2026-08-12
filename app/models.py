"""Database models.

All timestamps are stored as timezone-aware UTC. Per-user local-day and
local-hour bucketing happens at read time using the user's IANA timezone, so
changing the timezone re-buckets history rather than corrupting it.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Index

from .extensions import db

SESSION_KINDS = ("focus", "short_break", "long_break")

# Bounds enforced at the API boundary and again in the database.
MIN_PLANNED_SECONDS = 60
MAX_PLANNED_SECONDS = 14_400  # 4 hours
MAX_ACTUAL_SECONDS = 14_400


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value: datetime) -> datetime:
    """SQLite drops tzinfo on the way out; treat a naive value as the UTC we wrote.

    Without this the API would serialise offset-less timestamps on SQLite, and
    the browser would parse them as local time — silently wrong clock values in
    dev, correct on Postgres. Normalising here keeps the two identical.
    """
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def iso_utc(value: datetime) -> str:
    return as_utc(value).isoformat()


def new_uuid() -> str:
    return str(uuid.uuid4())


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


class User(db.Model):
    __tablename__ = "users"

    id = db.Column(db.String(36), primary_key=True, default=new_uuid)
    email = db.Column(db.String(254), nullable=False, unique=True, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    timezone = db.Column(db.String(64), nullable=False, default="UTC")
    # Rotated on logout and password change; comparing it against the value in
    # the signed cookie is what makes server-side session revocation possible.
    session_token = db.Column(db.String(64), nullable=False, default=new_session_token)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    last_login_at = db.Column(db.DateTime(timezone=True), nullable=True)

    tasks = db.relationship(
        "Task", back_populates="user", cascade="all, delete-orphan", lazy="selectin"
    )
    sessions = db.relationship(
        "FocusSession",
        back_populates="user",
        cascade="all, delete-orphan",
        lazy="dynamic",
    )

    def rotate_session_token(self) -> None:
        self.session_token = new_session_token()


class Task(db.Model):
    __tablename__ = "tasks"

    id = db.Column(db.String(36), primary_key=True, default=new_uuid)
    user_id = db.Column(
        db.String(36),
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title = db.Column(db.String(120), nullable=False)
    archived = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

    user = db.relationship("User", back_populates="tasks")
    sessions = db.relationship("FocusSession", back_populates="task")

    __table_args__ = (
        Index("ix_tasks_user_archived", "user_id", "archived"),
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "archived": self.archived,
            "created_at": iso_utc(self.created_at),
        }


class FocusSession(db.Model):
    """One completed or abandoned timer block."""

    __tablename__ = "focus_sessions"

    id = db.Column(db.String(36), primary_key=True, default=new_uuid)
    user_id = db.Column(
        db.String(36),
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    task_id = db.Column(
        db.String(36),
        db.ForeignKey("tasks.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    kind = db.Column(db.String(16), nullable=False)
    planned_seconds = db.Column(db.Integer, nullable=False)
    actual_seconds = db.Column(db.Integer, nullable=False)
    # True when the block ran to zero; False when the user stopped it early.
    completed = db.Column(db.Boolean, nullable=False, default=False)
    started_at = db.Column(db.DateTime(timezone=True), nullable=False, index=True)
    ended_at = db.Column(db.DateTime(timezone=True), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

    user = db.relationship("User", back_populates="sessions")
    task = db.relationship("Task", back_populates="sessions")

    __table_args__ = (
        CheckConstraint(
            f"planned_seconds >= {MIN_PLANNED_SECONDS} "
            f"AND planned_seconds <= {MAX_PLANNED_SECONDS}",
            name="ck_focus_sessions_planned_range",
        ),
        CheckConstraint(
            f"actual_seconds >= 0 AND actual_seconds <= {MAX_ACTUAL_SECONDS}",
            name="ck_focus_sessions_actual_range",
        ),
        CheckConstraint(
            "kind IN ('focus', 'short_break', 'long_break')",
            name="ck_focus_sessions_kind",
        ),
        Index("ix_focus_sessions_user_started", "user_id", "started_at"),
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "task_id": self.task_id,
            "task_title": self.task.title if self.task else None,
            "planned_seconds": self.planned_seconds,
            "actual_seconds": self.actual_seconds,
            "completed": self.completed,
            "started_at": iso_utc(self.started_at),
            "ended_at": iso_utc(self.ended_at),
        }
