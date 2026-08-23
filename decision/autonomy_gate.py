"""Autonomy gate - decides whether the chosen action fires automatically
or is held for approval, based on the model's uncertainty on that
decision.

The cutoff is DERIVED, not chosen: see
decision/derive_autonomy_thresholds.py, which buckets train-set decisions
by uncertainty decile, computes mean regret against TRUE probabilities
(never the agent's own estimate) per bucket, and sets the cutoff at the
highest decile whose mean regret stays under 10% of mean action value.
Run that script to (re)write data/autonomy_thresholds.json whenever the
models are retrained - this module refuses to guess a cutoff if that file
is missing, rather than falling back to a hardcoded number.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache
from pathlib import Path

THRESHOLDS_PATH = Path(__file__).resolve().parent.parent / "data" / "autonomy_thresholds.json"


class AutonomyDecision(str, Enum):
    AUTO_EXECUTE = "AUTO_EXECUTE"
    HOLD_FOR_APPROVAL = "HOLD_FOR_APPROVAL"


@dataclass(frozen=True)
class AutonomyResult:
    decision: AutonomyDecision
    uncertainty: float
    cutoff_uncertainty: float


@lru_cache(maxsize=1)
def _load_cutoff() -> float:
    if not THRESHOLDS_PATH.exists():
        raise FileNotFoundError(
            f"{THRESHOLDS_PATH} not found - run "
            "`python -m decision.derive_autonomy_thresholds` first. "
            "The autonomy gate refuses to guess a cutoff."
        )
    with open(THRESHOLDS_PATH) as f:
        return json.load(f)["cutoff_uncertainty"]


def check(uncertainty: float) -> AutonomyResult:
    cutoff = _load_cutoff()
    decision = (
        AutonomyDecision.AUTO_EXECUTE
        if uncertainty <= cutoff
        else AutonomyDecision.HOLD_FOR_APPROVAL
    )
    return AutonomyResult(decision=decision, uncertainty=uncertainty, cutoff_uncertainty=cutoff)
