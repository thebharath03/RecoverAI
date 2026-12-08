"""Phase 8 exit criterion: the dual-track ExecutionAdapter abstraction, the
formalized run_step() decision loop, per-case persistence, the approval
queue, and webhook decision-routing all work end to end.
"""

import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient

from decision import autonomy_gate
from env.simulator import Action, AttemptRecord, DeclineCode, State, StaticContext
from ledger.audit_log import connect as ledger_connect
from ledger.audit_log import fetch_case_trajectory, verify_chain
from orchestrator import approvals, case_store, loop
from orchestrator.adapters import ExecutionOutcome, RazorpayExecutionAdapter, SimulatedExecutionAdapter

SEED = 4242


def _fresh_state(amount_paise=300_000, decline_code=DeclineCode.OTHER, tenure_days=400) -> State:
    return State(
        static_context=StaticContext(amount_paise=amount_paise, decline_code=decline_code, tenure_days=tenure_days),
        history=(),
        elapsed_hours=5.0,
        version=0,
    )


# --- case_store ----------------------------------------------------------


def test_case_store_round_trips_state(tmp_path):
    conn = case_store.connect(str(tmp_path / "orch.db"))
    state = _fresh_state().append(Action.RECOVERY_NUDGE, success=False)

    created = case_store.create_case(conn, "case-1", "B", state)
    assert created.resolved is False

    fetched = case_store.get_case(conn, "case-1")
    assert fetched.state == state
    assert fetched.track == "B"

    case_store.save_case(conn, "case-1", state.append(Action.FULL_PAYMENT_LINK, success=True), resolved=True, resolution="SUCCEEDED")
    fetched2 = case_store.get_case(conn, "case-1")
    assert fetched2.resolved is True
    assert fetched2.resolution == "SUCCEEDED"
    assert len(fetched2.state.history) == 2


def test_get_or_create_case_only_calls_factory_once(tmp_path):
    conn = case_store.connect(str(tmp_path / "orch.db"))
    calls = []

    def factory():
        calls.append(1)
        return _fresh_state()

    case_store.get_or_create_case(conn, "case-x", "B", factory)
    case_store.get_or_create_case(conn, "case-x", "B", factory)
    assert len(calls) == 1


# --- approvals -------------------------------------------------------------


def test_approval_lifecycle_approve(tmp_path):
    conn = approvals.connect(str(tmp_path / "orch.db"))
    record = approvals.queue_approval(conn, "case-1", Action.FULL_PAYMENT_LINK.value, scored_at_version=0, ttl_seconds=3600)
    assert record.status == "PENDING"

    resolved, freshness = approvals.resolve_approval(conn, record.approval_id, approved=True)
    assert freshness.allowed
    assert resolved.status == "APPROVED"


def test_approval_lifecycle_reject(tmp_path):
    conn = approvals.connect(str(tmp_path / "orch.db"))
    record = approvals.queue_approval(conn, "case-1", Action.FULL_PAYMENT_LINK.value, scored_at_version=0, ttl_seconds=3600)

    resolved, freshness = approvals.resolve_approval(conn, record.approval_id, approved=False)
    assert freshness.allowed
    assert resolved.status == "REJECTED"


def test_approval_expires_past_ttl_even_if_approved(tmp_path):
    conn = approvals.connect(str(tmp_path / "orch.db"))
    record = approvals.queue_approval(conn, "case-1", Action.FULL_PAYMENT_LINK.value, scored_at_version=0, ttl_seconds=-1)

    resolved, freshness = approvals.resolve_approval(conn, record.approval_id, approved=True)
    assert not freshness.allowed
    assert resolved.status == "EXPIRED"


def test_resolved_approval_cannot_be_resolved_again(tmp_path):
    """A REJECTED approval must never be flippable to APPROVED later (it
    would then fire), and a double-click must not overwrite the outcome."""
    conn = approvals.connect(str(tmp_path / "orch.db"))
    record = approvals.queue_approval(conn, "case-1", Action.FULL_PAYMENT_LINK.value, scored_at_version=0, ttl_seconds=3600)
    approvals.resolve_approval(conn, record.approval_id, approved=False)

    with pytest.raises(approvals.ApprovalAlreadyResolvedError):
        approvals.resolve_approval(conn, record.approval_id, approved=True)
    assert approvals.get_approval(conn, record.approval_id).status == "REJECTED"


