"""Platform administration: separate from business dashboards, aggregate-only views, audited actions, support
requests, regulatory data versioning, releases."""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import text

from tests.conftest import add_member, make_business, platform_user
from tests.helpers import product, sell


@pytest.fixture
def admin(client, admin_engine):  # type: ignore[no-untyped-def]
    return platform_user(client, admin_engine, "super_admin")


def test_overview_health_orgs_usage(client, admin):  # type: ignore[no-untyped-def]
    shop = make_business(client, "qsr", gst_status="unregistered")
    p = product(shop, "Veg Burger", "99")
    sell(shop, [{"product_id": p["id"], "qty": "1"}], [{"method": "cash", "amount": "99"}])
    ov = admin.get("/admin/overview")
    assert ov["businesses"]["by_status"]["active"] >= 1 and "mrr_basis" in ov["subscriptions"]
    h = admin.get("/admin/health")
    assert h["database"]["ok"] and h["redis"]["ok"] and h["database"]["schema_rev"]
    found = admin.get("/admin/orgs", params={"q": shop.org["name"]})
    assert found["total"] == 1 and found["items"][0]["last_sale_at"] is not None
    detail = admin.get(f"/admin/orgs/{shop.org_id}")
    assert detail["stores"] == 1 and "entitlements" in detail
    assert "sales" not in detail and "customers" not in detail  # aggregates only, no business records
    usage = admin.get("/admin/usage")
    row = next(r for r in usage["items"] if r["org_id"] == shop.org_id)
    assert row["bills"] == 1


def test_suspend_and_reactivate_business_is_audited(client, admin):  # type: ignore[no-untyped-def]
    shop = make_business(client, "kirana", gst_status="unregistered")
    admin.post(f"/admin/orgs/{shop.org_id}/status", {"status": "suspended", "reason": "Chargeback investigation"})
    r = shop.get("/products", expected=403)
    assert r["error"]["code"] == "org_suspended"
    admin.post(f"/admin/orgs/{shop.org_id}/status", {"status": "active", "reason": "Resolved"})
    shop.get("/products")
    log = [
        a for a in admin.get("/admin/audit") if a["action"] == "platform.org_status_changed" and a["org_id"] == shop.org_id
    ]
    assert [a["data"]["to"] for a in log] == ["active", "suspended"]
    assert log[0]["actor_email"] and log[0]["actor_name"]  # staff see who did it, not just an id


def test_support_requests(client, admin, admin_engine):  # type: ignore[no-untyped-def]
    owner = make_business(client, "kirana", gst_status="unregistered")
    cashier = add_member(owner, "cashier")
    cashier.post("/support/requests", {"subject": "Help", "body": "Printer"}, expected=403)
    req = owner.post(
        "/support/requests",
        {"subject": "Sync stuck", "body": "Local server shows 40 pending bills", "category": "sync", "priority": "high"},
        expected=201,
    )
    assert req["status"] == "open" and req["messages"][0]["author_kind"] == "customer"
    queue = admin.get("/admin/support", params={"status": "open"})
    assert any(r["id"] == req["id"] and r["org_name"] == owner.org["name"] for r in queue)
    assert admin.get(f"/admin/support/{req['id']}")["org_name"] == owner.org["name"]
    admin.post(f"/admin/support/{req['id']}/messages", {"body": "Please share /sync/local-status output"})
    detail = owner.get(f"/support/requests/{req['id']}")
    assert detail["status"] == "in_progress" and detail["messages"][-1]["author_kind"] == "platform"
    admin.patch(f"/admin/support/{req['id']}", {"status": "waiting_on_customer"})
    owner.post(f"/support/requests/{req['id']}/messages", {"body": "Here it is"})
    assert owner.get(f"/support/requests/{req['id']}")["status"] == "open"  # customer reply reopens
    assert admin.patch(f"/admin/support/{req['id']}", {"status": "resolved"})["resolved_at"]
    assert admin.patch(f"/admin/support/{req['id']}", {"status": "in_progress"})["resolved_at"] is None  # reopened
    other = make_business(client, "kirana", gst_status="unregistered")
    other.get(f"/support/requests/{req['id']}", expected=404)
    assert other.get("/support/requests") == []
    owner.post(f"/support/requests/{req['id']}/close")
    owner.post(f"/support/requests/{req['id']}/messages", {"body": "again"}, expected=409)
    with admin_engine.connect() as c, pytest.raises(Exception, match="append-only"):
        c.execute(text("DELETE FROM support_messages"))


