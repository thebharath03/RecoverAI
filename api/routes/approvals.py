"""GET /approvals/pending, POST /approvals/{approval_id}/resolve - Phase 10.

The dashboard's approval queue. Resolution goes through the exact same
orchestrator/loop.resolve_approval_and_execute() path
scripts/resolve_approval.py already exercises - this route is a second
caller of that function, not a second implementation of it.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from api.db import get_approval_conn, get_case_conn, get_ledger_conn
from api.routes.webhooks import get_execution_adapter
from orchestrator import loop
from orchestrator.adapters import ExecutionAdapter
from orchestrator.approvals import ApprovalAlreadyResolvedError, ApprovalRecord, get_approval, list_pending
from razorpay_integration.payment_links import RazorpayAPIError, RazorpayConfigError

router = APIRouter(prefix="/approvals", tags=["approvals"])


def _approval_to_dict(a: ApprovalRecord) -> dict:
    return {
        "approval_id": a.approval_id,
        "case_id": a.case_id,
        "action": a.action,
        "discount_fraction": a.discount_fraction,
        "scored_at_version": a.scored_at_version,
        "queued_at": a.queued_at,
        "ttl_seconds": a.ttl_seconds,
        "status": a.status,
    }


class ResolveRequest(BaseModel):
    approved: bool


@router.get("/pending")
def get_pending_approvals(approval_conn=Depends(get_approval_conn)) -> list[dict]:
    return [_approval_to_dict(a) for a in list_pending(approval_conn)]


@router.post("/{approval_id}/resolve")
def resolve_approval(
    approval_id: int,
    body: ResolveRequest,
    ledger_conn=Depends(get_ledger_conn),
    case_conn=Depends(get_case_conn),
    approval_conn=Depends(get_approval_conn),
    adapter: ExecutionAdapter = Depends(get_execution_adapter),
) -> dict:
    # Existence is checked up front rather than via `except KeyError` around
    # the whole call - that used to turn ANY KeyError raised during
    # execution (e.g. a missing RAZORPAY_KEY_ID) into a misleading 404.
    if get_approval(approval_conn, approval_id) is None:
        raise HTTPException(status_code=404, detail=f"no approval with id {approval_id}")
    try:
        result = loop.resolve_approval_and_execute(
            ledger_conn, case_conn, approval_conn, approval_id, approved=body.approved, adapter=adapter
        )
    except ApprovalAlreadyResolvedError as error:
        raise HTTPException(status_code=409, detail=str(error))
    except RazorpayConfigError as error:
        raise HTTPException(status_code=503, detail=str(error))
    except RazorpayAPIError as error:
        # Upstream failure, not ours: 502. loop.resolve_approval_and_execute
        # has already put the approval back to PENDING, so it is retryable.
        raise HTTPException(status_code=502, detail=str(error))

    return {
        "approval_id": approval_id,
        "approved": body.approved,
        "chosen_action": result.chosen.value,
        "executed": result.executed,
        "resolved": result.resolved,
        "resolution": result.resolution,
    }
