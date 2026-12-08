"""Shared sqlite connection helpers for API routes.

One place for the default db paths so webhooks.py, cases.py,
approvals.py, scorecard.py, and scripts/resolve_approval.py never drift
into different defaults for the same two files.
"""

import os
from pathlib import Path

from ledger import audit_log
from orchestrator import approvals as approvals_store
from orchestrator import case_store

# Defaults are anchored to the repo root, not the current working directory -
# a bare "data/ledger.db" made uvicorn/scripts launched from any other
# directory silently create (or fail to open) a different, empty database.
_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
LEDGER_DB_PATH = os.environ.get("LEDGER_DB_PATH", str(_DATA_DIR / "ledger.db"))
ORCHESTRATOR_DB_PATH = os.environ.get("ORCHESTRATOR_DB_PATH", str(_DATA_DIR / "orchestrator.db"))


def get_ledger_conn():
    return audit_log.connect(LEDGER_DB_PATH)


def get_case_conn():
    return case_store.connect(ORCHESTRATOR_DB_PATH)


def get_approval_conn():
    return approvals_store.connect(ORCHESTRATOR_DB_PATH)
