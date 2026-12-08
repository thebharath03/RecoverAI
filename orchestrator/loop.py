"""The formalized decision loop: score -> autonomy gate -> policy gate ->
staleness gate -> execute -> ledger write.

This is exactly the sequence tests/test_audit_ledger.py's
_run_one_trajectory proved end-to-end for Phase 7's exit criterion,
generalized in the three ways that test's docstring deferred to Phase 8:

  1. dispatches execution through either ExecutionAdapter track
     (orchestrator/adapters.py) instead of calling env.step() directly
  2. tags every ledger row with a case_id (ledger/audit_log.py) so many
     cases can interleave through one ledger file
  3. HOLD_FOR_APPROVAL actually queues (orchestrator/approvals.py) instead
     of the test's "break the loop" shortcut

Unlike the test's rollout() shape - one Python loop that runs a case to
completion - run_step() advances a case by exactly ONE decision and
returns. It is driven one webhook event at a time
(api/routes/webhooks.py); the "loop" is the sequence of webhook calls over
a case's lifetime, not a loop in this module.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Optional, Union

from decision import autonomy_gate, policy_gate, staleness_gate
from decision.ev import ev
from env.simulator import Action, State, Terminal, permitted_actions
from ledger.audit_log import DecisionEvent, write
from modeling.predict import predict_with_uncertainty
from orchestrator import approvals, case_store
from orchestrator.adapters import ExecutionAdapter

DEFAULT_APPROVAL_TTL_SECONDS = 24 * 3600.0  # a held decision expires stale after 1 day unresolved


def state_snapshot(state: State) -> dict:
    return {
        "amount_paise": state.static_context.amount_paise,
        "decline_code": state.static_context.decline_code.value,
        "tenure_days": state.static_context.tenure_days,
        "elapsed_hours": state.elapsed_hours,
        "attempt_index": len(state.history),
        "version": state.version,
    }


def _autonomy_json(result: autonomy_gate.AutonomyResult) -> dict:
    return {
        "decision": result.decision.value,
        "uncertainty": result.uncertainty,
        "cutoff_uncertainty": result.cutoff_uncertainty,
    }


def score_candidates(state: State) -> tuple[dict, dict]:
    """Same shape the ledger schema documents: {action: {p, ev}} and
    {action: variance}, computed over exactly the actions permitted from
    this state (empty if the state is already terminal)."""
    candidates: dict = {}
    uncertainties: dict = {}
    for action in permitted_actions(state):
        mean_prob, variance = predict_with_uncertainty(state, action)
        candidates[action.value] = {"p": mean_prob, "ev": ev(state, action, mean_prob)}
        uncertainties[action.value] = variance
    return candidates, uncertainties


@dataclass(frozen=True)
class StepResult:
    executed: bool
    resolved: bool
    resolution: Optional[str]
    new_state: State
    chosen: Union[Action, Terminal]
    approval_id: Optional[int] = None


def _write(ledger_conn: sqlite3.Connection, **kwargs) -> str:
    return write(ledger_conn, DecisionEvent(**kwargs))


def run_step(
    ledger_conn: sqlite3.Connection,
    case_conn: sqlite3.Connection,
    approval_conn: sqlite3.Connection,
    case_id: str,
    state: State,
    adapter: ExecutionAdapter,
    *,
    approval_ttl_seconds: float = DEFAULT_APPROVAL_TTL_SECONDS,
    customer: Optional[dict] = None,
) -> StepResult:
    """Advance one case by exactly one decision. Assumes the caller already
    checked the case isn't resolved; a state with no permitted actions
    (e.g. a race against a concurrent webhook) is handled defensively by
    stopping rather than raising."""
    candidates, uncertainties = score_candidates(state)

    if not candidates:
        _write(
            ledger_conn,
            case_id=case_id,
            state_snapshot=state_snapshot(state),
            all_candidate_scores={},
            uncertainty_values={},
            autonomy_gate_result={"decision": "N/A"},
            policy_gate_result="N/A",
            policy_gate_reason=None,
            staleness_check_result="N/A",
            chosen_action=Terminal.STOP.value,
            execution_result={"executed": False, "reason": "NO_PERMITTED_ACTIONS"},
            resulting_state_version=state.version,
        )
        case_store.save_case(case_conn, case_id, state, resolved=True, resolution="EXHAUSTED")
        return StepResult(executed=False, resolved=True, resolution="EXHAUSTED", new_state=state, chosen=Terminal.STOP)

    chosen_action = max(permitted_actions(state), key=lambda a: candidates[a.value]["ev"])
    chosen_ev = candidates[chosen_action.value]["ev"]

    if chosen_ev <= 0:
        _write(
            ledger_conn,
            case_id=case_id,
            state_snapshot=state_snapshot(state),
            all_candidate_scores=candidates,
            uncertainty_values=uncertainties,
            autonomy_gate_result={"decision": "N/A"},
            policy_gate_result="N/A",
            policy_gate_reason=None,
            staleness_check_result="N/A",
            chosen_action=Terminal.STOP.value,
            execution_result={"executed": False, "reason": "AGENT_STOPPED_NEGATIVE_EV"},
            resulting_state_version=state.version,
        )
        case_store.save_case(case_conn, case_id, state, resolved=True, resolution="STOPPED")
        return StepResult(executed=False, resolved=True, resolution="STOPPED", new_state=state, chosen=Terminal.STOP)

    autonomy_result = autonomy_gate.check(uncertainties[chosen_action.value])

    # Policy gate FIRST, before anything is queued for a human: a hard-rule
    # violation (attempt cap, retry gap, discount limit, unapproved
    # high-risk action) is refused and logged with its reason code, and a
    # human is never asked to approve something the gate would then block.
    # It runs again at execution time after approval (resolve_approval_and_
    # execute), where the recorded approval can lift only HIGH_RISK.
    gate_result = policy_gate.check(state, chosen_action)
    if not gate_result.allowed:
        _write(
            ledger_conn,
            case_id=case_id,
            state_snapshot=state_snapshot(state),
            all_candidate_scores=candidates,
            uncertainty_values=uncertainties,
            autonomy_gate_result=_autonomy_json(autonomy_result),
            policy_gate_result="BLOCKED",
            policy_gate_reason=gate_result.reason_code.value,
            staleness_check_result="N/A",
            chosen_action=chosen_action.value,
            execution_result={"executed": False, "reason": "POLICY_GATE_BLOCKED"},
            resulting_state_version=state.version,
        )
        resolved = gate_result.reason_code == policy_gate.GateReasonCode.MAX_ATTEMPTS_REACHED
        if resolved:
            case_store.save_case(case_conn, case_id, state, resolved=True, resolution="EXHAUSTED")
        return StepResult(
            executed=False, resolved=resolved, resolution="EXHAUSTED" if resolved else None,
            new_state=state, chosen=chosen_action,
        )

    if autonomy_result.decision == autonomy_gate.AutonomyDecision.HOLD_FOR_APPROVAL:
        approval = approvals.queue_approval(
            approval_conn, case_id, chosen_action.value, state.version, approval_ttl_seconds
        )
        _write(
            ledger_conn,
            case_id=case_id,
            state_snapshot=state_snapshot(state),
            all_candidate_scores=candidates,
            uncertainty_values=uncertainties,
            autonomy_gate_result=_autonomy_json(autonomy_result),
            policy_gate_result="ALLOWED",
            policy_gate_reason=None,
            staleness_check_result="N/A",
            chosen_action=chosen_action.value,
            execution_result={"executed": False, "reason": "HELD_FOR_APPROVAL", "approval_id": approval.approval_id},
            resulting_state_version=state.version,
        )
        return StepResult(
            executed=False, resolved=False, resolution=None, new_state=state,
            chosen=chosen_action, approval_id=approval.approval_id,
        )

    stale_result = staleness_gate.check(state, scored_at_version=state.version)
    if not stale_result.allowed:
        _write(
            ledger_conn,
            case_id=case_id,
            state_snapshot=state_snapshot(state),
            all_candidate_scores=candidates,
            uncertainty_values=uncertainties,
            autonomy_gate_result=_autonomy_json(autonomy_result),
            policy_gate_result="ALLOWED",
            policy_gate_reason=None,
            staleness_check_result="BLOCKED",
            chosen_action=chosen_action.value,
            execution_result={"executed": False, "reason": "STALE_STATE"},
            resulting_state_version=state.version,
        )
        return StepResult(executed=False, resolved=False, resolution=None, new_state=state, chosen=chosen_action)

    outcome = adapter.execute(state, chosen_action, case_id=case_id, customer=customer)

    _write(
        ledger_conn,
        case_id=case_id,
        state_snapshot=state_snapshot(state),
        all_candidate_scores=candidates,
        uncertainty_values=uncertainties,
        autonomy_gate_result=_autonomy_json(autonomy_result),
        policy_gate_result="ALLOWED",
        policy_gate_reason=None,
        staleness_check_result="ALLOWED",
        chosen_action=chosen_action.value,
        execution_result=outcome.execution_result,
        resulting_state_version=outcome.new_state.version,
    )
    case_store.save_case(case_conn, case_id, outcome.new_state, resolved=outcome.resolved, resolution=outcome.resolution)

    return StepResult(
        executed=True, resolved=outcome.resolved, resolution=outcome.resolution,
        new_state=outcome.new_state, chosen=chosen_action,
    )


EXTERNAL_SUCCESS_CALLBACK = "EXTERNAL_SUCCESS_CALLBACK"


def resolve_external_success(ledger_conn: sqlite3.Connection, case_conn: sqlite3.Connection, case_id: str) -> None:
    """Track A only: a `payment_link.paid` webhook confirmed the customer
    paid. This is the ONLY place Track A ever resolves a case as SUCCEEDED
    - RazorpayExecutionAdapter.execute() cannot, since it never learns the
    outcome synchronously (see orchestrator/adapters.py)."""
    case = case_store.get_case(case_conn, case_id)
    if case is None or case.resolved:
        return

    _write(
        ledger_conn,
        case_id=case_id,
        state_snapshot=state_snapshot(case.state),
        all_candidate_scores={},
        uncertainty_values={},
        autonomy_gate_result={"decision": "N/A"},
        policy_gate_result="N/A",
        policy_gate_reason=None,
        staleness_check_result="N/A",
        chosen_action=EXTERNAL_SUCCESS_CALLBACK,
        execution_result={"executed": True, "success": True, "source": "payment_link.paid webhook"},
        resulting_state_version=case.state.version,
    )
    case_store.save_case(case_conn, case_id, case.state, resolved=True, resolution="SUCCEEDED")


def resolve_approval_and_execute(
    ledger_conn: sqlite3.Connection,
    case_conn: sqlite3.Connection,
    approval_conn: sqlite3.Connection,
    approval_id: int,
    approved: bool,
    adapter: ExecutionAdapter,
) -> StepResult:
    """A human resolves a HOLD_FOR_APPROVAL decision. Rejection resolves
    the case as STOPPED. Rejection or an expired TTL never executes - see decision/staleness_gate.py's stated
    design (a late approval resolves to stopped, not a late fire)."""
    record, freshness = approvals.resolve_approval(approval_conn, approval_id, approved)
    case = case_store.get_case(case_conn, record.case_id)

    if case is None or case.resolved:
        return StepResult(executed=False, resolved=True, resolution=None, new_state=case.state if case else None, chosen=Action(record.action))

    if not freshness.allowed:
        _write(
            ledger_conn,
            case_id=record.case_id,
            state_snapshot=state_snapshot(case.state),
            all_candidate_scores={},
            uncertainty_values={},
            autonomy_gate_result={"decision": "N/A"},
            policy_gate_result="N/A",
            policy_gate_reason=None,
            staleness_check_result="BLOCKED",
            chosen_action=record.action,
            execution_result={"executed": False, "reason": "APPROVAL_EXPIRED", "approval_id": approval_id},
            resulting_state_version=case.state.version,
        )
        return StepResult(executed=False, resolved=False, resolution=None, new_state=case.state, chosen=Action(record.action))

    if not approved:
        _write(
            ledger_conn,
            case_id=record.case_id,
            state_snapshot=state_snapshot(case.state),
            all_candidate_scores={},
            uncertainty_values={},
            autonomy_gate_result={"decision": "N/A"},
            policy_gate_result="N/A",
            policy_gate_reason=None,
            staleness_check_result="N/A",
            chosen_action=record.action,
            execution_result={
                "executed": False,
                "reason": "APPROVAL_REJECTED",
                "approval_id": approval_id,
                "case_resolution": "STOPPED",
            },
            resulting_state_version=case.state.version,
        )
        # A human said no: the case stops here rather than sitting open with
        # nothing left to drive it. Re-scoring for a next-best action was
        # deliberately not chosen - it would reopen attempt-cap and
        # retry-gap questions this flow doesn't need to answer.
        case_store.save_case(case_conn, record.case_id, case.state, resolved=True, resolution="STOPPED")
        return StepResult(
            executed=False, resolved=True, resolution="STOPPED", new_state=case.state, chosen=Action(record.action)
        )

    stale_result = staleness_gate.check(case.state, scored_at_version=record.scored_at_version)
    if not stale_result.allowed:
        _write(
            ledger_conn,
            case_id=record.case_id,
            state_snapshot=state_snapshot(case.state),
            all_candidate_scores={},
            uncertainty_values={},
            autonomy_gate_result={"decision": "N/A"},
            policy_gate_result="N/A",
            policy_gate_reason=None,
            staleness_check_result="BLOCKED",
            chosen_action=record.action,
            execution_result={"executed": False, "reason": "STALE_STATE", "approval_id": approval_id},
            resulting_state_version=case.state.version,
        )
        return StepResult(executed=False, resolved=False, resolution=None, new_state=case.state, chosen=Action(record.action))

    action = Action(record.action)
    gate_result = policy_gate.check(case.state, action, discount_fraction=record.discount_fraction, approved=True)
    if not gate_result.allowed:
        _write(
            ledger_conn,
            case_id=record.case_id,
            state_snapshot=state_snapshot(case.state),
            all_candidate_scores={},
            uncertainty_values={},
            autonomy_gate_result={"decision": "N/A"},
            policy_gate_result="BLOCKED",
            policy_gate_reason=gate_result.reason_code.value,
            staleness_check_result="N/A",
            chosen_action=record.action,
            execution_result={"executed": False, "reason": "POLICY_GATE_BLOCKED", "approval_id": approval_id},
            resulting_state_version=case.state.version,
        )
        return StepResult(executed=False, resolved=False, resolution=None, new_state=case.state, chosen=action)

    try:
        outcome = adapter.execute(case.state, action, case_id=record.case_id, customer=case.customer)
    except Exception:
        approvals.reopen_approval(approval_conn, approval_id)
        raise
    _write(
        ledger_conn,
        case_id=record.case_id,
        state_snapshot=state_snapshot(case.state),
        all_candidate_scores={},
        uncertainty_values={},
        autonomy_gate_result={"decision": "AUTO_EXECUTE (post-approval)"},
        policy_gate_result="ALLOWED",
        policy_gate_reason=None,
        staleness_check_result="ALLOWED",
        chosen_action=record.action,
        execution_result=outcome.execution_result,
        resulting_state_version=outcome.new_state.version,
    )
    case_store.save_case(case_conn, record.case_id, outcome.new_state, resolved=outcome.resolved, resolution=outcome.resolution)
    return StepResult(
        executed=True, resolved=outcome.resolved, resolution=outcome.resolution,
        new_state=outcome.new_state, chosen=action,
    )
