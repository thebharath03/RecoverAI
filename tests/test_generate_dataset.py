import random

from env.generate_dataset import RandomExplorationPolicy, TEST_SHIFT_CONFIG, TRAIN_CONFIG, generate_rollouts, rollout
from env.simulator import RevenueRecoveryEnv, Terminal, permitted_actions


def test_random_policy_never_returns_terminal():
    env = RevenueRecoveryEnv()
    state = env.reset(seed=5)
    policy = RandomExplorationPolicy(rng=random.Random(5))
    action = policy.select_action(state)
    assert not isinstance(action, Terminal)
    assert action in permitted_actions(state)


def test_rollout_terminates_and_flattens_cleanly():
    env = RevenueRecoveryEnv()
    policy = RandomExplorationPolicy(rng=random.Random(11))
    trace = rollout(env, policy, seed=11)
    assert len(trace) >= 1
    # every entry from RandomExplorationPolicy has a real Outcome (never terminal)
    for _, action, outcome in trace:
        assert not isinstance(action, Terminal)
        assert outcome is not None


def test_generate_rollouts_produces_expected_row_shape():
    env = RevenueRecoveryEnv()
    df = generate_rollouts(env, n=20, base_seed=999, config=TRAIN_CONFIG)
    assert len(df) >= 20  # at least one row per rollout
    expected_cols = {
        "rollout_id", "amount_paise", "decline_code", "tenure_days", "elapsed_hours",
        "attempt_index", "prior_failed_attempts_same_action", "last_action",
        "last_action_success", "action", "success", "p_true", "p_realized",
    }
    assert expected_cols.issubset(df.columns)
    assert df["success"].notna().all()


def test_test_config_is_shifted_from_train_config():
    assert TEST_SHIFT_CONFIG.tenure_days_max < TRAIN_CONFIG.tenure_days_max
    assert TEST_SHIFT_CONFIG.amount_paise_max > TRAIN_CONFIG.amount_paise_max
    assert TEST_SHIFT_CONFIG.amount_paise_min < TRAIN_CONFIG.amount_paise_min
