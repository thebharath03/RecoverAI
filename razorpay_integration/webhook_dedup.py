"""Webhook redelivery dedup (Phase 11 - see api/routes/webhooks.py's
original Phase 0 docstring, which deferred this here).

Webhook delivery is at-least-once, not exactly-once: Razorpay redelivers
an event if our endpoint is slow, times out, or returns a non-2xx. A
redelivered `payment.failed` hitting orchestrator/loop.run_step() a
second time for the SAME decision would fire it twice - e.g. a second
real Payment Link, or a second queued approval for a decision already
queued. `payment_link.paid` doesn't need this (resolve_external_success()
is already a no-op once the case is resolved), but payment.failed does,
since run_step() advances state and executes on every call, not just the
first.

Dedup key = SHA256 of the raw, signature-verified request body. A genuine
redelivery of the same event has byte-identical raw_body (Razorpay signs
those exact bytes), so this needs no event-id field in the payload -
useful since this project's replay fixtures (scripts/replay_webhook.py)
don't include one, and not every real Razorpay webhook payload shape is
guaranteed to either.
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS processed_webhooks (
    dedup_key     TEXT PRIMARY KEY,
    event_type    TEXT NOT NULL,
    processed_at  TEXT NOT NULL
);
"""


def connect(db_path: str) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def dedup_key(raw_body: bytes) -> str:
    return hashlib.sha256(raw_body).hexdigest()


def claim(conn: sqlite3.Connection, key: str, event_type: str) -> bool:
    """Atomically claims `key` as newly-seen. Returns True the first time
    (caller should process the event) and False on every subsequent call
    with the same key (caller should skip - this is a redelivery). The
    PRIMARY KEY constraint, not an application-level check-then-insert,
    is what makes this race-safe.

    Claim BEFORE processing, but see unclaim() below - a claim that never
    reaches successful processing must be reversed, or a genuine Razorpay
    retry after a real failure (5xx - Razorpay's own retry trigger) would
    be silently swallowed as a "duplicate" forever instead of getting a
    second chance."""
    try:
        conn.execute(
            "INSERT INTO processed_webhooks (dedup_key, event_type, processed_at) VALUES (?, ?, ?)",
            (key, event_type, datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False


def unclaim(conn: sqlite3.Connection, key: str) -> None:
    """Reverses a claim() whose processing failed, so a subsequent retry
    of the same event is treated as new rather than a duplicate."""
    conn.execute("DELETE FROM processed_webhooks WHERE dedup_key = ?", (key,))
    conn.commit()
