"""Hash-chained, tamper-evident audit ledger.

Claim boundary (state this exact wording everywhere the ledger is
described - README, UI labels, code comments): TAMPER-EVIDENT, not
tamper-proof. A hash chain makes silent tampering detectable
(verify_chain() below); it does not prevent someone with direct DB access
from rewriting the whole chain including the hashes.

HASH CHAIN: entry_hash = SHA256(canonical_json(row_without_hashes) +
prev_hash). Canonical JSON = sorted keys, fixed (',', ':') separators, so
two calls given equal dicts always serialize identically.

SCOPE NOTE (Phase 8): case_id groups rows into per-case trajectories now
that orchestrator/loop.py can interleave multiple cases through one ledger
file. It is part of the hashed row like every other field, so interleaving
does not weaken tamper-evidence - verify_chain() still walks the ENTIRE
file as one chain; fetch_case_trajectory() below filters by case_id for
display only.

INTEGRATION: every gate decision and execution should call write() at
decision time, not be reconstructed afterward from other logs - see
tests/test_audit_ledger.py for one full trajectory (score -> gate check
-> execute -> outcome) wired through Phases 4-6 into this ledger.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"
GENESIS_PREV_HASH = "0" * 64


def connect(db_path: str) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    # check_same_thread=False: FastAPI opens a request's connection in one
    # worker thread (sync dependency) and uses it in another (endpoint body).
    # Connections are per-request and used one step at a time, never shared.
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    with open(SCHEMA_PATH) as f:
        conn.executescript(f.read())
    return conn


def _canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def _last_hash(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT entry_hash FROM ledger_events ORDER BY event_id DESC LIMIT 1").fetchone()
    return row["entry_hash"] if row else GENESIS_PREV_HASH


@dataclass(frozen=True)
class DecisionEvent:
    """One row's worth of fields - matches the SCHEMA in the phase plan
    exactly, minus event_id/timestamp/prev_hash/entry_hash, which write()
    fills in."""

    case_id: str
    state_snapshot: dict
    all_candidate_scores: dict
    uncertainty_values: dict
    autonomy_gate_result: dict
    policy_gate_result: str  # "ALLOWED" | "BLOCKED" | "N/A"
    policy_gate_reason: Optional[str]
    staleness_check_result: str  # "ALLOWED" | "BLOCKED" | "N/A"
    chosen_action: str
    execution_result: dict
    resulting_state_version: Optional[int]


def write(conn: sqlite3.Connection, event: DecisionEvent) -> str:
    """Writes one decision event, chaining it to the previous entry_hash.
    Returns the new entry_hash."""
    # Read-prev-hash + insert must be one atomic unit ACROSS connections:
    # the approvals route runs in FastAPI's threadpool while webhooks run
    # on the event loop, each with its own sqlite connection. Without a
    # write lock, two concurrent writers can read the same prev_hash, both
    # insert, and fork the chain - verify_chain() would then flag honest
    # rows as tampering. BEGIN IMMEDIATE takes sqlite's write lock up front
    # (other writers wait up to the connection timeout).
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        entry_hash = _write_locked(conn, event)
    except BaseException:
        conn.rollback()
        raise
    conn.commit()
    return entry_hash


def _write_locked(conn: sqlite3.Connection, event: DecisionEvent) -> str:
    prev_hash = _last_hash(conn)
    timestamp = datetime.now(timezone.utc).isoformat()

    row = {
        "timestamp": timestamp,
        "case_id": event.case_id,
        "state_snapshot": event.state_snapshot,
        "all_candidate_scores": event.all_candidate_scores,
        "uncertainty_values": event.uncertainty_values,
        "autonomy_gate_result": event.autonomy_gate_result,
        "policy_gate_result": event.policy_gate_result,
        "policy_gate_reason": event.policy_gate_reason,
        "staleness_check_result": event.staleness_check_result,
        "chosen_action": event.chosen_action,
        "execution_result": event.execution_result,
        "resulting_state_version": event.resulting_state_version,
        "prev_hash": prev_hash,
    }
    entry_hash = hashlib.sha256((_canonical_json(row) + prev_hash).encode("utf-8")).hexdigest()

    conn.execute(
        """
        INSERT INTO ledger_events (
            timestamp, case_id, state_snapshot, all_candidate_scores, uncertainty_values,
            autonomy_gate_result, policy_gate_result, policy_gate_reason,
            staleness_check_result, chosen_action, execution_result,
            resulting_state_version, prev_hash, entry_hash
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            timestamp,
            event.case_id,
            _canonical_json(event.state_snapshot),
            _canonical_json(event.all_candidate_scores),
            _canonical_json(event.uncertainty_values),
            _canonical_json(event.autonomy_gate_result),
            event.policy_gate_result,
            event.policy_gate_reason,
            event.staleness_check_result,
            event.chosen_action,
            _canonical_json(event.execution_result),
            event.resulting_state_version,
            prev_hash,
            entry_hash,
        ),
    )
    return entry_hash


