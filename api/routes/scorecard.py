"""GET /scorecard - Phase 10. Serves the last eval/run_evaluation.py output.

Read-only, static file read - this route does not run an evaluation
itself (that takes minutes; see eval/run_evaluation.py's CLI). It just
exposes whatever data/scorecard.json currently holds for the dashboard.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from fastapi import APIRouter, HTTPException

router = APIRouter(tags=["scorecard"])

SCORECARD_PATH = os.environ.get("SCORECARD_PATH", str(Path(__file__).resolve().parent.parent.parent / "data" / "scorecard.json"))


@router.get("/scorecard")
def get_scorecard() -> dict:
    path = Path(SCORECARD_PATH)
    if not path.exists():
        raise HTTPException(
            status_code=404,
            detail="no scorecard generated yet - run `python -m eval.run_evaluation`",
        )
    with open(path) as f:
        return json.load(f)