def test_failed_execution_reopens_the_approval(tmp_path, monkeypatch):
    """If executing an approved action raises (e.g. Razorpay keys missing),
    the approval goes back to PENDING so it can be retried, instead of
    being stranded as APPROVED-but-never-fired."""
    ledger_conn = ledger_connect(str(tmp_path / "ledger.db"))
    case_conn = case_store.connect(str(tmp_path / "orch.db"))
    approval_conn = approvals.connect(str(tmp_path / "orch.db"))

    forced = autonomy_gate.AutonomyResult(
        decision=autonomy_gate.AutonomyDecision.HOLD_FOR_APPROVAL, uncertainty=1.0, cutoff_uncertainty=0.01
    )
    monkeypatch.setattr(autonomy_gate, "check", lambda uncertainty: forced)

    case_id = "sim-case-reopen"
    state = _fresh_state()
    case_store.create_case(case_conn, case_id, "B", state)
    held = loop.run_step(ledger_conn, case_conn, approval_conn, case_id, state, SimulatedExecutionAdapter())

    class _ExplodingAdapter:
        def execute(self, *args, **kwargs):
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        loop.resolve_approval_and_execute(
            ledger_conn, case_conn, approval_conn, held.approval_id, approved=True, adapter=_ExplodingAdapter()
        )
    assert approvals.get_approval(approval_conn, held.approval_id).status == "PENDING"


# --- loop.run_step over Track B (simulated) --------------------------------


def test_run_step_track_b_runs_case_to_resolution(tmp_path):
    ledger_conn = ledger_connect(str(tmp_path / "ledger.db"))
    case_conn = case_store.connect(str(tmp_path / "orch.db"))
    approval_conn = approvals.connect(str(tmp_path / "orch.db"))
    adapter = SimulatedExecutionAdapter(rng=__import__("random").Random(SEED))

    case_id = "sim-case-1"
    state = _fresh_state()
    case_store.create_case(case_conn, case_id, "B", state)

    for _ in range(10):  # generous upper bound; MAX_ATTEMPTS caps it well below this
        case = case_store.get_case(case_conn, case_id)
        if case.resolved:
            break
        result = loop.run_step(ledger_conn, case_conn, approval_conn, case_id, case.state, adapter)
        if result.approval_id is not None:
            # Real uncertainty on this fresh state legitimately holds the
            # top-EV action for approval (see
            # test_run_step_holds_for_approval_when_uncertainty_is_high for
            # the isolated version of that path) - auto-approve here so
            # this test can exercise a full multi-step trajectory instead
            # of stalling on the queue.
            loop.resolve_approval_and_execute(
                ledger_conn, case_conn, approval_conn, result.approval_id, approved=True, adapter=adapter
            )
    else:
        pytest.fail("case never resolved")

    assert verify_chain(ledger_conn) is None
    final_case = case_store.get_case(case_conn, case_id)
    assert final_case.resolved is True
    assert final_case.resolution in {"SUCCEEDED", "EXHAUSTED", "STOPPED"}


def test_run_step_holds_for_approval_when_uncertainty_is_high(tmp_path, monkeypatch):
    ledger_conn = ledger_connect(str(tmp_path / "ledger.db"))
    case_conn = case_store.connect(str(tmp_path / "orch.db"))
    approval_conn = approvals.connect(str(tmp_path / "orch.db"))
    adapter = SimulatedExecutionAdapter()

    forced = autonomy_gate.AutonomyResult(
        decision=autonomy_gate.AutonomyDecision.HOLD_FOR_APPROVAL, uncertainty=1.0, cutoff_uncertainty=0.01
    )
    monkeypatch.setattr(autonomy_gate, "check", lambda uncertainty: forced)

    case_id = "sim-case-hold"
    state = _fresh_state()
    case_store.create_case(case_conn, case_id, "B", state)

    result = loop.run_step(ledger_conn, case_conn, approval_conn, case_id, state, adapter)

    assert result.executed is False
    assert result.resolved is False
    assert result.approval_id is not None

    pending = approvals.get_pending_for_case(approval_conn, case_id)
    assert len(pending) == 1
    assert pending[0].approval_id == result.approval_id

    # case state is untouched while the decision is held
    assert case_store.get_case(case_conn, case_id).state == state


