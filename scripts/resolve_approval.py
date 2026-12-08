"""Resolve a HOLD_FOR_APPROVAL decision queued by orchestrator/loop.py.

Predates the Phase 10 dashboard's approve/reject button
(api/routes/approvals.py) - kept as the scriptable/CI-friendly way to
drive the same orchestrator/loop.resolve_approval_and_execute() path
without a browser.

Usage:
    python scripts/resolve_approval.py --approval-id 1 --approve
    python scripts/resolve_approval.py --approval-id 1 --reject
"""

import argparse
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

# Run as a plain script (`python scripts/resolve_approval.py`), so the repo
# root - not scripts/ - needs to be on sys.path for the `api`/`orchestrator`/
# `ledger` package imports below to resolve.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Must run BEFORE importing api.db: it reads LEDGER_DB_PATH /
# ORCHESTRATOR_DB_PATH at import time, so loading .env inside main() (as
# this script used to) silently ignored any db-path overrides in .env.
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from api.db import LEDGER_DB_PATH, ORCHESTRATOR_DB_PATH
from api.routes.webhooks import get_execution_adapter
from ledger.audit_log import connect as ledger_connect
from orchestrator import approvals, case_store, loop


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approval-id", type=int, required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--approve", action="store_true")
    group.add_argument("--reject", action="store_true")
    args = parser.parse_args()

    ledger_conn = ledger_connect(LEDGER_DB_PATH)
    case_conn = case_store.connect(ORCHESTRATOR_DB_PATH)
    approval_conn = approvals.connect(ORCHESTRATOR_DB_PATH)
    adapter = get_execution_adapter()

    result = loop.resolve_approval_and_execute(
        ledger_conn, case_conn, approval_conn, args.approval_id, approved=args.approve, adapter=adapter
    )

    print(
        json.dumps(
            {
                "approval_id": args.approval_id,
                "approved": args.approve,
                "chosen_action": result.chosen.value,
                "executed": result.executed,
                "resolved": result.resolved,
                "resolution": result.resolution,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