def test_regulatory_versions_and_state_specific_checklist(client, admin):  # type: ignore[no-untyped-def]
    before = {r["key"]: r for r in admin.get("/admin/regulatory-parameters") if r["effective_to"] is None}
    cur = before["fssai.turnover_thresholds"]
    nxt = dt.date.today() + dt.timedelta(days=500)
    new = admin.post(
        "/admin/regulatory-parameters",
        {
            "key": "fssai.turnover_thresholds",
            "value": {**cur["value"], "registration_max_turnover": "20000000"},
            "effective_from": nxt.isoformat(),
            "source_url": "https://www.fssai.gov.in/example-future-order.pdf",
            "verified_on": dt.date.today().isoformat(),
            "rule_version": "test future order",
        },
        expected=201,
    )
    rows = [r for r in admin.get("/admin/regulatory-parameters") if r["key"] == "fssai.turnover_thresholds"]
    old = next(r for r in rows if r["id"] == cur["id"])
    assert old["effective_to"] == (nxt - dt.timedelta(days=1)).isoformat() and new["effective_to"] is None
    shop = make_business(client, "kirana", gst_status="unregistered")  # Delhi (state code 07)
    ref = {r["key"]: r for r in shop.get("/compliance/fssai")["guidance"]["reference"]}
    assert ref["fssai.turnover_thresholds"]["value"]["registration_max_turnover"] == "15000000"  # today's version
    admin.put(
        "/admin/compliance-catalogue",
        {
            "code": "delhi_health_trade_licence_test",
            "category": "trade_licence",
            "title": "Health trade licence (test)",
            "guidance": "Test item for Delhi only",
            "jurisdiction": "07",
            "tracks_expiry": True,
            "links": [{"label": "Official", "url": "https://example.gov.in"}],
        },
    )
    assert "delhi_health_trade_licence_test" in {r["code"] for r in shop.get("/compliance/requirements")}
    mumbai = make_business(
        client, "kirana", gst_status="unregistered", state="Maharashtra", state_code="27", city="Mumbai", pincode="400001"
    )
    assert "delhi_health_trade_licence_test" not in {r["code"] for r in mumbai.get("/compliance/requirements")}
    admin.put(
        "/admin/compliance-catalogue",
        {
            "code": "delhi_health_trade_licence_test",
            "category": "trade_licence",
            "title": "Health trade licence (test)",
            "guidance": "retired",
            "jurisdiction": "07",
            "is_active": False,
        },
    )
    assert "delhi_health_trade_licence_test" not in {r["code"] for r in shop.get("/compliance/requirements")}


def test_releases(client, admin):  # type: ignore[no-untyped-def]
    body = {"version": "1.4.2", "released_on": dt.date.today().isoformat(), "notes": "Bug fixes"}
    admin.post("/admin/releases", body, expected=201)
    assert admin.post("/admin/releases", body, expected=409)["error"]["code"] == "release_exists"
    assert any(r["version"] == "1.4.2" for r in admin.get("/admin/releases"))


def test_sentry_initialises_with_a_dsn():  # type: ignore[no-untyped-def]
    """sentry-sdk 3 removed `send_default_pii`; passing it crashed API startup whenever SENTRY_DSN was set."""
    import subprocess
    import sys

    code = (
        "from fastapi import FastAPI; from app.core.config import Settings;"
        "from app.core.observability import install_observability;"
        "import sentry_sdk;"
        "install_observability(FastAPI(), Settings(_env_file=None, environment='test',"
        " sentry_dsn='https://public@o0.ingest.sentry.invalid/1'));"
        "assert sentry_sdk.get_client().is_active(); print('ok')"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]


def test_traces_are_exported_over_otlp_with_http_and_sql_spans(client):  # type: ignore[no-untyped-def]
    """With OTEL_EXPORTER_OTLP_ENDPOINT set, a request produces spans (the HTTP route and its SQL) that reach the
    collector. Runs in a subprocess: the tracer provider is process-global."""
    import subprocess
    import sys

    code = """
import http.server, threading
from fastapi.testclient import TestClient
from opentelemetry import trace
from app.core.config import get_settings
from app.main import create_app

bodies = []
class Collector(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        bodies.append((self.path, self.headers.get("content-type"), self.rfile.read(int(self.headers["content-length"]))))
        self.send_response(200); self.end_headers()
    def log_message(self, *a): pass
srv = http.server.HTTPServer(("127.0.0.1", 0), Collector)
threading.Thread(target=srv.serve_forever, daemon=True).start()
settings = get_settings().model_copy(update={"otel_exporter_otlp_endpoint": f"http://127.0.0.1:{srv.server_port}/v1/traces"})
with TestClient(create_app(settings)) as c:
    r = c.post("/api/v1/auth/login", json={"email": "nobody@example.com", "password": "Wrong-pass-1"})
    assert r.status_code == 401, r.text
    assert c.get("/health/live").status_code == 200
trace.get_tracer_provider().force_flush()
assert bodies, "no spans exported"
path, ctype, data = bodies[0]
blob = b"".join(b for _, _, b in bodies)
assert path == "/v1/traces" and ctype == "application/x-protobuf", (path, ctype)
assert b"dukaaniq-api-cloud" in blob  # service name
assert b"/api/v1/auth/login" in blob  # the HTTP span carries the route
assert b"SELECT" in blob  # SQL spans from the same request
assert b"/health/live" not in blob  # health checks are not traced
print("ok")
"""
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert out.returncode == 0 and out.stdout.strip().endswith("ok"), (out.stdout[-1000:], out.stderr[-3000:])


