"""Phase 6 exit criterion: the three named tests below all pass, and each
can be invoked individually from the CLI
(pytest tests/test_policy_gates.py::test_name -v) for the demo.
test_high_risk_action_without_approval_blocked is the one run live.
"""

from config.constants import MAX_ATTEMPTS, MIN_RETRY_GAP_HOURS
from decision.policy_gate import GateReasonCode, check
from env.simulator import Action, AttemptRecord, DeclineCode, State, StaticContext


def _state(history=(), elapsed_hours=0.0, amount_paise=1_000_000):
    return State(
        static_context=StaticContext(
            amount_paise=amount_paise,
            decline_code=DeclineCode.INSUFFICIENT_FUNDS,
            tenure_days=365,
        ),
        history=history,
        elapsed_hours=elapsed_hours,
    )


def test_max_attempts_reached_blocks():
    """Proves the regulatory cap is enforced, not just claimed."""
    history = tuple(
        AttemptRecord(
            action=Action.FULL_PAYMENT_LINK,
            success=False,
            elapsed_hours_at_attempt=float(i * MIN_RETRY_GAP_HOURS),
        )
        for i in range(MAX_ATTEMPTS)
    )
    state = _state(history=history, elapsed_hours=MAX_ATTEMPTS * MIN_RETRY_GAP_HOURS)

    result = check(state, Action.FULL_PAYMENT_LINK)

    assert result.allowed is False
    assert result.reason_code == GateReasonCode.MAX_ATTEMPTS_REACHED


def test_discount_exceeding_policy_limit_rejected():
    """Proves the gate actually blocks, not just logs. 30% is above the
    25% hard cap - never reaches the approval question at all."""
    state = _state()

    result = check(state, Action.DISCOUNTED_PAYMENT_LINK, discount_fraction=0.30)

    assert result.allowed is False
    assert result.reason_code == GateReasonCode.DISCOUNT_EXCEEDS_POLICY_LIMIT


def test_high_risk_action_without_approval_blocked():
    """Run live in the demo. 15% is above the 10% standard rate but at
    or below the 25% hard cap - the tier that exercises the approval
    gate, not the discount cap."""
    state = _state()

    unapproved = check(state, Action.DISCOUNTED_PAYMENT_LINK, discount_fraction=0.15, approved=False)
    assert unapproved.allowed is False
    assert unapproved.reason_code == GateReasonCode.HIGH_RISK_ACTION_UNAPPROVED

    approved = check(state, Action.DISCOUNTED_PAYMENT_LINK, discount_fraction=0.15, approved=True)
    assert approved.allowed is True
    assert approved.reason_code is None


def test_min_retry_gap_not_elapsed_blocks():
    """The other regulatory rule policy_gate.py claims to enforce - not
    named in the phase plan's three, but cheap and worth covering since
    it's part of this module's contract."""
    history = (AttemptRecord(action=Action.FULL_PAYMENT_LINK, success=False, elapsed_hours_at_attempt=0.0),)
    state = _state(history=history, elapsed_hours=10.0)  # < 24h since last attempt

    result = check(state, Action.RECOVERY_NUDGE)

    assert result.allowed is False
    assert result.reason_code == GateReasonCode.MIN_RETRY_GAP_NOT_ELAPSED


def test_standard_discount_rate_needs_no_approval():
    """The default 10% rate (discount_fraction=None, i.e. "use the
    standard rate") is always permitted - it's neither high-risk nor
    over the cap."""
    state = _state()

    result = check(state, Action.DISCOUNTED_PAYMENT_LINK)

    assert result.allowed is True
