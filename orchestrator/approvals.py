"""Queue for actions the autonomy gate holds for human approval
(decision/autonomy_gate.py's HOLD_FOR_APPROVAL) - and, if a future feature
lets an operator propose a bigger-than-standard discount, for
policy_gate.py's HIGH_RISK_ACTION_UNAPPROVED too (that path is unreachable
today: every current policy only ever requests the standard DISCOUNT_FRACTION
- see decision/ev.py - so no candidate is ever "high-risk" yet. The queue
is written generically so that feature can reuse it without a second queue
existing side by side).

Wall-clock (time.time()), not time.monotonic(), because an approval must
survive a process restart while a human is still deciding - a monotonic
clock resets to 0 on restart and can't be compared to a value recorded
before it. decision/staleness_gate.check_approval_freshness() just needs
two comparable floats a fixed distance apart; wall-clock time satisfies
that as long as both timestamps come from the same clock, which they do
here.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from decision.staleness_gate import QueuedApproval, StalenessResult, check_approval_freshness

SCHEMA = """
CREATE TABLE IF NOT EXISTS approvals (
    approval_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id            TEXT NOT NULL,
    action             TEXT NOT NULL,
    discount_fraction  REAL,
    scored_at_version  INTEGER NOT NULL,
    queued_at          REAL NOT NULL,   -- time.time() at queue time
    ttl_seconds        REAL NOT NULL,
    status             TEXT NOT NULL DEFAULT 'PENDING',  -- PENDING|APPROVED|REJECTED|EXPIRED
    created_at         TEXT NOT NULL
);
"""


def connect(db_path: str) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    # check_same_thread=False: FastAPI opens a request's connection in one
    # worker thread (sync dependency) and uses it in another (endpoint body).
    # Connections are per-request and used one step at a time, never shared.
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


@dataclass(frozen=True)
class ApprovalRecord:
    approval_id: int
    case_id: str
    action: str
    discount_fraction: Optional[float]
    scored_at_version: int
    queued_at: float
    ttl_seconds: float
    status: str

    def as_queued_approval(self) -> QueuedApproval:
        return QueuedApproval(
            scored_at_version=self.scored_at_version,
            queued_at_monotonic=self.queued_at,
            ttl_seconds=self.ttl_seconds,
        )


def _row_to_record(row: sqlite3.Row) -> ApprovalRecord:
    return ApprovalRecord(
        approval_id=row["approval_id"],
        case_id=row["case_id"],
        action=row["action"],
        discount_fraction=row["discount_fraction"],
        scored_at_version=row["scored_at_version"],
        queued_at=row["queued_at"],
        ttl_seconds=row["ttl_seconds"],
        status=row["status"],
    )


def queue_approval(
    conn: sqlite3.Connection,
    case_id: str,
    action: str,
    scored_at_version: int,
    ttl_seconds: float,
    discount_fraction: Optional[float] = None,
) -> ApprovalRecord:
    now = time.time()
    created_at = datetime.now(timezone.utc).isoformat()
    cur = conn.execute(
        """
        INSERT INTO approvals (case_id, action, discount_fraction, scored_at_version,
                                queued_at, ttl_seconds, status, created_at)
        VALUES (?, ?, ?, ?, ?, ?, 'PENDING', ?)
        """,
        (case_id, action, discount_fraction, scored_at_version, now, ttl_seconds, created_at),
    )
    conn.commit()
    return get_approval(conn, cur.lastrowid)


def get_approval(conn: sqlite3.Connection, approval_id: int) -> Optional[ApprovalRecord]:
    row = conn.execute("SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)).fetchone()
    return _row_to_record(row) if row is not None else None


def get_pending_for_case(conn: sqlite3.Connection, case_id: str) -> list[ApprovalRecord]:
    rows = conn.execute(
        "SELECT * FROM approvals WHERE case_id = ? AND status = 'PENDING' ORDER BY approval_id ASC",
        (case_id,),
    ).fetchall()
    return [_row_to_record(r) for r in rows]


def list_pending(conn: sqlite3.Connection) -> list[ApprovalRecord]:
    """All PENDING approvals across every case, oldest first - the
    dashboard's approval queue (Phase 10)."""
    rows = conn.execute("SELECT * FROM approvals WHERE status = 'PENDING' ORDER BY approval_id ASC").fetchall()
    return [_row_to_record(r) for r in rows]


class ApprovalAlreadyResolvedError(RuntimeError):
    """The approval is no longer PENDING - it was already approved,
    rejected or expired. Re-resolving it must not be allowed: otherwise a
    REJECTED decision could later be flipped to APPROVED and fire, or a
    double-click/re-run could overwrite the recorded outcome."""


def resolve_approval(conn: sqlite3.Connection, approval_id: int, approved: bool) -> tuple[ApprovalRecord, StalenessResult]:
    """Marks a pending approval APPROVED/REJECTED - unless its TTL already
    elapsed, in which case it's forced to EXPIRED regardless of what the
    caller asked for (a queued approval that sat too long resolves to
    stopped, never to a late execute - see decision/staleness_gate.py).

    Returns the updated record and the freshness check result so the
    caller (orchestrator/loop.py) knows whether to actually execute.
    """
    record = get_approval(conn, approval_id)
    if record is None:
        raise KeyError(f"no approval with id {approval_id}")
    if record.status != "PENDING":
        raise ApprovalAlreadyResolvedError(f"approval {approval_id} is already {record.status}")

    freshness = check_approval_freshness(record.as_queued_approval(), now_monotonic=time.time())
    status = "EXPIRED" if not freshness.allowed else ("APPROVED" if approved else "REJECTED")

    # "AND status = 'PENDING'" makes the transition atomic: two concurrent
    # resolves can't both pass the check above and both execute.
    cur = conn.execute(
        "UPDATE approvals SET status = ? WHERE approval_id = ? AND status = 'PENDING'", (status, approval_id)
    )
    conn.commit()
    if cur.rowcount == 0:
        raise ApprovalAlreadyResolvedError(f"approval {approval_id} was resolved concurrently")
    return get_approval(conn, approval_id), freshness


def reopen_approval(conn: sqlite3.Connection, approval_id: int) -> None:
    """Puts an APPROVED approval back to PENDING. Used when executing the
    approved action raised (e.g. Razorpay keys not configured), so the
    decision can be retried instead of being stranded as APPROVED-but-
    never-fired."""
    conn.execute("UPDATE approvals SET status = 'PENDING' WHERE approval_id = ? AND status = 'APPROVED'", (approval_id,))
    conn.commit()
