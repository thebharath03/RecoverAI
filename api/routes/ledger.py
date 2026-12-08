"""GET /ledger/verify - Phase 10 polish.

Read-only. Runs ledger.audit_log.verify_chain() over the WHOLE ledger file
(a per-case slice can't attest to tamper-evidence on its own - see
ledger/audit_log.py). Tamper-EVIDENT, not tamper-proof: a clean result
means no row was altered after being written, not that someone with direct
database access couldn't rewrite the entire chain.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from api.db import get_ledger_conn
from ledger.audit_log import verify_chain

router = APIRouter(prefix="/ledger", tags=["ledger"])


@router.get("/verify")
def verify_ledger(ledger_conn=Depends(get_ledger_conn)) -> dict:
    first_broken = verify_chain(ledger_conn)
    event_count = ledger_conn.execute("SELECT COUNT(*) FROM ledger_events").fetchone()[0]
    return {
        "verified": first_broken is None,
        "event_count": event_count,
        "first_broken_event_id": first_broken,
    }
