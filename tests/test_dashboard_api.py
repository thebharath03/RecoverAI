"""Phase 10 exit criterion: the dashboard's read/action API - cases,
approvals, scorecard - works against the same FastAPI app webhooks.py
already covers in tests/test_orchestrator.py, with a fresh sqlite db per
test via dependency overrides.
"""

import json

import pytest
from fastapi.testclient import TestClient

from decision import autonomy_gate
from env.simulator import DeclineCode, State, StaticContext
from ledger.audit_log import connect as ledger_connect
from orchestrator import approvals as approvals_store
from orchestrator import case_store, loop
from orchestrator.adapters import SimulatedExecutionAdapter


def _fresh_state(amount_paise=300_000, decline_code=DeclineCode.OTHER, tenure_days=400) -> State:
    return State(
        static_context=StaticContext(amount_paise=amount_paise, decline_code=decline_code, tenure_days=tenure_days),
        history=(),
        elapsed_hours=5.0,
        version=0,
    )


@pytest.fixture
def dashboard_client(tmp_path):
    # FastAPI's Depends(callable) binds the callable OBJECT at route
    # registration time (import time) - monkeypatching api.db's attributes
    # afterward would not reach already-registered routes. The correct
    # override point is app.dependency_overrides, keyed by that same
    # callable object - cases.py/approvals.py all import the identical
    # get_*_conn functions from api.db, so overriding them here once
    # covers every route that depends on them.
    from api import db
    from api.main import app
    from api.routes.webhooks import get_execution_adapter

    ledger_path = str(tmp_path / "ledger.db")
    orch_path = str(tmp_path / "orch.db")

    app.dependency_overrides[db.get_ledger_conn] = lambda: ledger_connect(ledger_path)
    app.dependency_overrides[db.get_case_conn] = lambda: case_store.connect(orch_path)
    app.dependency_overrides[db.get_approval_conn] = lambda: approvals_store.connect(orch_path)
    app.dependency_overrides[get_execution_adapter] = lambda: SimulatedExecutionAdapter()
    yield TestClient(app), ledger_path, orch_path
    app.dependency_overrides.clear()


def test_list_cases_empty_then_populated(dashboard_client):
    client, _, orch_path = dashboard_client
    assert client.get("/cases").json() == []

    conn = case_store.connect(orch_path)
    case_store.create_case(conn, "case-1", "B", _fresh_state())

    resp = client.get("/cases")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 1
    assert body[0]["case_id"] == "case-1"
    assert body[0]["decline_code"] == "OTHER"
    assert body[0]["resolved"] is False


def test_get_one_case_404_when_missing(dashboard_client):
    client, _, _ = dashboard_client
    resp = client.get("/cases/does-not-exist")
    assert resp.status_code == 404


def test_get_case_ledger_reflects_a_real_decision(dashboard_client):
    client, ledger_path, orch_path = dashboard_client
    ledger_conn = ledger_connect(ledger_path)
    case_conn = case_store.connect(orch_path)
    approval_conn = approvals_store.connect(orch_path)
    adapter = SimulatedExecutionAdapter()

    case_id = "case-ledger-1"
    state = _fresh_state()
    case_store.create_case(case_conn, case_id, "B", state)
    loop.run_step(ledger_conn, case_conn, approval_conn, case_id, state, adapter)

    resp = client.get(f"/cases/{case_id}/ledger")
    assert resp.status_code == 200
    rows = resp.json()
    assert len(rows) == 1
    assert rows[0]["case_id"] == case_id
    assert "entry_hash" in rows[0]


