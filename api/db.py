"""Shared sqlite connection helpers for API routes.

One place for the default db paths so webhooks.py, cases.py,
approvals.py, scorecard.py, and scripts/resolve_approval.py never drift
into different defaults for the same two files.
"""

import os

from ledger import audit_log
from orchestrator import approvals as approvals_store
from orchestrator import case_store

LEDGER_DB_PATH = os.environ.get("LEDGER_DB_PATH", "data/ledger.db")
ORCHESTRATOR_DB_PATH = os.environ.get("ORCHESTRATOR_DB_PATH", "data/orchestrator.db")


def get_ledger_conn():
    return audit_log.connect(LEDGER_DB_PATH)


def get_case_conn():
    return case_store.connect(ORCHESTRATOR_DB_PATH)


def get_approval_conn():
    return approvals_store.connect(ORCHESTRATOR_DB_PATH)
