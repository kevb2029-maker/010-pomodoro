"""JSON API for tasks and recorded sessions.

Every query is scoped by ``user_id`` from the server-side session, never by an
id supplied by the client, so one account can never read or mutate another's
rows. All statements go through the SQLAlchemy ORM with bound parameters.
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request
from sqlalchemy import select

from .extensions import db, limiter
from .models import (
    MAX_ACTUAL_SECONDS,
    MAX_PLANNED_SECONDS,
    MIN_PLANNED_SECONDS,
    SESSION_KINDS,
    FocusSession,
    Task,
    iso_utc,
    utcnow,
)
from .security import current_user, login_required
from .validators import (
    ValidationError,
    clean_started_at,
    clean_timezone,
    get_bool,
    get_enum,
    get_id,
    get_int,
    get_str,
    json_body,
)

bp = Blueprint("api", __name__, url_prefix="/api")

MAX_TASKS_PER_USER = 200
MAX_RECENT_SESSIONS = 100


@bp.get("/me")
@login_required
def me():
    user = current_user()
    return jsonify(
        {
            "email": user.email,
            "timezone": user.timezone,
            "created_at": iso_utc(user.created_at),
        }
    )


@bp.patch("/me")
@login_required
def update_me():
    user = current_user()
    data = json_body()
    if "timezone" in data:
        user.timezone = clean_timezone(data.get("timezone"), default=user.timezone)
    db.session.commit()
    return jsonify({"email": user.email, "timezone": user.timezone})


# --------------------------------------------------------------------------
# Tasks
# --------------------------------------------------------------------------


@bp.get("/tasks")
@login_required
def list_tasks():
    user = current_user()
    include_archived = request.args.get("archived") == "1"
    stmt = select(Task).where(Task.user_id == user.id)
    if not include_archived:
        stmt = stmt.where(Task.archived.is_(False))
    tasks = db.session.scalars(stmt.order_by(Task.created_at.asc())).all()
    return jsonify({"tasks": [t.to_dict() for t in tasks]})


@bp.post("/tasks")
@login_required
@limiter.limit("60 per hour", methods=["POST"])
def create_task():
    user = current_user()
    data = json_body()
    title = get_str(data, "title", max_len=120)

    count = db.session.scalar(
        select(db.func.count(Task.id)).where(
            Task.user_id == user.id, Task.archived.is_(False)
        )
    )
    if count is not None and count >= MAX_TASKS_PER_USER:
        raise ValidationError("Task limit reached. Archive some tasks first.")

    task = Task(user_id=user.id, title=title)
    db.session.add(task)
    db.session.commit()
    return jsonify(task.to_dict()), 201


@bp.patch("/tasks/<task_id>")
@login_required
def update_task(task_id: str):
    user = current_user()
    task = _owned_task(user.id, task_id)
    data = json_body()
    if "title" in data:
        task.title = get_str(data, "title", max_len=120)
    if "archived" in data:
        task.archived = get_bool(data, "archived")
    db.session.commit()
    return jsonify(task.to_dict())


@bp.delete("/tasks/<task_id>")
@login_required
def delete_task(task_id: str):
    user = current_user()
    task = _owned_task(user.id, task_id)
    # Sessions survive with task_id set to NULL (ON DELETE SET NULL), so
    # deleting a task never silently destroys recorded history.
    db.session.delete(task)
    db.session.commit()
    return jsonify({"deleted": task_id})


def _owned_task(user_id: str, task_id: str) -> Task:
    if not get_id({"id": task_id}, "id", required=True):
        raise ValidationError("Unknown task.")
    task = db.session.scalar(
        select(Task).where(Task.id == task_id, Task.user_id == user_id)
    )
    if task is None:
        # Same response for "not yours" and "does not exist".
        raise ValidationError("Unknown task.")
    return task


# --------------------------------------------------------------------------
# Sessions
# --------------------------------------------------------------------------


@bp.post("/sessions")
@login_required
@limiter.limit("240 per hour", methods=["POST"])
def create_session():
    user = current_user()
    data = json_body()

    kind = get_enum(data, "kind", SESSION_KINDS)
    planned = get_int(
        data, "planned_seconds", lo=MIN_PLANNED_SECONDS, hi=MAX_PLANNED_SECONDS
    )
    actual = get_int(data, "actual_seconds", lo=1, hi=MAX_ACTUAL_SECONDS)
    completed = get_bool(data, "completed", required=False, default=False)

    # A block can't take meaningfully longer than it was scheduled for; allow a
    # small grace for timer/network jitter, then clamp.
    actual = min(actual, planned + 60)

    task_id = get_id(data, "task_id")
    if task_id is not None:
        _owned_task(user.id, task_id)  # ownership check; raises if not ours

    now = utcnow()
    started_at = clean_started_at(
        data.get("started_at"), actual_seconds=actual, now=now
    )
    ended_at = min(started_at + _seconds(actual), now)

    session_row = FocusSession(
        user_id=user.id,
        task_id=task_id,
        kind=kind,
        planned_seconds=planned,
        actual_seconds=actual,
        completed=completed,
        started_at=started_at,
        ended_at=ended_at,
    )
    db.session.add(session_row)
    db.session.commit()
    return jsonify(session_row.to_dict()), 201


@bp.get("/sessions")
@login_required
def list_sessions():
    user = current_user()
    try:
        limit = int(request.args.get("limit", "25"))
    except ValueError:
        limit = 25
    limit = max(1, min(MAX_RECENT_SESSIONS, limit))

    rows = db.session.scalars(
        select(FocusSession)
        .where(FocusSession.user_id == user.id)
        .order_by(FocusSession.started_at.desc())
        .limit(limit)
    ).all()
    return jsonify({"sessions": [r.to_dict() for r in rows]})


@bp.delete("/sessions/<session_id>")
@login_required
def delete_session(session_id: str):
    user = current_user()
    get_id({"id": session_id}, "id", required=True)
    row = db.session.scalar(
        select(FocusSession).where(
            FocusSession.id == session_id, FocusSession.user_id == user.id
        )
    )
    if row is None:
        raise ValidationError("Unknown session.")
    db.session.delete(row)
    db.session.commit()
    return jsonify({"deleted": session_id})


def _seconds(n: int):
    from datetime import timedelta

    return timedelta(seconds=n)
