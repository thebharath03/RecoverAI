import random

from config.constants import MAX_ATTEMPTS, MIN_RETRY_GAP_HOURS, WINDOW_HOURS
from env.ground_truth import p_star
from env.simulator import Action, DeclineCode, RevenueRecoveryEnv, State, StaticContext, permitted_actions


def test_reset_is_deterministic_for_a_given_seed():
    env = RevenueRecoveryEnv()
    s1 = env.reset(seed=42)
    s2 = env.reset(seed=42)
    assert s1 == s2


def test_reset_varies_across_seeds():
    env = RevenueRecoveryEnv()
    states = {env.reset(seed=i).static_context for i in range(20)}
    assert len(states) > 1


def test_step_advances_elapsed_hours_by_min_retry_gap():
    env = RevenueRecoveryEnv()
    state = env.reset(seed=1)
    new_state, _, _ = env.step(state, Action.FULL_PAYMENT_LINK, rng=random.Random(1))
    assert new_state.elapsed_hours == state.elapsed_hours + MIN_RETRY_GAP_HOURS


def test_env_terminates_by_max_attempts():
    env = RevenueRecoveryEnv()
    state = env.reset(seed=7)
    rng = random.Random(7)
    steps = 0
    done = False
    while not done and steps < MAX_ATTEMPTS + 2:
        action = rng.choice(permitted_actions(state))
        state, outcome, done = env.step(state, action, rng=rng)
        steps += 1
        if done and not outcome.success:
            break
    assert len(state.history) <= MAX_ATTEMPTS
    assert state.is_terminal() or outcome.success


def test_permitted_actions_empty_once_terminal():
    ctx = StaticContext(amount_paise=100_000, decline_code=DeclineCode.OTHER, tenure_days=100)
    state = State(static_context=ctx, history=(), elapsed_hours=WINDOW_HOURS, version=0)
    assert permitted_actions(state) == ()


def test_step_rejects_action_not_permitted():
    env = RevenueRecoveryEnv()
    ctx = StaticContext(amount_paise=100_000, decline_code=DeclineCode.OTHER, tenure_days=100)
    state = State(static_context=ctx, history=(), elapsed_hours=WINDOW_HOURS, version=0)
    try:
        env.step(state, Action.FULL_PAYMENT_LINK)
        assert False, "expected ValueError"
    except ValueError:
        pass


def test_p_star_always_within_clamp_bounds():
    env = RevenueRecoveryEnv()
    rng = random.Random(3)
    for seed in range(50):
        state = env.reset(seed=seed)
        for action in Action:
            p = p_star(state, action)
            assert 0.01 <= p <= 0.95


def test_repeated_failed_action_has_lower_probability_than_first_attempt():
    ctx = StaticContext(amount_paise=200_000, decline_code=DeclineCode.OTHER, tenure_days=200)
    fresh_state = State(static_context=ctx, history=(), elapsed_hours=30.0, version=0)
    p_first = p_star(fresh_state, Action.FULL_PAYMENT_LINK)

    failed_once = fresh_state.append(Action.FULL_PAYMENT_LINK, success=False)
    p_second = p_star(failed_once, Action.FULL_PAYMENT_LINK)

    assert p_second < p_first


def test_state_append_advances_deterministically():
    ctx = StaticContext(amount_paise=200_000, decline_code=DeclineCode.OTHER, tenure_days=200)
    state = State(static_context=ctx, history=(), elapsed_hours=0.0, version=0)
    next_state = state.append(Action.RECOVERY_NUDGE, success=False)
    assert next_state.elapsed_hours == MIN_RETRY_GAP_HOURS
    assert next_state.version == 1
    assert len(next_state.history) == 1