def test_pending_approvals_lifecycle(dashboard_client, monkeypatch):
    client, ledger_path, orch_path = dashboard_client
    ledger_conn = ledger_connect(ledger_path)
    case_conn = case_store.connect(orch_path)
    approval_conn = approvals_store.connect(orch_path)
    adapter = SimulatedExecutionAdapter()

    forced = autonomy_gate.AutonomyResult(
        decision=autonomy_gate.AutonomyDecision.HOLD_FOR_APPROVAL, uncertainty=1.0, cutoff_uncertainty=0.01
    )
    monkeypatch.setattr(autonomy_gate, "check", lambda uncertainty: forced)

    case_id = "case-hold-1"
    state = _fresh_state()
    case_store.create_case(case_conn, case_id, "B", state)
    held = loop.run_step(ledger_conn, case_conn, approval_conn, case_id, state, adapter)
    assert held.approval_id is not None

    pending = client.get("/approvals/pending").json()
    assert len(pending) == 1
    assert pending[0]["approval_id"] == held.approval_id
    assert pending[0]["case_id"] == case_id

    resp = client.post(f"/approvals/{held.approval_id}/resolve", json={"approved": True})
    assert resp.status_code == 200
    body = resp.json()
    assert body["executed"] is True

    assert client.get("/approvals/pending").json() == []


def test_resolving_an_already_resolved_approval_409s(dashboard_client):
    client, _, orch_path = dashboard_client
    conn = approvals_store.connect(orch_path)
    record = approvals_store.queue_approval(conn, "case-1", "FULL_PAYMENT_LINK", scored_at_version=0, ttl_seconds=3600)
    approvals_store.resolve_approval(conn, record.approval_id, approved=False)

    resp = client.post(f"/approvals/{record.approval_id}/resolve", json={"approved": True})
    assert resp.status_code == 409


def test_missing_razorpay_keys_is_503_not_404(dashboard_client, monkeypatch):
    """Regression: a missing RAZORPAY_KEY_ID used to surface as a KeyError
    that the route's `except KeyError` reported as '404 no approval'."""
    from api.main import app
    from api.routes.webhooks import get_execution_adapter
    from razorpay_integration.payment_links import RazorpayConfigError

    client, ledger_path, orch_path = dashboard_client

    class _NoKeysAdapter:
        def execute(self, *args, **kwargs):
            raise RazorpayConfigError("RAZORPAY_KEY_ID is not set")

    app.dependency_overrides[get_execution_adapter] = lambda: _NoKeysAdapter()

    forced = autonomy_gate.AutonomyResult(
        decision=autonomy_gate.AutonomyDecision.HOLD_FOR_APPROVAL, uncertainty=1.0, cutoff_uncertainty=0.01
    )
    monkeypatch.setattr(autonomy_gate, "check", lambda uncertainty: forced)

    ledger_conn = ledger_connect(ledger_path)
    case_conn = case_store.connect(orch_path)
    approval_conn = approvals_store.connect(orch_path)
    case_store.create_case(case_conn, "case-nokeys", "B", _fresh_state())
    held = loop.run_step(ledger_conn, case_conn, approval_conn, "case-nokeys", _fresh_state(), SimulatedExecutionAdapter())

    resp = client.post(f"/approvals/{held.approval_id}/resolve", json={"approved": True})
    assert resp.status_code == 503
    assert "RAZORPAY_KEY_ID" in resp.json()["detail"]
    assert approvals_store.get_approval(approval_conn, held.approval_id).status == "PENDING"


def test_resolve_unknown_approval_404s(dashboard_client):
    client, _, _ = dashboard_client
    resp = client.post("/approvals/999999/resolve", json={"approved": True})
    assert resp.status_code == 404


def test_scorecard_endpoint_reads_generated_file(dashboard_client, tmp_path, monkeypatch):
    client, _, _ = dashboard_client
    from api.routes import scorecard as scorecard_route

    scorecard_path = tmp_path / "scorecard.json"
    scorecard_path.write_text(json.dumps({"n_cases": 5, "scorecards": {}}))
    monkeypatch.setattr(scorecard_route, "SCORECARD_PATH", str(scorecard_path))

    resp = client.get("/scorecard")
    assert resp.status_code == 200
    assert resp.json()["n_cases"] == 5