def test_resolve_approval_and_execute_runs_the_held_action(tmp_path, monkeypatch):
    ledger_conn = ledger_connect(str(tmp_path / "ledger.db"))
    case_conn = case_store.connect(str(tmp_path / "orch.db"))
    approval_conn = approvals.connect(str(tmp_path / "orch.db"))
    adapter = SimulatedExecutionAdapter()

    forced = autonomy_gate.AutonomyResult(
        decision=autonomy_gate.AutonomyDecision.HOLD_FOR_APPROVAL, uncertainty=1.0, cutoff_uncertainty=0.01
    )
    monkeypatch.setattr(autonomy_gate, "check", lambda uncertainty: forced)

    case_id = "sim-case-hold-2"
    state = _fresh_state()
    case_store.create_case(case_conn, case_id, "B", state)
    held = loop.run_step(ledger_conn, case_conn, approval_conn, case_id, state, adapter)

    result = loop.resolve_approval_and_execute(
        ledger_conn, case_conn, approval_conn, held.approval_id, approved=True, adapter=adapter
    )

    assert result.executed is True
    assert result.new_state.version == state.version + 1
    assert verify_chain(ledger_conn) is None


def test_resolve_approval_and_execute_does_not_execute_on_rejection(tmp_path, monkeypatch):
    ledger_conn = ledger_connect(str(tmp_path / "ledger.db"))
    case_conn = case_store.connect(str(tmp_path / "orch.db"))
    approval_conn = approvals.connect(str(tmp_path / "orch.db"))
    adapter = SimulatedExecutionAdapter()

    forced = autonomy_gate.AutonomyResult(
        decision=autonomy_gate.AutonomyDecision.HOLD_FOR_APPROVAL, uncertainty=1.0, cutoff_uncertainty=0.01
    )
    monkeypatch.setattr(autonomy_gate, "check", lambda uncertainty: forced)

    case_id = "sim-case-reject"
    state = _fresh_state()
    case_store.create_case(case_conn, case_id, "B", state)
    held = loop.run_step(ledger_conn, case_conn, approval_conn, case_id, state, adapter)

    result = loop.resolve_approval_and_execute(
        ledger_conn, case_conn, approval_conn, held.approval_id, approved=False, adapter=adapter
    )

    assert result.executed is False
    assert case_store.get_case(case_conn, case_id).state == state


def test_rejected_case_is_stopped_logged_and_cannot_be_approved_afterward(tmp_path, monkeypatch):
    ledger_conn = ledger_connect(str(tmp_path / "ledger.db"))
    case_conn = case_store.connect(str(tmp_path / "orch.db"))
    approval_conn = approvals.connect(str(tmp_path / "orch.db"))
    adapter = SimulatedExecutionAdapter()

    forced = autonomy_gate.AutonomyResult(
        decision=autonomy_gate.AutonomyDecision.HOLD_FOR_APPROVAL, uncertainty=1.0, cutoff_uncertainty=0.01
    )
    monkeypatch.setattr(autonomy_gate, "check", lambda uncertainty: forced)

    case_id = "sim-case-reject-stop"
    state = _fresh_state()
    case_store.create_case(case_conn, case_id, "B", state)
    held = loop.run_step(ledger_conn, case_conn, approval_conn, case_id, state, adapter)

    result = loop.resolve_approval_and_execute(
        ledger_conn, case_conn, approval_conn, held.approval_id, approved=False, adapter=adapter
    )

    # the case is closed as STOPPED
    assert result.resolved is True
    assert result.resolution == "STOPPED"
    case = case_store.get_case(case_conn, case_id)
    assert case.resolved is True
    assert case.resolution == "STOPPED"

    # a ledger row records the rejection, and the chain still verifies
    rejection_rows = [
        row for row in fetch_case_trajectory(ledger_conn, case_id)
        if json.loads(row["execution_result"]).get("reason") == "APPROVAL_REJECTED"
    ]
    assert len(rejection_rows) == 1
    assert json.loads(rejection_rows[0]["execution_result"])["case_resolution"] == "STOPPED"
    assert verify_chain(ledger_conn) is None

    # approving afterward is refused and nothing executes
    with pytest.raises(approvals.ApprovalAlreadyResolvedError):
        loop.resolve_approval_and_execute(
            ledger_conn, case_conn, approval_conn, held.approval_id, approved=True, adapter=adapter
        )
    assert case_store.get_case(case_conn, case_id).state == state


