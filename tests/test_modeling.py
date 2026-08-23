from env.simulator import Action, DeclineCode, RevenueRecoveryEnv, State, StaticContext
from modeling.predict import predict_with_uncertainty


def test_predict_with_uncertainty_returns_bounded_prob_and_nonneg_variance():
    env = RevenueRecoveryEnv()
    state = env.reset(seed=123)
    for action in Action:
        mean_prob, variance = predict_with_uncertainty(state, action)
        assert 0.0 <= mean_prob <= 1.0
        assert variance >= 0.0


def test_predict_with_uncertainty_is_deterministic():
    ctx = StaticContext(amount_paise=250_000, decline_code=DeclineCode.BANK_TIMEOUT, tenure_days=300)
    state = State(static_context=ctx, history=(), elapsed_hours=10.0, version=0)

    p1 = predict_with_uncertainty(state, Action.RECOVERY_NUDGE)
    p2 = predict_with_uncertainty(state, Action.RECOVERY_NUDGE)
    assert p1 == p2


def test_predict_uses_all_five_fold_models():
    from modeling.predict import _load_fold_models

    models = _load_fold_models(Action.FULL_PAYMENT_LINK)
    assert len(models) == 5
