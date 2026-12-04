"""Test harness. Requires the docker-compose Postgres (port 5433) and Redis.

The test database `dukaaniq_test` is rebuilt from Alembic migrations once per session (so migrations are tested),
and the API connects as the non-superuser `dukaaniq_app` role (so RLS is exercised exactly as in production).
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from typing import Any

PG = os.environ.get("TEST_PG_HOSTPORT", "localhost:5433")
os.environ.update(
    {
        "ENVIRONMENT": "test",
        "DATABASE_URL": f"postgresql+psycopg://dukaaniq_app:dukaaniq_app_dev@{PG}/dukaaniq_test",
        "DATABASE_ADMIN_URL": f"postgresql+psycopg://dukaaniq_admin:dukaaniq_admin_dev@{PG}/dukaaniq_test",
        "REDIS_URL": os.environ.get("TEST_REDIS_URL", "redis://localhost:6380/15"),
        "LOGIN_RATE_LIMIT_PER_MINUTE": "100000",
        "LICENSING_RATE_LIMIT_PER_HOUR": "100000",
        "JWT_SECRET": "test-secret-not-for-production-use-0123456789",
        "LLM_PROVIDER": "none",
        "STORAGE_LOCAL_PATH": "/tmp/dukaaniq-test-objects",
        "MODEL_ARTIFACT_PATH": "/tmp/dukaaniq-test-models",
        "LOG_LEVEL": "WARNING",
    }
)

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from app.core.config import get_settings  # noqa: E402

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def rebuild_database(admin_url: str) -> None:
    eng = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with eng.connect() as c:
        c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        c.execute(text("CREATE SCHEMA public"))
    eng.dispose()
    cfg = Config(os.path.join(HERE, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(HERE, "migrations"))
    cfg.cmd_opts = type("o", (), {"x": [f"db_url={admin_url}"]})()  # type: ignore[assignment]
    command.upgrade(cfg, "head")


@pytest.fixture(scope="session")
def settings():  # type: ignore[no-untyped-def]
    get_settings.cache_clear()
    return get_settings()


@pytest.fixture(scope="session")
def app(settings):  # type: ignore[no-untyped-def]
    rebuild_database(settings.database_admin_url)
    from app.main import create_app

    application = create_app(settings)
    return application


@pytest.fixture(scope="session")
def client(app) -> Iterator[TestClient]:  # type: ignore[no-untyped-def]
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="session")
def admin_engine(settings):  # type: ignore[no-untyped-def]
    eng = create_engine(settings.database_admin_url)
    yield eng
    eng.dispose()


def uniq(prefix: str = "u") -> str:
    return f"{prefix}{uuid.uuid4().hex[:10]}"


class Api:
    """Thin helper around TestClient that carries auth + tenant headers."""

    def __init__(self, client: TestClient, token: str, org_id: str | None = None, store_id: str | None = None):
        self.c, self.token, self.org_id, self.store_id = client, token, org_id, store_id

    def headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        h = {"Authorization": f"Bearer {self.token}"}
        if self.org_id:
            h["X-Org-Id"] = self.org_id
        if self.store_id:
            h["X-Store-Id"] = self.store_id
        return {**h, **(extra or {})}

    def _call(self, method: str, path: str, expected: int | None, **kw: Any) -> Any:
        headers = self.headers(kw.pop("headers", None))
        r = self.c.request(method, f"/api/v1{path}", headers=headers, **kw)
        if expected is not None:
            assert r.status_code == expected, f"{method} {path} -> {r.status_code}: {r.text}"
        return r.json() if r.headers.get("content-type", "").startswith("application/json") else r

    def get(self, path: str, expected: int | None = 200, **kw: Any) -> Any:
        return self._call("GET", path, expected, **kw)

    def post(self, path: str, json: Any = None, expected: int | None = 200, **kw: Any) -> Any:
        return self._call("POST", path, expected, json=json, **kw)

    def patch(self, path: str, json: Any = None, expected: int | None = 200, **kw: Any) -> Any:
        return self._call("PATCH", path, expected, json=json, **kw)

    def put(self, path: str, json: Any = None, expected: int | None = 200, **kw: Any) -> Any:
        return self._call("PUT", path, expected, json=json, **kw)

    def delete(self, path: str, expected: int | None = 200, **kw: Any) -> Any:
        return self._call("DELETE", path, expected, **kw)


def register(client: TestClient, email: str | None = None, password: str = "Passw0rd!x") -> tuple[str, str]:
    email = email or f"{uniq()}@example.com"
    r = client.post("/api/v1/auth/register", json={"full_name": "Test User", "email": email, "password": password})
    assert r.status_code == 201, r.text
    return r.json()["access_token"], email


def make_business(client: TestClient, business_type: str = "kirana", **extra: Any) -> Api:
    token, email = register(client)
    body = {
        "name": f"Shop {uniq()}",
        "business_type": business_type,
        "state": "Delhi",
        "state_code": "07",
        "city": "New Delhi",
        "pincode": "110001",
        **extra,
    }
    r = client.post("/api/v1/orgs", json=body, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 201, r.text
    data = r.json()
    api = Api(client, data["access_token"], data["org"]["id"], data["store"]["id"])
    api.email = email  # type: ignore[attr-defined]
    api.org = data["org"]  # type: ignore[attr-defined]
    return api


def add_member(owner: Api, role_code: str) -> Api:
    email = f"{uniq()}@example.com"
    owner.post(
        "/members",
        {"email": email, "full_name": f"{role_code} user", "role_code": role_code, "temporary_password": "TempPassw0rd!"},
        expected=201,
    )
    r = owner.c.post("/api/v1/auth/login", json={"email": email, "password": "TempPassw0rd!"})
    assert r.status_code == 200, r.text
    return Api(owner.c, r.json()["access_token"], owner.org_id, owner.store_id)


@pytest.fixture
def kirana(client: TestClient) -> Api:
    return make_business(client, "kirana", gst_status="unregistered")


def platform_user(client: TestClient, admin_engine: Any, role: str = "super_admin") -> Api:
    """A DukaanIQ staff account (platform role set directly in the DB, as the CLI does)."""
    token, email = register(client)
    with admin_engine.begin() as c:
        c.execute(text("UPDATE users SET platform_role = :r WHERE email = :e"), {"r": role, "e": email})
    api = Api(client, token)
    api.email = email  # type: ignore[attr-defined]
    return api
