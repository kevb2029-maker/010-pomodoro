"""Smoke tests: auth, ownership isolation, input clamping, and analytics shape.

Run with:  python -m pytest -q
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone


def _post_session(client, **overrides):
    payload = {
        "kind": "focus",
        "planned_seconds": 1500,
        "actual_seconds": 1500,
        "completed": True,
    }
    payload.update(overrides)
    return client.post("/api/sessions", json=payload)


# --------------------------------------------------------------------------
# Auth
# --------------------------------------------------------------------------


def test_timer_page_requires_login(client):
    response = client.get("/")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_api_returns_401_not_a_redirect(client):
    response = client.get("/api/me")
    assert response.status_code == 401
    assert response.get_json()["error"] == "authentication_required"


def test_signup_then_access(client, account):
    response = client.get("/api/me")
    assert response.status_code == 200
    assert response.get_json()["email"] == account["email"]


def test_short_password_rejected(client):
    response = client.post(
        "/signup",
        data={"email": "a@example.com", "password": "short", "password_confirm": "short"},
    )
    assert response.status_code == 400
    assert b"at least 12 characters" in response.data


def test_duplicate_email_rejected(client, account):
    client.post("/logout")
    response = client.post(
        "/signup",
        data={
            "email": account["email"],
            "password": "another good passphrase",
            "password_confirm": "another good passphrase",
        },
    )
    assert response.status_code == 409


def test_wrong_password_gives_generic_error(client, account):
    client.post("/logout")
    response = client.post(
        "/login", data={"email": account["email"], "password": "not the password"}
    )
    assert response.status_code == 401
    assert b"Email or password is incorrect" in response.data


def test_unknown_email_gives_the_same_error(client):
    response = client.post(
        "/login", data={"email": "nobody@example.com", "password": "whatever it is"}
    )
    assert response.status_code == 401
    assert b"Email or password is incorrect" in response.data


def test_logout_invalidates_the_cookie(client, account):
    client.post("/logout")
    assert client.get("/api/me").status_code == 401


def test_open_redirect_is_refused(client, account):
    client.post("/logout")
    response = client.post(
        "/login",
        data={
            "email": account["email"],
            "password": account["password"],
            "next": "//evil.example.com/",
        },
    )
    assert response.status_code == 302
    assert "evil.example.com" not in response.headers["Location"]


# --------------------------------------------------------------------------
# Headers
# --------------------------------------------------------------------------


def test_security_headers_present(client):
    response = client.get("/login")
    csp = response.headers["Content-Security-Policy"]
    assert "default-src 'none'" in csp
    assert "script-src 'self'" in csp
    assert "'unsafe-inline'" not in csp
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in csp


def test_api_responses_are_not_cached(client, account):
    assert client.get("/api/me").headers["Cache-Control"] == "no-store"


# --------------------------------------------------------------------------
# Ownership isolation
# --------------------------------------------------------------------------


def test_one_account_cannot_touch_anothers_task(client, app, account):
    created = client.post("/api/tasks", json={"title": "Mine"})
    assert created.status_code == 201
    task_id = created.get_json()["id"]

    client.post("/logout")
    other = app.test_client()
    other.post(
        "/signup",
        data={
            "email": "second@example.com",
            "password": "a different long passphrase",
            "password_confirm": "a different long passphrase",
        },
    )

    assert other.patch(f"/api/tasks/{task_id}", json={"title": "Stolen"}).status_code == 400
    assert other.delete(f"/api/tasks/{task_id}").status_code == 400
    assert _post_session(other, task_id=task_id).status_code == 400
    assert other.get("/api/tasks").get_json()["tasks"] != []  # only its own starters
    titles = [t["title"] for t in other.get("/api/tasks").get_json()["tasks"]]
    assert "Mine" not in titles


def test_sessions_are_scoped_to_the_account(client, app, account):
    _post_session(client)
    client.post("/logout")

    other = app.test_client()
    other.post(
        "/signup",
        data={
            "email": "third@example.com",
            "password": "yet another passphrase",
            "password_confirm": "yet another passphrase",
        },
    )
    assert other.get("/api/sessions").get_json()["sessions"] == []


# --------------------------------------------------------------------------
# Input validation
# --------------------------------------------------------------------------


def test_bad_kind_is_rejected(client, account):
    assert _post_session(client, kind="nap").status_code == 400


def test_out_of_range_duration_is_rejected(client, account):
    assert _post_session(client, planned_seconds=999_999).status_code == 400
    assert _post_session(client, planned_seconds=5).status_code == 400


def test_actual_is_clamped_to_planned(client, account):
    response = _post_session(client, planned_seconds=1500, actual_seconds=9000)
    assert response.status_code == 201
    assert response.get_json()["actual_seconds"] == 1560  # planned + 60s grace


def test_future_start_time_is_replaced(client, account):
    future = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
    response = _post_session(client, started_at=future)
    assert response.status_code == 201
    started = datetime.fromisoformat(response.get_json()["started_at"])
    assert started <= datetime.now(timezone.utc) + timedelta(seconds=5)


def test_ancient_start_time_is_replaced(client, account):
    ancient = (datetime.now(timezone.utc) - timedelta(days=400)).isoformat()
    response = _post_session(client, started_at=ancient)
    assert response.status_code == 201
    started = datetime.fromisoformat(response.get_json()["started_at"])
    assert started > datetime.now(timezone.utc) - timedelta(hours=25)


def test_unknown_timezone_falls_back_instead_of_erroring(client, account):
    response = client.patch("/api/me", json={"timezone": "../../etc/passwd"})
    assert response.status_code == 200
    assert response.get_json()["timezone"] == "UTC"


def test_non_json_body_rejected(client, account):
    response = client.post("/api/sessions", data="kind=focus")
    assert response.status_code == 400


# --------------------------------------------------------------------------
# Analytics
# --------------------------------------------------------------------------


def test_analytics_shape_and_zero_fill(client, account):
    _post_session(client, actual_seconds=1500, completed=True)
    _post_session(client, actual_seconds=600, completed=False)

    data = client.get("/api/analytics?days=30").get_json()
    assert data["range_days"] == 30
    assert len(data["daily"]) == 30
    assert len(data["hourly"]) == 24

    kpis = data["kpis"]
    assert kpis["sessions_started"] == 2
    assert kpis["sessions_completed"] == 1
    assert kpis["completion_rate"] == 50
    assert kpis["focus_minutes_range"] == 35  # 25 + 10
    assert kpis["current_streak_days"] == 1


def test_analytics_rejects_arbitrary_ranges(client, account):
    assert client.get("/api/analytics?days=99999").get_json()["range_days"] == 30
    assert client.get("/api/analytics?days=nonsense").get_json()["range_days"] == 30
    assert client.get("/api/analytics?days=7").get_json()["range_days"] == 7


def test_deleting_a_task_keeps_its_sessions(client, account):
    task_id = client.post("/api/tasks", json={"title": "Temporary"}).get_json()["id"]
    _post_session(client, task_id=task_id)

    assert client.delete(f"/api/tasks/{task_id}").status_code == 200

    sessions = client.get("/api/sessions").get_json()["sessions"]
    assert len(sessions) == 1
    assert sessions[0]["task_id"] is None


# --------------------------------------------------------------------------
# CSRF
# --------------------------------------------------------------------------


def test_csrf_blocks_unheadered_json_post(app, account):
    app.config["WTF_CSRF_ENABLED"] = True
    guarded = app.test_client()
    guarded.post(
        "/login",
        data={"email": account["email"], "password": account["password"]},
    )
    response = guarded.post("/api/tasks", json={"title": "No token"})
    assert response.status_code == 400
