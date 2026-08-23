from decision.staleness_gate import QueuedApproval, StalenessReasonCode, check, check_approval_freshness
from env.simulator import DeclineCode, State, StaticContext


def _state(version=0):
    return State(
        static_context=StaticContext(amount_paise=1_000_000, decline_code=DeclineCode.OTHER, tenure_days=100),
        history=(),
        elapsed_hours=0.0,
        version=version,
    )


def test_matching_version_permits():
    state = _state(version=3)
    result = check(state, scored_at_version=3)
    assert result.allowed is True


def test_version_mismatch_aborts():
    """Payment landed (or another attempt was recorded) between scoring
    and execution - the state moved on."""
    state = _state(version=4)
    result = check(state, scored_at_version=3)
    assert result.allowed is False
    assert result.reason_code == StalenessReasonCode.STATE_VERSION_MISMATCH


def test_approval_within_ttl_permits():
    approval = QueuedApproval(scored_at_version=1, queued_at_monotonic=100.0, ttl_seconds=300.0)
    result = check_approval_freshness(approval, now_monotonic=200.0)
    assert result.allowed is True


def test_approval_past_ttl_expires():
    approval = QueuedApproval(scored_at_version=1, queued_at_monotonic=100.0, ttl_seconds=300.0)
    result = check_approval_freshness(approval, now_monotonic=500.0)
    assert result.allowed is False
    assert result.reason_code == StalenessReasonCode.APPROVAL_EXPIRED