# --- ledger case_id grouping across interleaved cases ----------------------


def test_ledger_groups_interleaved_cases_by_case_id(tmp_path):
    ledger_conn = ledger_connect(str(tmp_path / "ledger.db"))
    case_conn = case_store.connect(str(tmp_path / "orch.db"))
    approval_conn = approvals.connect(str(tmp_path / "orch.db"))
    adapter = SimulatedExecutionAdapter(rng=__import__("random").Random(SEED))

    for case_id in ("case-A", "case-B"):
        case_store.create_case(case_conn, case_id, "B", _fresh_state())

    # interleave one step per case, twice
    for _ in range(2):
        for case_id in ("case-A", "case-B"):
            case = case_store.get_case(case_conn, case_id)
            if not case.resolved:
                loop.run_step(ledger_conn, case_conn, approval_conn, case_id, case.state, adapter)

    assert verify_chain(ledger_conn) is None
    from ledger.audit_log import fetch_case_trajectory

    rows_a = fetch_case_trajectory(ledger_conn, "case-A")
    rows_b = fetch_case_trajectory(ledger_conn, "case-B")
    assert all(r["case_id"] == "case-A" for r in rows_a)
    assert all(r["case_id"] == "case-B" for r in rows_b)
    assert len(rows_a) + len(rows_b) <= 4  # at most 2 steps recorded per case


# --- RazorpayExecutionAdapter (Track A), network mocked --------------------


def test_razorpay_adapter_creates_link_and_appends_pending_attempt(monkeypatch):
    monkeypatch.setattr(
        "orchestrator.adapters.create_payment_link",
        lambda **kwargs: {"id": "plink_fake123", "short_url": "https://rzp.io/fake123"},
    )
    adapter = RazorpayExecutionAdapter()
    state = _fresh_state()

    outcome = adapter.execute(state, Action.FULL_PAYMENT_LINK, case_id="pay_fakecase1")

    assert isinstance(outcome, ExecutionOutcome)
    assert outcome.execution_result["pending_outcome"] is True
    assert outcome.execution_result["payment_link_id"] == "plink_fake123"
    assert len(outcome.new_state.history) == 1
    assert outcome.new_state.history[0].success is False  # placeholder, per module docstring
    assert outcome.resolved is False  # not exhausted, not yet confirmed


def test_razorpay_adapter_nudge_is_logged_noop(monkeypatch):
    called = []
    monkeypatch.setattr(
        "orchestrator.adapters.create_payment_link", lambda **kwargs: called.append(kwargs) or {}
    )
    adapter = RazorpayExecutionAdapter()
    state = _fresh_state()

    outcome = adapter.execute(state, Action.RECOVERY_NUDGE, case_id="pay_fakecase2")

    assert called == []  # never touched the payment-link API
    assert outcome.execution_result["channel"] == "none (logged only)"


# --- webhook route decision routing ----------------------------------------


WEBHOOK_SECRET = "test_webhook_secret"


def _signed_post(client, payload: dict):
    raw_body = json.dumps(payload, sort_keys=True).encode("utf-8")
    signature = hmac.new(WEBHOOK_SECRET.encode(), raw_body, hashlib.sha256).hexdigest()
    return client.post(
        "/webhooks/razorpay",
        data=raw_body,
        headers={"Content-Type": "application/json", "X-Razorpay-Signature": signature},
    )