def test_metrics_endpoint_requires_the_token_when_one_is_set(client, settings, monkeypatch):  # type: ignore[no-untyped-def]
    assert client.get("/metrics").status_code == 200  # no token configured (development)
    monkeypatch.setattr(settings, "metrics_token", "scrape-secret")
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 401
    r = client.get("/metrics", headers={"Authorization": "Bearer scrape-secret"})
    assert r.status_code == 200 and "dukaaniq_http_request_seconds" in r.text


def test_edge_metrics_report_the_sync_backlog(client, settings, admin_engine, monkeypatch):  # type: ignore[no-untyped-def]
    monkeypatch.setattr(settings, "deployment_mode", "edge")
    with admin_engine.connect() as c:
        pending = c.execute(text("SELECT count(*) FROM sync_outbox WHERE status = 'pending'")).scalar()
    body = client.get("/metrics").text
    assert f"dukaaniq_sync_outbox_pending {float(pending)}" in body


def test_worker_metrics_aggregate_forked_processes(tmp_path):  # type: ignore[no-untyped-def]
    """The Celery worker serves job outcomes on WORKER_METRICS_PORT; in multiprocess mode the counts written by forked
    children (simulated here by a second process) are summed, and task exceptions are counted."""
    import os
    import socket
    import subprocess
    import sys

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {**os.environ, "PROMETHEUS_MULTIPROC_DIR": str(tmp_path), "WORKER_METRICS_PORT": str(port), "ENVIRONMENT": "test"}
    child = "from app.core.observability import JOB_RUNS; JOB_RUNS.labels(task='forecast', outcome='completed').inc(2)"
    subprocess.run([sys.executable, "-c", child], env=env, check=True, timeout=60)
    parent = (
        "import urllib.request; from app import worker;"
        "worker._count_task_exception(sender=worker.extract_document);"
        "worker._start_metrics_server();"
        f"print(urllib.request.urlopen('http://127.0.0.1:{port}/metrics').read().decode())"
    )
    out = subprocess.run([sys.executable, "-c", parent], env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    from prometheus_client.parser import text_string_to_metric_families

    runs = {
        (smp.labels["task"], smp.labels["outcome"]): smp.value
        for fam in text_string_to_metric_families(out.stdout)
        if fam.name == "dukaaniq_job_runs"
        for smp in fam.samples
        if smp.name == "dukaaniq_job_runs_total"
    }
    assert runs[("forecast", "completed")] == 2.0
    assert runs[("extract_document", "exception")] == 1.0
    # every task has zero-valued failure series from start-up, so the first failure is an increase the alert sees
    assert runs[("nightly", "error")] == 0.0 and runs[("forecast", "failed")] == 0.0


def test_api_metrics_sum_uvicorn_worker_processes(tmp_path):  # type: ignore[no-untyped-def]
    """Cloud runs uvicorn --workers N with PROMETHEUS_MULTIPROC_DIR: whichever process answers the scrape reports
    the total of all of them."""
    import os
    import subprocess
    import sys

    env = {**os.environ, "PROMETHEUS_MULTIPROC_DIR": str(tmp_path), "ENVIRONMENT": "test"}
    bump = "from app.core.observability import HTTP_ERRORS; HTTP_ERRORS.labels('/api/v1/sales').inc()"
    for _ in range(2):  # two "worker processes"
        subprocess.run([sys.executable, "-c", bump], env=env, check=True, timeout=60)
    read = (
        "from prometheus_client import generate_latest; from app.core.observability import _registry;"
        "print(generate_latest(_registry()).decode())"
    )
    out = subprocess.run([sys.executable, "-c", read], env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    assert 'dukaaniq_http_errors_total{route="/api/v1/sales"} 2.0' in out.stdout


def test_metric_labels_are_full_route_templates(client):  # type: ignore[no-untyped-def]
    """Labels carry the full template (with /api/v1) and never ids: FastAPI reports nested routes relative to their
    include prefix, which once dropped /api/v1 and broke the billing-latency alert (route="/api/v1/sales")."""
    shop = make_business(client)
    p = product(shop, "Label test soap", "40")
    shop.get(f"/products/{p['id']}")
    body = client.get("/metrics").text
    assert 'route="/api/v1/products/{pid}"' in body
    assert 'route="/api/v1/auth/register"' in body
    assert p["id"] not in body
