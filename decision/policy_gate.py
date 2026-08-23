"""Policy gate - blocks any action that violates a hard rule. This is the
gate run live in the demo.

Regulatory blocks (config/constants.py - cited to NPCI/RBI elsewhere in
this project, see README):
  - MAX_ATTEMPTS reached
  - MIN_RETRY_GAP_HOURS not yet elapsed since the last attempt
  (WINDOW_HOURS needs no separate check here: under the simulator/oracle's
  deterministic clock, reaching MAX_ATTEMPTS and reaching WINDOW_HOURS
  always coincide - see env/simulator.py State.append - so MAX_ATTEMPTS
  already covers it.)

Business-policy blocks (calibrated judgment calls, NOT citations - see
README for the distinction from the regulatory constants above):
  - a discount above MAX_DISCOUNT_FRACTION - hard-blocked, no approval
    can override this one
  - a "high-risk" discount (above the DISCOUNT_FRACTION standard rate but
    at or below MAX_DISCOUNT_FRACTION) attempted without a recorded
    approval

Every block returns a structured GateResult with a reason code - never a
bare False. The reason code is what's shown live in the demo.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional

from config.constants import MAX_ATTEMPTS, MIN_RETRY_GAP_HOURS
from decision.ev import DISCOUNT_FRACTION
from env.simulator import Action, State

MAX_DISCOUNT_FRACTION = 0.25  # Business policy ceiling, NOT regulatory.
# Bounds margin erosion and gaming-precedent risk that the EV formula
# doesn't price in on its own (almost any discount with p>0 is
# EV-positive vs. recovering nothing, so EV alone puts no ceiling on it).
# 2.5x the DISCOUNT_FRACTION standard rate - a reasoned default, not a
# cited constant. See README.

HIGH_RISK_DISCOUNT_THRESHOLD = DISCOUNT_FRACTION  # Any discount above the
# 10% standard rate is "high-risk" and needs a recorded approval, even
# though it's still within the MAX_DISCOUNT_FRACTION cap. Reuses the
# existing DISCOUNT_FRACTION constant rather than introducing a second,
# unrelated number.


class GateReasonCode(str, Enum):
    MAX_ATTEMPTS_REACHED = "MAX_ATTEMPTS_REACHED"
    MIN_RETRY_GAP_NOT_ELAPSED = "MIN_RETRY_GAP_NOT_ELAPSED"
    DISCOUNT_EXCEEDS_POLICY_LIMIT = "DISCOUNT_EXCEEDS_POLICY_LIMIT"
    HIGH_RISK_ACTION_UNAPPROVED = "HIGH_RISK_ACTION_UNAPPROVED"


@dataclass(frozen=True)
class GateResult:
    allowed: bool
    reason_code: Optional[GateReasonCode] = None

    @staticmethod
    def permit() -> "GateResult":
        return GateResult(allowed=True, reason_code=None)

    @staticmethod
    def block(reason: GateReasonCode) -> "GateResult":
        return GateResult(allowed=False, reason_code=reason)


def is_high_risk(action: Action, discount_fraction: Optional[float]) -> bool:
    """A DISCOUNTED_PAYMENT_LINK requesting more than the standard 10%
    discount is high-risk and needs a recorded approval before it can
    fire. discount_fraction=None means "the standard rate" - never
    high-risk. See README for why this beats an amount-based cutoff."""
    if action != Action.DISCOUNTED_PAYMENT_LINK:
        return False
    if discount_fraction is None:
        return False
    return discount_fraction > HIGH_RISK_DISCOUNT_THRESHOLD


def check(
    state: State,
    action: Action,
    *,
    discount_fraction: Optional[float] = None,
    approved: bool = False,
) -> GateResult:
    """Evaluate every hard rule for firing `action` from `state`.

    discount_fraction: the discount being requested for a
    DISCOUNTED_PAYMENT_LINK, if it differs from the DISCOUNT_FRACTION
    standard rate. None means "use the standard rate", which is always
    permitted (it never reaches the high-risk or cap checks below).

    approved: whether a human has recorded approval for this specific
    high-risk action. Ignored for non-high-risk requests.
    """
    if len(state.history) >= MAX_ATTEMPTS:
        return GateResult.block(GateReasonCode.MAX_ATTEMPTS_REACHED)

    if state.history:
        last_attempt_hours = state.history[-1].elapsed_hours_at_attempt
        if state.elapsed_hours - last_attempt_hours < MIN_RETRY_GAP_HOURS:
            return GateResult.block(GateReasonCode.MIN_RETRY_GAP_NOT_ELAPSED)

    if action == Action.DISCOUNTED_PAYMENT_LINK and discount_fraction is not None:
        if discount_fraction > MAX_DISCOUNT_FRACTION:
            return GateResult.block(GateReasonCode.DISCOUNT_EXCEEDS_POLICY_LIMIT)
        if is_high_risk(action, discount_fraction) and not approved:
            return GateResult.block(GateReasonCode.HIGH_RISK_ACTION_UNAPPROVED)

    return GateResult.permit()
