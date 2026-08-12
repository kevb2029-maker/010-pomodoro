"""Page routes. These render templates only; all data arrives via /api."""

from __future__ import annotations

from flask import Blueprint, Response, render_template

from .security import login_required

bp = Blueprint("main", __name__)


@bp.get("/")
@login_required
def timer_page():
    return render_template("timer.html", active="timer")


@bp.get("/dashboard")
@login_required
def dashboard_page():
    return render_template("dashboard.html", active="dashboard")


@bp.get("/healthz")
def healthz():
    """Unauthenticated liveness probe for Render. Leaks nothing."""
    return Response("ok", mimetype="text/plain")


@bp.get("/robots.txt")
def robots():
    return Response("User-agent: *\nDisallow: /\n", mimetype="text/plain")