def test_scorecard_endpoint_404_when_not_generated(dashboard_client, tmp_path, monkeypatch):
    client, _, _ = dashboard_client
    from api.routes import scorecard as scorecard_route

    monkeypatch.setattr(scorecard_route, "SCORECARD_PATH", str(tmp_path / "missing.json"))

    resp = client.get("/scorecard")
    assert resp.status_code == 404


def _held_link_approval(client_fixture, monkeypatch, case_id):
    _, ledger_path, orch_path = client_fixture
    forced = autonomy_gate.AutonomyResult(
        decision=autonomy_gate.AutonomyDecision.HOLD_FOR_APPROVAL, uncertainty=1.0, cutoff_uncertainty=0.01
    )
    monkeypatch.setattr(autonomy_gate, "check", lambda uncertainty: forced)
    ledger_conn = ledger_connect(ledger_path)
    case_conn = case_store.connect(orch_path)
    approval_conn = approvals_store.connect(orch_path)
    state = _fresh_state()
    case_store.create_case(case_conn, case_id, "B", state)
    held = loop.run_step(ledger_conn, case_conn, approval_conn, case_id, state, SimulatedExecutionAdapter())
    return held, approval_conn


def test_razorpay_api_failure_is_502_readable_and_retryable(dashboard_client, monkeypatch):
    """A Razorpay rate limit / 4xx / 5xx during approve->execute is an
    upstream failure: 502 with a readable message, the approval stays
    PENDING, and a retry once Razorpay recovers succeeds with exactly one link."""
    import razorpay

    from api.main import app
    from api.routes.webhooks import get_execution_adapter
    from orchestrator import adapters
    from orchestrator.adapters import RazorpayExecutionAdapter

    client, _, _ = dashboard_client
    app.dependency_overrides[get_execution_adapter] = lambda: RazorpayExecutionAdapter()
    held, approval_conn = _held_link_approval(dashboard_client, monkeypatch, "case-502")
    assert held.chosen.value != "RECOVERY_NUDGE", "test needs a real-link action"

    calls = []

    def flaky_create(**kwargs):
        calls.append(kwargs["reference_id"])
        if len(calls) == 1:
            raise razorpay.errors.BadRequestError("Too many requests")
        return {"id": "plink_TEST1", "short_url": "https://rzp.io/test/1"}

    monkeypatch.setattr(adapters, "create_payment_link", flaky_create)

    resp = client.post(f"/approvals/{held.approval_id}/resolve", json={"approved": True})
    assert resp.status_code == 502
    assert "rate-limiting" in resp.json()["detail"]
    assert "Traceback" not in resp.json()["detail"]
    assert approvals_store.get_approval(approval_conn, held.approval_id).status == "PENDING"
    assert len(client.get("/approvals/pending").json()) == 1

    retry = client.post(f"/approvals/{held.approval_id}/resolve", json={"approved": True})
    assert retry.status_code == 200
    assert retry.json()["executed"] is True
    assert calls[0] == calls[1], "retry must reuse the same reference_id (idempotent)"
    assert client.get("/approvals/pending").json() == []


def test_razorpay_server_error_is_502_too(dashboard_client, monkeypatch):
    import razorpay

    from api.main import app
    from api.routes.webhooks import get_execution_adapter
    from orchestrator import adapters
    from orchestrator.adapters import RazorpayExecutionAdapter

    client, _, _ = dashboard_client
    app.dependency_overrides[get_execution_adapter] = lambda: RazorpayExecutionAdapter()
    held, approval_conn = _held_link_approval(dashboard_client, monkeypatch, "case-502b")

    def boom(**kwargs):
        raise razorpay.errors.ServerError("upstream exploded")

    monkeypatch.setattr(adapters, "create_payment_link", boom)
    resp = client.post(f"/approvals/{held.approval_id}/resolve", json={"approved": True})
    assert resp.status_code == 502
    assert "upstream exploded" in resp.json()["detail"]
    assert approvals_store.get_approval(approval_conn, held.approval_id).status == "PENDING"


