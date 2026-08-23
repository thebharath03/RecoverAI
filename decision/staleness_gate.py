"""Staleness gate - the second of the two gates. Approval-freshness is
folded into this gate as a TTL check (locked design decision) rather than
being a separate third gate.

Two independent checks, both returning the same result type:
  1. check() - immediately before execution, compare the state version
     used at scoring time against the current version. Abort and re-score
     on mismatch (the caller is expected to re-run scoring against the
     fresh state, not blindly retry the same action).
  2. check_approval_freshness() - a queued approval that sat too long
     resolves to STOPPED (expired) rather than executing late. TTL is
     supplied by the caller (orchestrator, Phase 8) when it queues the
     approval - not a hardcoded module constant, since "how long is too
     long" is an orchestration-time policy decision, not a gate-time one.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional

from env.simulator import State


class StalenessReasonCode(str, Enum):
    STATE_VERSION_MISMATCH = "STATE_VERSION_MISMATCH"
    APPROVAL_EXPIRED = "APPROVAL_EXPIRED"


@dataclass(frozen=True)
class StalenessResult:
    allowed: bool
    reason_code: Optional[StalenessReasonCode] = None

    @staticmethod
    def permit() -> "StalenessResult":
        return StalenessResult(allowed=True)

    @staticmethod
    def block(reason: StalenessReasonCode) -> "StalenessResult":
        return StalenessResult(allowed=False, reason_code=reason)


@dataclass(frozen=True)
class QueuedApproval:
    """A high-risk action's recorded approval, queued for execution.

    scored_at_version: the State.version the action was scored against
    when the approval was recorded.
    queued_at_monotonic / ttl_seconds: caller-supplied TTL for "approval
    sat in queue too long".
    """

    scored_at_version: int
    queued_at_monotonic: float
    ttl_seconds: float


def check(state: State, scored_at_version: int) -> StalenessResult:
    """Compare the state version used at scoring time to the current
    version. Abort on mismatch - the case moved on (e.g. the customer
    paid, or another attempt was recorded) between scoring and execution."""
    if state.version != scored_at_version:
        return StalenessResult.block(StalenessReasonCode.STATE_VERSION_MISMATCH)
    return StalenessResult.permit()


def check_approval_freshness(approval: QueuedApproval, now_monotonic: float) -> StalenessResult:
    """A queued approval past its TTL resolves to STOPPED (expired) rather
    than executing late."""
    if now_monotonic - approval.queued_at_monotonic > approval.ttl_seconds:
        return StalenessResult.block(StalenessReasonCode.APPROVAL_EXPIRED)
    return StalenessResult.permit()
