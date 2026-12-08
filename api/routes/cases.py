"""GET /cases, /cases/{case_id}, /cases/{case_id}/ledger - Phase 10.

Read-only. The dashboard's case list and case detail/ledger-trajectory
views. No decision-making lives here - that's orchestrator/loop.py,
driven by api/routes/webhooks.py and api/routes/approvals.py.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException

from api.db import get_approval_conn, get_case_conn, get_ledger_conn
from ledger.audit_log import fetch_case_trajectory
from orchestrator.approvals import list_pending
from orchestrator.case_store import CaseRecord, get_case, list_cases

router = APIRouter(prefix="/cases", tags=["cases"])


def _case_to_dict(case: CaseRecord) -> dict:
    state = case.state
    return {
        "case_id": case.case_id,
        "track": case.track,
        "resolved": case.resolved,
        "resolution": case.resolution,
        "customer": case.customer,
        "amount_paise": state.static_context.amount_paise,
        "decline_code": state.static_context.decline_code.value,
        "tenure_days": state.static_context.tenure_days,
        "elapsed_hours": state.elapsed_hours,
        "attempt_count": len(state.history),
        "version": state.version,
        "history": [
            {
                "action": rec.action.value,
                "success": rec.success,
                "elapsed_hours_at_attempt": rec.elapsed_hours_at_attempt,
            }
            for rec in state.history
        ],
    }


def _ledger_row_to_dict(row) -> dict:
    return {
        "event_id": row["event_id"],
        "timestamp": row["timestamp"],
        "case_id": row["case_id"],
        "state_snapshot": json.loads(row["state_snapshot"]),
        "all_candidate_scores": json.loads(row["all_candidate_scores"]),
        "uncertainty_values": json.loads(row["uncertainty_values"]),
        "autonomy_gate_result": json.loads(row["autonomy_gate_result"]),
        "policy_gate_result": row["policy_gate_result"],
        "policy_gate_reason": row["policy_gate_reason"],
        "staleness_check_result": row["staleness_check_result"],
        "chosen_action": row["chosen_action"],
        "execution_result": json.loads(row["execution_result"]),
        "resulting_state_version": row["resulting_state_version"],
        "entry_hash": row["entry_hash"],
    }


def _latest_action_by_case(ledger_conn) -> dict[str, str]:
    """case_id -> chosen_action of that case's most recent ledger event,
    skipping the EXTERNAL_SUCCESS_CALLBACK marker (the payment webhook is
    not an action the agent chose). Straight from the ledger - nothing
    derived or defaulted."""
    rows = ledger_conn.execute(
        """
        SELECT case_id, chosen_action FROM ledger_events
        WHERE event_id IN (
            SELECT MAX(event_id) FROM ledger_events
            WHERE chosen_action != 'EXTERNAL_SUCCESS_CALLBACK' GROUP BY case_id
        )
        """
    ).fetchall()
    return {r["case_id"]: r["chosen_action"] for r in rows}


@router.get("")
def list_all_cases(
    case_conn=Depends(get_case_conn),
    ledger_conn=Depends(get_ledger_conn),
    approval_conn=Depends(get_approval_conn),
) -> list[dict]:
    latest = _latest_action_by_case(ledger_conn)
    pending = {}
    for a in list_pending(approval_conn):
        pending.setdefault(a.case_id, a.approval_id)  # oldest pending approval per case
    out = []
    for c in list_cases(case_conn):
        d = _case_to_dict(c)
        d["latest_action"] = latest.get(c.case_id)
        d["pending_approval_id"] = pending.get(c.case_id)
        d["held"] = c.case_id in pending
        out.append(d)
    return out


@router.get("/{case_id}")
def get_one_case(case_id: str, case_conn=Depends(get_case_conn)) -> dict:
    case = get_case(case_conn, case_id)
    if case is None:
        raise HTTPException(status_code=404, detail=f"no case with case_id={case_id!r}")
    return _case_to_dict(case)


@router.get("/{case_id}/ledger")
def get_case_ledger(case_id: str, ledger_conn=Depends(get_ledger_conn)) -> list[dict]:
    rows = fetch_case_trajectory(ledger_conn, case_id)
    return [_ledger_row_to_dict(r) for r in rows]
