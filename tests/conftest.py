from __future__ import annotations

import pytest


@pytest.fixture()
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("SECRET_KEY", "t" * 48)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setenv("FORCE_HTTPS", "false")
    monkeypatch.setenv("TRUST_PROXY", "false")
    # Keep hashing cheap so the suite stays fast; production uses the defaults.
    monkeypatch.setenv("ARGON2_TIME_COST", "1")
    monkeypatch.setenv("ARGON2_MEMORY_KIB", "8192")

    from app import create_app
    from app.config import Config
    from app.extensions import limiter

    application = create_app(Config())
    application.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    limiter.enabled = False
    yield application


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def account(client):
    """A registered, logged-in account."""
    email = "veinc2028@gmail.com"
    password = "correct horse battery staple"
    response = client.post(
        "/signup",
        data={
            "email": email,
            "password": password,
            "password_confirm": password,
            "timezone": "UTC",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302, response.data
    return {"email": email, "password": password}
