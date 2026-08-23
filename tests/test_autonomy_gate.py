"""Sanity checks on the derived cutoff, not a re-derivation - the
derivation itself (decision/derive_autonomy_thresholds.py) is a one-off
offline script run against the train set, not something to re-run inside
the test suite.
"""

from decision.autonomy_gate import AutonomyDecision, check


def test_cutoff_is_a_sane_finite_value():
    result = check(uncertainty=0.0)
    assert result.cutoff_uncertainty > 0.0
    assert result.cutoff_uncertainty < 1.0  # variance of a probability in [0,1]


def test_zero_uncertainty_auto_executes():
    result = check(uncertainty=0.0)
    assert result.decision == AutonomyDecision.AUTO_EXECUTE


def test_very_high_uncertainty_holds_for_approval():
    result = check(uncertainty=10.0)  # far above any realistic ensemble variance
    assert result.decision == AutonomyDecision.HOLD_FOR_APPROVAL


def test_boundary_is_inclusive_of_cutoff():
    cutoff = check(uncertainty=0.0).cutoff_uncertainty
    assert check(uncertainty=cutoff).decision == AutonomyDecision.AUTO_EXECUTE