@pytest.fixture
def webhook_client(tmp_path, monkeypatch):
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", WEBHOOK_SECRET)
    monkeypatch.setattr(
        "orchestrator.adapters.create_payment_link",
        lambda **kwargs: {"id": "plink_webhook_test", "short_url": "https://rzp.io/webhook_test"},
    )
    from api.main import app
    from api.routes import webhooks

    monkeypatch.setattr(webhooks, "LEDGER_DB_PATH", str(tmp_path / "ledger.db"))
    monkeypatch.setattr(webhooks, "ORCHESTRATOR_DB_PATH", str(tmp_path / "orch.db"))
    # Real Track A adapter, network mocked above - a real payment.failed
    # attempt is pending (unresolved) until a separate payment_link.paid
    # webhook confirms it, exactly like production. Using
    # SimulatedExecutionAdapter here instead would non-deterministically
    # resolve the case on the FIRST webhook (Track B knows outcomes
    # synchronously), which is exactly the asymmetry this route exists to
    # test - see orchestrator/adapters.py.
    app.dependency_overrides[webhooks.get_execution_adapter] = lambda: RazorpayExecutionAdapter()
    # raise_server_exceptions=False so a handler exception surfaces as a
    # real 500 response (like it would over actual HTTP) instead of
    # propagating into the test - needed to test the dedup-unclaim-on-
    # failure behavior below without every other test needing to know that.
    yield TestClient(app, raise_server_exceptions=False), tmp_path
    app.dependency_overrides.clear()


def test_webhook_payment_failed_runs_a_decision_step(webhook_client):
    client, tmp_path = webhook_client
    payload = {
        "entity": "event",
        "event": "payment.failed",
        "payload": {
            "payment": {
                "entity": {
                    "id": "pay_test_case_1",
                    "amount": 250_000,
                    "error_reason": "insufficient_funds",
                }
            }
        },
    }

    resp = _signed_post(client, payload)
    assert resp.status_code == 200

    case_conn = case_store.connect(str(tmp_path / "orch.db"))
    case = case_store.get_case(case_conn, "pay_test_case_1")
    assert case is not None
    assert case.state.static_context.decline_code == DeclineCode.INSUFFICIENT_FUNDS

    ledger_conn = ledger_connect(str(tmp_path / "ledger.db"))
    assert verify_chain(ledger_conn) is None
    rows = ledger_conn.execute("SELECT * FROM ledger_events WHERE case_id = ?", ("pay_test_case_1",)).fetchall()
    assert len(rows) == 1


def test_webhook_redelivery_is_deduplicated(webhook_client):
    """A redelivered payment.failed (same raw body, byte-identical
    signature) must not run the decision loop a second time - see
    razorpay_integration/webhook_dedup.py."""
    client, tmp_path = webhook_client
    payload = {
        "entity": "event",
        "event": "payment.failed",
        "payload": {
            "payment": {
                "entity": {
                    "id": "pay_test_case_dedup",
                    "amount": 250_000,
                    "error_reason": "insufficient_funds",
                }
            }
        },
    }

    first = _signed_post(client, payload)
    second = _signed_post(client, payload)
    assert first.status_code == 200
    assert second.status_code == 200
    assert "duplicate" in second.text

    ledger_conn = ledger_connect(str(tmp_path / "ledger.db"))
    rows = ledger_conn.execute(
        "SELECT * FROM ledger_events WHERE case_id = ?", ("pay_test_case_dedup",)
    ).fetchall()
    assert len(rows) == 1  # not 2 - the redelivery was ignored, not re-processed


