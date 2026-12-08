"""Per-case State persistence across webhook calls.

env.simulator.State is an immutable dataclass with no serialization of its
own (by design - it's the shared type every policy, the oracle, and the
gates reason about, and none of them need to persist it). A webhook
handler, unlike a rollout() loop, gets one HTTP request per event with no
memory of the previous one, so something has to round-trip State to disk
between requests. That's this module's only job - it does not decide
anything, gate anything, or call any adapter.

One sqlite file, a `cases` table keyed by case_id (the Razorpay
payment/order id for Track A, or a caller-chosen id for Track B/tests).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from env.simulator import Action, AttemptRecord, DeclineCode, State, StaticContext

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    case_id         TEXT PRIMARY KEY,
    track           TEXT NOT NULL,   -- 'A' | 'B'
    static_context  TEXT NOT NULL,   -- JSON
    history         TEXT NOT NULL,   -- JSON list
    elapsed_hours   REAL NOT NULL,
    version         INTEGER NOT NULL,
    resolved        INTEGER NOT NULL DEFAULT 0,
    resolution      TEXT,            -- 'SUCCEEDED' | 'EXHAUSTED' | 'STOPPED' | 'ESCALATED' | NULL
    customer        TEXT,            -- JSON {name?, email?, contact?} or NULL - Track A only, set once at creation
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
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


def _state_to_json(state: State) -> tuple[str, str]:
    static_context = {
        "amount_paise": state.static_context.amount_paise,
        "decline_code": state.static_context.decline_code.value,
        "tenure_days": state.static_context.tenure_days,
    }
    history = [
        {
            "action": rec.action.value,
            "success": rec.success,
            "elapsed_hours_at_attempt": rec.elapsed_hours_at_attempt,
        }
        for rec in state.history
    ]
    return json.dumps(static_context), json.dumps(history)


def _state_from_json(static_context_json: str, history_json: str, elapsed_hours: float, version: int) -> State:
    sc = json.loads(static_context_json)
    static_context = StaticContext(
        amount_paise=sc["amount_paise"],
        decline_code=DeclineCode(sc["decline_code"]),
        tenure_days=sc["tenure_days"],
    )
    history = tuple(
        AttemptRecord(
            action=Action(rec["action"]),
            success=rec["success"],
            elapsed_hours_at_attempt=rec["elapsed_hours_at_attempt"],
        )
        for rec in json.loads(history_json)
    )
    return State(static_context=static_context, history=history, elapsed_hours=elapsed_hours, version=version)


@dataclass(frozen=True)
class CaseRecord:
    case_id: str
    track: str
    state: State
    resolved: bool
    resolution: Optional[str]
    customer: Optional[dict] = None


def get_case(conn: sqlite3.Connection, case_id: str) -> Optional[CaseRecord]:
    row = conn.execute("SELECT * FROM cases WHERE case_id = ?", (case_id,)).fetchone()
    if row is None:
        return None
    state = _state_from_json(row["static_context"], row["history"], row["elapsed_hours"], row["version"])
    return CaseRecord(
        case_id=row["case_id"],
        track=row["track"],
        state=state,
        resolved=bool(row["resolved"]),
        resolution=row["resolution"],
        customer=json.loads(row["customer"]) if row["customer"] else None,
    )


def create_case(
    conn: sqlite3.Connection, case_id: str, track: str, state: State, customer: Optional[dict] = None
) -> CaseRecord:
    static_context_json, history_json = _state_to_json(state)
    customer_json = json.dumps(customer) if customer else None
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """
        INSERT INTO cases (case_id, track, static_context, history, elapsed_hours, version,
                            resolved, resolution, customer, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, 0, NULL, ?, ?, ?)
        """,
        (case_id, track, static_context_json, history_json, state.elapsed_hours, state.version, customer_json, now, now),
    )
    conn.commit()
    return CaseRecord(case_id=case_id, track=track, state=state, resolved=False, resolution=None, customer=customer)


def save_case(
    conn: sqlite3.Connection,
    case_id: str,
    state: State,
    *,
    resolved: bool = False,
    resolution: Optional[str] = None,
) -> None:
    static_context_json, history_json = _state_to_json(state)
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """
        UPDATE cases
        SET static_context = ?, history = ?, elapsed_hours = ?, version = ?,
            resolved = ?, resolution = ?, updated_at = ?
        WHERE case_id = ?
        """,
        (static_context_json, history_json, state.elapsed_hours, state.version, int(resolved), resolution, now, case_id),
    )
    conn.commit()


def get_or_create_case(
    conn: sqlite3.Connection, case_id: str, track: str, new_state_factory, customer: Optional[dict] = None
) -> CaseRecord:
    """new_state_factory: zero-arg callable producing the initial State for
    a never-seen-before case_id. Only invoked, along with `customer`, on a
    cache miss - an existing case's customer info is never overwritten."""
    existing = get_case(conn, case_id)
    if existing is not None:
        return existing
    return create_case(conn, case_id, track, new_state_factory(), customer=customer)


def list_cases(conn: sqlite3.Connection) -> list[CaseRecord]:
    """All cases, most recently updated first - the dashboard's case list
    (Phase 10). Not paginated; fine at hackathon-demo scale."""
    rows = conn.execute("SELECT case_id FROM cases ORDER BY updated_at DESC").fetchall()
    return [get_case(conn, row["case_id"]) for row in rows]