def _recompute_hash(row: sqlite3.Row) -> str:
    """Recomputes what entry_hash *should* be for a stored row, using
    exactly the same canonicalization write() used - so tampering with
    any field (not just the hashes) is detectable, not only a broken
    prev_hash link."""
    row_dict = {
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
        "prev_hash": row["prev_hash"],
    }
    return hashlib.sha256((_canonical_json(row_dict) + row["prev_hash"]).encode("utf-8")).hexdigest()


def verify_chain(conn: sqlite3.Connection) -> Optional[int]:
    """Walks the whole ledger in event_id order. Returns the event_id of
    the first row that fails either check - its prev_hash doesn't match
    the row before it, or its stored entry_hash doesn't match what
    recomputing it from the row's own fields produces - or None if the
    whole chain verifies clean."""
    rows = conn.execute("SELECT * FROM ledger_events ORDER BY event_id ASC").fetchall()

    expected_prev = GENESIS_PREV_HASH
    for row in rows:
        if row["prev_hash"] != expected_prev:
            return row["event_id"]
        if row["entry_hash"] != _recompute_hash(row):
            return row["event_id"]
        expected_prev = row["entry_hash"]
    return None


def fetch_case_trajectory(conn: sqlite3.Connection, case_id: str) -> list[sqlite3.Row]:
    """Rows for one case_id, in event order. Display-only filter - it does
    not re-verify the chain scoped to just this case, since the chain's
    tamper-evidence is only meaningful over the whole file (see module
    docstring)."""
    return conn.execute(
        "SELECT * FROM ledger_events WHERE case_id = ? ORDER BY event_id ASC", (case_id,)
    ).fetchall()


def pretty_print_trajectory(conn: sqlite3.Connection, case_id: Optional[str] = None) -> None:
    """Prints the ledger's chain end to end, human-readable, then reports
    whether verify_chain() finds it clean. case_id, if given, only narrows
    which rows are PRINTED - verify_chain() below always runs over the
    whole file, since a per-case slice can't attest to tamper-evidence on
    its own."""
    if case_id is not None:
        rows = fetch_case_trajectory(conn, case_id)
    else:
        rows = conn.execute("SELECT * FROM ledger_events ORDER BY event_id ASC").fetchall()
    if not rows:
        print("(empty ledger)")
        return

    for row in rows:
        reason_suffix = f" ({row['policy_gate_reason']})" if row["policy_gate_reason"] else ""
        print(f"--- event {row['event_id']} @ {row['timestamp']} (case_id={row['case_id']}) ---")
        print(f"  chosen_action:           {row['chosen_action']}")
        print(f"  policy_gate_result:      {row['policy_gate_result']}{reason_suffix}")
        print(f"  staleness_check_result:  {row['staleness_check_result']}")
        print(f"  autonomy_gate_result:    {row['autonomy_gate_result']}")
        print(f"  execution_result:        {row['execution_result']}")
        print(f"  resulting_state_version: {row['resulting_state_version']}")
        print(f"  prev_hash:   {row['prev_hash'][:16]}...")
        print(f"  entry_hash:  {row['entry_hash'][:16]}...")
    print()

    total_events = conn.execute("SELECT COUNT(*) FROM ledger_events").fetchone()[0]
    broken = verify_chain(conn)
    if broken is None:
        print(f"Chain verified clean across {total_events} events in the file"
              + (f" ({len(rows)} shown for case_id={case_id})." if case_id is not None else "."))
    else:
        print(f"CHAIN BROKEN at event_id={broken}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Pretty-print an audit ledger's hash chain")
    parser.add_argument("db_path", help="path to the ledger sqlite file")
    parser.add_argument("--case-id", default=None, help="only print rows for this case_id (chain is still verified over the whole file)")
    args = parser.parse_args()

    conn = connect(args.db_path)
    pretty_print_trajectory(conn, case_id=args.case_id)


if __name__ == "__main__":
    main()
