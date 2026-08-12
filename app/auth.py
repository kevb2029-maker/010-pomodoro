"""Signup, login, and logout as plain HTML forms.

These are form POSTs rather than JSON endpoints so they work without
JavaScript and so CSRF protection rides on a hidden field. Every response
re-renders the page with a message we authored; user input is never echoed
back into the template except through Jinja's autoescaping.
"""

from __future__ import annotations

from flask import Blueprint, redirect, render_template, request, url_for
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .extensions import db, limiter
from .models import Task, User
from .security import (
    current_user,
    hash_password,
    login_user,
    logout_user,
    safe_next,
    verify_password,
)
from .validators import ValidationError, check_password, clean_email, clean_timezone

bp = Blueprint("auth", __name__)

GENERIC_LOGIN_ERROR = "Email or password is incorrect."
STARTER_TASKS = ("Deep work", "Admin")


def _find_user(email: str) -> User | None:
    return db.session.scalar(select(User).where(User.email == email))


@bp.get("/login")
def login_page():
    if current_user() is not None:
        return redirect(url_for("main.timer_page"))
    return render_template(
        "login.html", mode="login", next_url=safe_next(request.args.get("next"))
    )


@bp.post("/login")
@limiter.limit("10 per minute; 60 per hour", methods=["POST"])
def login_submit():
    next_url = safe_next(request.form.get("next"))
    try:
        email = clean_email(request.form.get("email"))
    except ValidationError:
        # Do not leak which half of the credential pair was malformed.
        return (
            render_template(
                "login.html", mode="login", error=GENERIC_LOGIN_ERROR, next_url=next_url
            ),
            401,
        )

    password = request.form.get("password") or ""
    user = _find_user(email)
    if not verify_password(user, password):
        return (
            render_template(
                "login.html", mode="login", error=GENERIC_LOGIN_ERROR, next_url=next_url
            ),
            401,
        )

    login_user(user)
    return redirect(next_url or url_for("main.timer_page"))


@bp.get("/signup")
def signup_page():
    if current_user() is not None:
        return redirect(url_for("main.timer_page"))
    return render_template("login.html", mode="signup")


@bp.post("/signup")
@limiter.limit("5 per hour; 20 per day", methods=["POST"])
def signup_submit():
    from flask import current_app

    if not current_app.config.get("ALLOW_SIGNUP", True):
        return render_template(
            "login.html", mode="signup", error="Registration is closed."
        ), 403

    try:
        email = clean_email(request.form.get("email"))
        password = check_password(request.form.get("password"), email=email)
        if password != (request.form.get("password_confirm") or ""):
            raise ValidationError("Passwords do not match.", "password_confirm")
        tz = clean_timezone(request.form.get("timezone"))
    except ValidationError as exc:
        return render_template("login.html", mode="signup", error=exc.message), 400

    if _find_user(email) is not None:
        return render_template(
            "login.html",
            mode="signup",
            error="An account with that email already exists.",
        ), 409

    user = User(email=email, password_hash=hash_password(password), timezone=tz)
    db.session.add(user)
    db.session.flush()
    for title in STARTER_TASKS:
        db.session.add(Task(user_id=user.id, title=title))
    try:
        db.session.commit()
    except IntegrityError:
        # Lost a race against a concurrent signup for the same address.
        db.session.rollback()
        return render_template(
            "login.html",
            mode="signup",
            error="An account with that email already exists.",
        ), 409

    login_user(user)
    return redirect(url_for("main.timer_page"))


@bp.post("/logout")
def logout():
    logout_user()
    return redirect(url_for("auth.login_page"))