def test_dashboard_mount_serves_dist_built_after_startup(tmp_path, caplog):
    """dist/ is missing when the app is created (warning logged), then built;
    the next request serves it with no restart."""
    import logging

    from fastapi import FastAPI

    from api.main import mount_dashboard

    app = FastAPI()
    dist = tmp_path / "dist"
    with caplog.at_level(logging.WARNING, logger="api.main"):
        mount_dashboard(app, dist)
    assert "dashboard/dist not found" in caplog.text

    client = TestClient(app)
    assert client.get("/").status_code == 404

    dist.mkdir()
    (dist / "index.html").write_text("<html>built later</html>")
    resp = client.get("/")
    assert resp.status_code == 200
    assert "built later" in resp.text


# --- Phase 10 polish: ledger verify + case list status ----------------------


def test_ledger_verify_empty_clean_then_detects_tampering(dashboard_client, monkeypatch):
    client, ledger_path, orch_path = dashboard_client

    empty = client.get("/ledger/verify").json()
    assert empty == {"verified": True, "event_count": 0, "first_broken_event_id": None}

    held, _ = _held_link_approval(dashboard_client, monkeypatch, "case-verify")
    clean = client.get("/ledger/verify").json()
    assert clean["verified"] is True
    assert clean["event_count"] >= 1
    assert clean["first_broken_event_id"] is None

    conn = ledger_connect(ledger_path)
    conn.execute("UPDATE ledger_events SET chosen_action = 'TAMPERED' WHERE event_id = 1")
    conn.commit()

    broken = client.get("/ledger/verify").json()
    assert broken["verified"] is False
    assert broken["first_broken_event_id"] == 1
    assert broken["event_count"] == clean["event_count"]


def test_case_list_shows_latest_action_and_held_flag(dashboard_client, monkeypatch):
    client, _, _ = dashboard_client
    held, _ = _held_link_approval(dashboard_client, monkeypatch, "case-held-list")

    (case,) = client.get("/cases").json()
    assert case["case_id"] == "case-held-list"
    assert case["held"] is True
    assert case["pending_approval_id"] == held.approval_id
    assert case["latest_action"] == held.chosen.value

    # Once resolved the HELD flag clears and the executed action is the latest.
    assert client.post(f"/approvals/{held.approval_id}/resolve", json={"approved": True}).status_code == 200
    (case,) = client.get("/cases").json()
    assert case["held"] is False
    assert case["pending_approval_id"] is None
    assert case["latest_action"] == held.chosen.value


def test_case_list_without_ledger_events_has_no_latest_action(dashboard_client):
    client, _, orch_path = dashboard_client
    case_store.create_case(case_store.connect(orch_path), "case-no-ledger", "B", _fresh_state())
    (case,) = client.get("/cases").json()
    assert case["latest_action"] is None
    assert case["held"] is False


@pytest.mark.parametrize(
    "connect",
    [ledger_connect, case_store.connect, approvals_store.connect],
    ids=["ledger", "case_store", "approvals"],
)
def test_connections_are_usable_from_another_thread(connect, tmp_path):
    """Regression: FastAPI runs a sync dependency (which opens the sqlite
    connection) and the endpoint body in DIFFERENT worker threads. With
    sqlite's default check_same_thread=True, concurrent browser requests to
    /cases returned 500 ('SQLite objects created in a thread can only be
    used in that same thread'). Each request has its own connections, used
    one step at a time, so check_same_thread=False is safe. Deterministic:
    open in this thread, use in another."""
    from concurrent.futures import ThreadPoolExecutor

    conn = connect(str(tmp_path / "x.db"))
    with ThreadPoolExecutor(max_workers=1) as pool:
        assert pool.submit(lambda: conn.execute("SELECT 1").fetchone()[0]).result() == 1
