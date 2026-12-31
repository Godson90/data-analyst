"""prod_app: fail-closed startup matrix, MFA enforcement and no writes on startup."""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from api import main
from tests.extracts import make_extract

USERS = '{"u1": {"display_name": "User One", "roles": ["auditor"]}}'
TENANT = "tenant-1"
AUD = "api://state-audit-prod"


@pytest.fixture
def prod_env(monkeypatch, database_url):
    for k in [k for k in os.environ if k.startswith("DEV_")]:
        monkeypatch.delenv(k)
    for k, v in {
        "APP_ENV": "pilot", "DATABASE_URL": database_url, "ENTRA_TENANT_ID": TENANT,
        "ENTRA_API_AUDIENCE": AUD, "WEB_ORIGIN": "https://app.example.test",
        "AUDIT_FULL_VERIFY_SECONDS": "3600", "USER_DIRECTORY_JSON": USERS,
    }.items():
        monkeypatch.setenv(k, v)
    # The test database login is a superuser; the real check is covered in tests/db/test_roles.py.
    monkeypatch.setattr("db.roles.assert_runtime_role", lambda pool, group: None)


@pytest.fixture
def ready(clean_db, prod_env):
    make_extract(clean_db)
    return clean_db


def test_refuses_non_prod_app_env(ready, monkeypatch):
    for value in ("dev", "staging"):
        monkeypatch.setenv("APP_ENV", value)
        with pytest.raises(RuntimeError, match="APP_ENV"):
            main.prod_app()
    monkeypatch.delenv("APP_ENV")
    with pytest.raises(RuntimeError, match="APP_ENV"):
        main.prod_app()


def test_refuses_dev_variable(ready, monkeypatch):
    monkeypatch.setenv("DEV_JWT_PUBLIC_KEY", "x")
    with pytest.raises(RuntimeError, match="DEV_JWT_PUBLIC_KEY"):
        main.prod_app()


@pytest.mark.parametrize("name", ["DATABASE_URL", "ENTRA_TENANT_ID", "ENTRA_API_AUDIENCE",
                                  "WEB_ORIGIN", "AUDIT_FULL_VERIFY_SECONDS",
                                  "USER_DIRECTORY_JSON"])
def test_refuses_missing_variable(ready, monkeypatch, name):
    monkeypatch.delenv(name)
    with pytest.raises(RuntimeError, match=name):
        main.prod_app()


def test_refuses_bad_scan_seconds(ready, monkeypatch):
    monkeypatch.setenv("AUDIT_FULL_VERIFY_SECONDS", "abc")
    with pytest.raises(RuntimeError, match="AUDIT_FULL_VERIFY_SECONDS"):
        main.prod_app()


def test_refuses_malformed_user_directory(ready, monkeypatch):
    monkeypatch.setenv("USER_DIRECTORY_JSON", "{not json")
    with pytest.raises(RuntimeError, match="USER_DIRECTORY_JSON"):
        main.prod_app()


def test_refuses_pending_migrations(ready, monkeypatch, tmp_path):
    import db.migrate

    for p in db.migrate.MIGRATIONS_DIR.glob("*.sql"):
        (tmp_path / p.name).write_text("")
    (tmp_path / "9999_future.sql").write_text("")
    monkeypatch.setattr(db.migrate, "MIGRATIONS_DIR", tmp_path)
    with pytest.raises(RuntimeError, match="pending migrations: 9999"):
        main.prod_app()


def test_refuses_without_data_extract(clean_db, prod_env):
    with pytest.raises(RuntimeError, match="data extract"):
        main.prod_app()


def _count(pool) -> dict:
    with pool.connection() as conn:
        return {t: conn.execute(f"SELECT count(*) AS n FROM {t}").fetchone()["n"]
                for t in ("cases", "audit_log", "data_extracts", "schema_migrations")}


def test_happy_path_enforces_mfa_and_writes_nothing_on_startup(
        ready, monkeypatch, rsa_keys, make_token):
    import jwt

    from api.auth import JwtVerifier

    urls = []
    real = JwtVerifier.__init__

    def fake_init(self, key_or_url, audience, issuer, require_mfa=False):
        urls.append((key_or_url, audience, issuer, require_mfa))
        real(self, rsa_keys[1].decode(), audience, issuer, require_mfa)

    monkeypatch.setattr(JwtVerifier, "__init__", fake_init)
    before = _count(ready)
    app = main.prod_app()
    assert _count(ready) == before
    base = f"https://login.microsoftonline.com/{TENANT}"
    assert urls == [(f"{base}/discovery/v2.0/keys", AUD, f"{base}/v2.0", True)]
    assert isinstance(jwt.PyJWKClient, type)

    import api.auth as auth_mod
    import tests.api.conftest as c

    def tok(**kw):
        t = make_token("u1", "auditor", **kw)
        return {"Authorization": f"Bearer {t}"}

    # make_token uses the test issuer/audience; rebuild a verifier with them for the app
    app.state.verifier = auth_mod.JwtVerifier(
        rsa_keys[1].decode(), audience=c.AUDIENCE, issuer=c.ISSUER, require_mfa=True)
    with TestClient(app) as client:
        ok = client.get("/me", headers=tok(amr=["pwd", "mfa"]))
        assert ok.status_code == 200
        bad = client.get("/me", headers=tok(amr=["pwd"]))
        assert bad.status_code == 401
        assert bad.headers["www-authenticate"] == 'Bearer error="insufficient_claims"'
    with ready.connection() as conn:
        row = conn.execute(
            "SELECT action, detail FROM audit_log WHERE action = 'auth_failed'").fetchone()
    assert row is not None
    assert row["detail"]["reason"] == "mfa_required"
    assert row["detail"]["outcome"] == 401


def test_prod_app_never_schedules_the_chain_scan_in_the_api(ready, monkeypatch, rsa_keys):
    import threading

    from api.auth import JwtVerifier

    real = JwtVerifier.__init__

    def fake_init(self, key_or_url, audience, issuer, require_mfa=False):
        real(self, rsa_keys[1].decode(), audience, issuer, require_mfa)

    monkeypatch.setattr(JwtVerifier, "__init__", fake_init)
    app = main.prod_app()  # AUDIT_FULL_VERIFY_SECONDS=3600 is set and validated
    with TestClient(app):
        assert not any(t.name == "audit-full-verify" for t in threading.enumerate())


def test_prod_app_still_refuses_a_bad_scan_interval(ready, monkeypatch):
    monkeypatch.setenv("AUDIT_FULL_VERIFY_SECONDS", "0")
    with pytest.raises(RuntimeError):
        main.prod_app()


def test_prod_app_calls_the_check(ready, monkeypatch):
    def refuse(pool, group):
        raise RuntimeError("role refused")

    monkeypatch.setattr("db.roles.assert_runtime_role", refuse)
    monkeypatch.setattr(main, "create_app",
                        lambda *a, **k: pytest.fail("create_app reached"))
    with pytest.raises(RuntimeError, match="role refused"):
        main.prod_app()