def test_webhook_handler_failure_unclaims_dedup_so_retry_is_reprocessed(webhook_client, monkeypatch):
    """A handler exception must reverse the dedup claim - otherwise
    Razorpay's real retry-on-5xx behavior would be silently swallowed as
    a 'duplicate' of an attempt that never actually succeeded, and the
    event would be lost forever. See razorpay_integration/webhook_dedup.py."""
    client, tmp_path = webhook_client
    payload = {
        "entity": "event",
        "event": "payment.failed",
        "payload": {
            "payment": {
                "entity": {
                    "id": "pay_test_case_flaky",
                    "amount": 250_000,
                    "error_reason": "insufficient_funds",
                }
            }
        },
    }

    calls = {"n": 0}
    original_run_step = loop.run_step

    def flaky_run_step(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("simulated transient failure")
        return original_run_step(*args, **kwargs)

    monkeypatch.setattr(loop, "run_step", flaky_run_step)

    first = _signed_post(client, payload)
    assert first.status_code == 500

    second = _signed_post(client, payload)
    assert second.status_code == 200
    assert "duplicate" not in second.text  # the retry was reprocessed, not deduped away

    ledger_conn = ledger_connect(str(tmp_path / "ledger.db"))
    rows = ledger_conn.execute(
        "SELECT * FROM ledger_events WHERE case_id = ?", ("pay_test_case_flaky",)
    ).fetchall()
    assert len(rows) == 1  # exactly the successful second attempt


def test_webhook_payment_link_paid_resolves_case(webhook_client):
    client, tmp_path = webhook_client

    failed_payload = {
        "entity": "event",
        "event": "payment.failed",
        "payload": {
            "payment": {"entity": {"id": "pay_test_case_2", "amount": 100_000, "error_reason": "bank_timeout"}}
        },
    }
    assert _signed_post(client, failed_payload).status_code == 200

    paid_payload = {
        "entity": "event",
        "event": "payment_link.paid",
        "payload": {
            "payment_link": {
                "entity": {"id": "plink_abc", "reference_id": "pay_test_case_2:0"}
            }
        },
    }
    assert _signed_post(client, paid_payload).status_code == 200

    case_conn = case_store.connect(str(tmp_path / "orch.db"))
    case = case_store.get_case(case_conn, "pay_test_case_2")
    assert case.resolved is True
    assert case.resolution == "SUCCEEDED"


def test_webhook_rejects_bad_signature(webhook_client):
    client, _ = webhook_client
    raw_body = json.dumps({"event": "payment.failed"}, sort_keys=True).encode("utf-8")
    resp = client.post(
        "/webhooks/razorpay",
        data=raw_body,
        headers={"Content-Type": "application/json", "X-Razorpay-Signature": "0" * 64},
    )
    assert resp.status_code == 400


def test_webhook_rejects_malformed_json_even_with_valid_signature(webhook_client):
    """A correct signature only proves the secret matches - it says
    nothing about whether the signed bytes parse as JSON."""
    client, _ = webhook_client
    raw_body = b"not-json-but-still-signed-correctly"
    signature = hmac.new(WEBHOOK_SECRET.encode(), raw_body, hashlib.sha256).hexdigest()
    resp = client.post(
        "/webhooks/razorpay",
        data=raw_body,
        headers={"Content-Type": "application/json", "X-Razorpay-Signature": signature},
    )
    assert resp.status_code == 400


def test_rejected_approval_writes_a_ledger_entry_and_chain_still_verifies(tmp_path, monkeypatch):
    from ledger.audit_log import verify_chain

    ledger_conn = ledger_connect(str(tmp_path / "ledger.db"))
    case_conn = case_store.connect(str(tmp_path / "orch.db"))
    approval_conn = approvals.connect(str(tmp_path / "orch.db"))

    forced = autonomy_gate.AutonomyResult(
        decision=autonomy_gate.AutonomyDecision.HOLD_FOR_APPROVAL, uncertainty=1.0, cutoff_uncertainty=0.01
    )
    monkeypatch.setattr(autonomy_gate, "check", lambda uncertainty: forced)

    case_id = "sim-case-reject-ledger"
    state = _fresh_state()
    case_store.create_case(case_conn, case_id, "B", state)
    held = loop.run_step(ledger_conn, case_conn, approval_conn, case_id, state, SimulatedExecutionAdapter())
    rows_before = ledger_conn.execute("SELECT COUNT(*) FROM ledger_events").fetchone()[0]

    loop.resolve_approval_and_execute(
        ledger_conn, case_conn, approval_conn, held.approval_id, approved=False, adapter=SimulatedExecutionAdapter()
    )

    rows = ledger_conn.execute(
        "SELECT chosen_action, execution_result FROM ledger_events WHERE case_id = ? ORDER BY event_id", (case_id,)
    ).fetchall()
    assert ledger_conn.execute("SELECT COUNT(*) FROM ledger_events").fetchone()[0] == rows_before + 1
    last = json.loads(rows[-1]["execution_result"])
    assert last["reason"] == "APPROVAL_REJECTED"
    assert last["case_resolution"] == "STOPPED"
    assert verify_chain(ledger_conn) is None


# --- policy gate runs BEFORE an action is queued for a human ---------------


def _force_hold(monkeypatch):
    forced = autonomy_gate.AutonomyResult(
        decision=autonomy_gate.AutonomyDecision.HOLD_FOR_APPROVAL, uncertainty=1.0, cutoff_uncertainty=0.01
    )
    monkeypatch.setattr(autonomy_gate, "check", lambda uncertainty: forced)


def test_policy_blocked_candidate_is_refused_and_never_queued_for_approval(tmp_path, monkeypatch):
    """The autonomy gate WOULD hold this action for a human, but the policy
    gate (retry gap not elapsed) refuses it first: it is logged as refused
    with its reason code and no approval row is ever created."""
    ledger_conn = ledger_connect(str(tmp_path / "ledger.db"))
    case_conn = case_store.connect(str(tmp_path / "orch.db"))
    approval_conn = approvals.connect(str(tmp_path / "orch.db"))
    _force_hold(monkeypatch)

    # One attempt at hour 0, now only 10h later: inside MIN_RETRY_GAP_HOURS.
    base = _fresh_state()
    state = State(
        static_context=base.static_context,
        history=(AttemptRecord(action=Action.FULL_PAYMENT_LINK, success=False, elapsed_hours_at_attempt=0.0),),
        elapsed_hours=10.0,
        version=1,
    )
    case_id = "sim-case-blocked-before-queue"
    case_store.create_case(case_conn, case_id, "B", state)

    result = loop.run_step(ledger_conn, case_conn, approval_conn, case_id, state, SimulatedExecutionAdapter())

    assert result.executed is False
    assert result.approval_id is None
    assert approvals.list_pending(approval_conn) == []
    assert approval_conn.execute("SELECT COUNT(*) FROM approvals").fetchone()[0] == 0

    (row,) = fetch_case_trajectory(ledger_conn, case_id)
    assert row["policy_gate_result"] == "BLOCKED"
    assert row["policy_gate_reason"] == "MIN_RETRY_GAP_NOT_ELAPSED"
    assert json.loads(row["execution_result"])["reason"] == "POLICY_GATE_BLOCKED"
    # the ledger still records what the autonomy gate said
    assert json.loads(row["autonomy_gate_result"])["decision"] == "HOLD_FOR_APPROVAL"
    assert verify_chain(ledger_conn) is None
    # case state untouched, still open
    assert case_store.get_case(case_conn, case_id).state == state


def test_policy_permitted_held_action_is_still_queued_as_before(tmp_path, monkeypatch):
    ledger_conn = ledger_connect(str(tmp_path / "ledger.db"))
    case_conn = case_store.connect(str(tmp_path / "orch.db"))
    approval_conn = approvals.connect(str(tmp_path / "orch.db"))
    _force_hold(monkeypatch)

    case_id = "sim-case-permitted-held"
    state = _fresh_state()
    case_store.create_case(case_conn, case_id, "B", state)

    result = loop.run_step(ledger_conn, case_conn, approval_conn, case_id, state, SimulatedExecutionAdapter())

    assert result.executed is False and result.resolved is False
    (pending,) = approvals.list_pending(approval_conn)
    assert pending.approval_id == result.approval_id
    assert pending.case_id == case_id
    assert pending.action == result.chosen.value

    (row,) = fetch_case_trajectory(ledger_conn, case_id)
    assert row["policy_gate_result"] == "ALLOWED"  # the gate ran and passed
    assert row["policy_gate_reason"] is None
    assert row["chosen_action"] == result.chosen.value
    exec_result = json.loads(row["execution_result"])
    assert exec_result == {"executed": False, "reason": "HELD_FOR_APPROVAL", "approval_id": result.approval_id}
    assert json.loads(row["autonomy_gate_result"])["decision"] == "HOLD_FOR_APPROVAL"
