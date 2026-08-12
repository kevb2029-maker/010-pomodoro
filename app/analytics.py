"""Analytics aggregation.

Rows are stored in UTC and bucketed here into the user's local days and hours,
so "today" and the streak mean what the user means by them. Bucketing happens
in Python rather than in SQL date functions so the same code is correct on
SQLite (local dev) and Postgres (Render) without dialect-specific branches.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import Blueprint, jsonify, request
from sqlalchemy import select

from .extensions import db
from .models import FocusSession, Task, as_utc
from .security import current_user, login_required

bp = Blueprint("analytics", __name__, url_prefix="/api")

ALLOWED_RANGES = (7, 30, 90, 365)
DEFAULT_RANGE = 30
STREAK_LOOKBACK_DAYS = 400
TOP_TASKS = 7  # plus an "Other" roll-up; stays under the ~7-class legibility cap


@bp.get("/analytics")
@login_required
def analytics():
    user = current_user()
    try:
        days = int(request.args.get("days", DEFAULT_RANGE))
    except ValueError:
        days = DEFAULT_RANGE
    if days not in ALLOWED_RANGES:
        days = DEFAULT_RANGE

    tz = ZoneInfo(user.timezone or "UTC")
    now_local = datetime.now(tz)
    today_local = now_local.date()
    first_day = today_local - timedelta(days=days - 1)

    # Local midnight of the first day in range, expressed in UTC for the query.
    range_start_utc = datetime.combine(
        first_day, datetime.min.time(), tzinfo=tz
    ).astimezone(timezone.utc)

    rows = db.session.execute(
        select(
            FocusSession.kind,
            FocusSession.actual_seconds,
            FocusSession.planned_seconds,
            FocusSession.completed,
            FocusSession.started_at,
            FocusSession.task_id,
            Task.title,
        )
        .join(Task, Task.id == FocusSession.task_id, isouter=True)
        .where(
            FocusSession.user_id == user.id,
            FocusSession.started_at >= range_start_utc,
        )
        .order_by(FocusSession.started_at.asc())
    ).all()

    daily_seconds: dict[date, int] = defaultdict(int)
    daily_completed: dict[date, int] = defaultdict(int)
    hourly_seconds: list[int] = [0] * 24
    task_seconds: dict[str, int] = defaultdict(int)

    focus_total = 0
    focus_count = 0
    focus_completed = 0
    break_total = 0

    for kind, actual, _planned, completed, started_at, _task_id, title in rows:
        local_start = as_utc(started_at).astimezone(tz)
        if kind != "focus":
            break_total += actual
            continue

        day = local_start.date()
        daily_seconds[day] += actual
        hourly_seconds[local_start.hour] += actual
        task_seconds[title or "Unassigned"] += actual
        focus_total += actual
        focus_count += 1
        if completed:
            daily_completed[day] += 1
            focus_completed += 1

    # Zero-filled series: an empty day is a real datum, not a gap.
    daily = []
    for offset in range(days):
        day = first_day + timedelta(days=offset)
        seconds = daily_seconds.get(day, 0)
        daily.append(
            {
                "date": day.isoformat(),
                "minutes": round(seconds / 60),
                "sessions": daily_completed.get(day, 0),
            }
        )

    hourly = [
        {"hour": hour, "minutes": round(seconds / 60)}
        for hour, seconds in enumerate(hourly_seconds)
    ]

    ranked = sorted(task_seconds.items(), key=lambda kv: kv[1], reverse=True)
    tasks = [
        {"title": title, "minutes": round(seconds / 60)}
        for title, seconds in ranked[:TOP_TASKS]
        if seconds > 0
    ]
    tail = sum(seconds for _, seconds in ranked[TOP_TASKS:])
    if tail > 0:
        tasks.append({"title": "Other", "minutes": round(tail / 60)})

    current_streak, longest_streak = _streaks(user.id, tz, today_local)
    best_hour = max(range(24), key=lambda h: hourly_seconds[h])

    return jsonify(
        {
            "range_days": days,
            "timezone": user.timezone,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "kpis": {
                "focus_minutes_today": round(daily_seconds.get(today_local, 0) / 60),
                "focus_minutes_range": round(focus_total / 60),
                "break_minutes_range": round(break_total / 60),
                "sessions_completed": focus_completed,
                "sessions_started": focus_count,
                "completion_rate": (
                    round(100 * focus_completed / focus_count) if focus_count else 0
                ),
                "avg_session_minutes": (
                    round(focus_total / focus_count / 60) if focus_count else 0
                ),
                "current_streak_days": current_streak,
                "longest_streak_days": longest_streak,
                "best_hour": best_hour if hourly_seconds[best_hour] > 0 else None,
                "daily_average_minutes": round(focus_total / 60 / days) if days else 0,
            },
            "daily": daily,
            "hourly": hourly,
            "tasks": tasks,
        }
    )


def _streaks(user_id: str, tz: ZoneInfo, today_local: date) -> tuple[int, int]:
    """Consecutive local days containing at least one completed focus block.

    The current streak may end today or yesterday — a day that is still in
    progress should not break a streak that is otherwise intact.
    """
    horizon = datetime.combine(
        today_local - timedelta(days=STREAK_LOOKBACK_DAYS),
        datetime.min.time(),
        tzinfo=tz,
    ).astimezone(timezone.utc)

    starts = db.session.scalars(
        select(FocusSession.started_at).where(
            FocusSession.user_id == user_id,
            FocusSession.kind == "focus",
            FocusSession.completed.is_(True),
            FocusSession.started_at >= horizon,
        )
    ).all()

    active_days = {as_utc(s).astimezone(tz).date() for s in starts}
    if not active_days:
        return 0, 0

    longest = 0
    run = 0
    previous: date | None = None
    for day in sorted(active_days):
        run = run + 1 if previous is not None and day - previous == timedelta(days=1) else 1
        longest = max(longest, run)
        previous = day

    anchor = (
        today_local
        if today_local in active_days
        else today_local - timedelta(days=1)
    )
    current = 0
    cursor = anchor
    while cursor in active_days:
        current += 1
        cursor -= timedelta(days=1)

    return current, longest
