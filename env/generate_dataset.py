"""Random-exploration rollouts + the shared rollout() function.

rollout() is reused UNMODIFIED by eval/run_evaluation.py (Phase 9) for all
four policies. Do not write a second copy anywhere.
"""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

import pandas as pd

from env.simulator import (
    Action,
    DeclineCode,
    GenerationConfig,
    Outcome,
    RevenueRecoveryEnv,
    State,
    Terminal,
    permitted_actions,
)
from policies.base import Policy

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

TRAIN_CONFIG = GenerationConfig()  # default distribution

TEST_SHIFT_CONFIG = GenerationConfig(
    amount_paise_min=20_000,   # wider range (train: 50k-500k)
    amount_paise_max=800_000,
    decline_code_weights={
        DeclineCode.BANK_TIMEOUT: 0.55,       # skewed toward bank_timeout (train: 0.25)
        DeclineCode.INSUFFICIENT_FUNDS: 0.20,
        DeclineCode.RISK_DECLINED: 0.10,
        DeclineCode.OTHER: 0.15,
    },
    tenure_days_min=15,
    tenure_days_max=600,        # skewed younger (train max: 1800)
)


class RandomExplorationPolicy:
    """Uniformly samples among permitted actions - never STOP/ESCALATE.

    Uniform sampling keeps context and action unconfounded, which is what
    makes supervised training on this data valid. Do not bias it toward
    "sensible" actions.
    """

    def __init__(self, rng: random.Random):
        self._rng = rng

    def select_action(self, state: State) -> Action:
        candidates = permitted_actions(state)
        return self._rng.choice(candidates)


def rollout(
    env: RevenueRecoveryEnv,
    policy: Policy,
    seed: int,
    config: GenerationConfig | None = None,
) -> list[tuple[State, Action | Terminal, Outcome | None]]:
    """Runs one case to completion.

    Returns one (state, action, outcome) tuple per decision point, in the
    order they occurred. outcome is None exactly when action is a Terminal
    (STOP/ESCALATE) - no env.step() is called for those.
    """
    rng = random.Random(seed)
    state = env.reset(seed=seed, config=config)
    trace: list[tuple[State, Action | Terminal, Outcome | None]] = []

    while True:
        action = policy.select_action(state)

        if isinstance(action, Terminal):
            trace.append((state, action, None))
            break

        new_state, outcome, done = env.step(state, action, rng=rng)
        trace.append((state, action, outcome))
        state = new_state

        if done:
            break

    return trace


def _flatten(rollout_id: int, trace: list[tuple[State, Action | Terminal, Outcome | None]]) -> list[dict]:
    rows = []
    for state, action, outcome in trace:
        last = state.history[-1] if state.history else None
        prior_failed_same_action = sum(
            1 for a in state.history if a.action == action and not a.success
        )
        rows.append(
            {
                "rollout_id": rollout_id,
                "amount_paise": state.static_context.amount_paise,
                "decline_code": state.static_context.decline_code.value,
                "tenure_days": state.static_context.tenure_days,
                "elapsed_hours": state.elapsed_hours,
                "attempt_index": len(state.history),
                "prior_failed_attempts_same_action": prior_failed_same_action,
                "last_action": last.action.value if last else None,
                "last_action_success": last.success if last else None,
                "action": action.value,
                "success": outcome.success if outcome is not None else None,
                "p_true": outcome.p_true if outcome is not None else None,
                "p_realized": outcome.p_realized if outcome is not None else None,
            }
        )
    return rows


def generate_rollouts(env: RevenueRecoveryEnv, n: int, base_seed: int, config: GenerationConfig) -> pd.DataFrame:
    all_rows = []
    for i in range(n):
        seed = base_seed + i
        policy = RandomExplorationPolicy(rng=random.Random(seed))
        trace = rollout(env, policy, seed=seed, config=config)
        all_rows.extend(_flatten(rollout_id=seed, trace=trace))
    return pd.DataFrame(all_rows)


def _print_verification_summary(train_df: pd.DataFrame, test_df: pd.DataFrame) -> None:
    print("\n=== Action distribution (train) ===")
    print(train_df["action"].value_counts(normalize=True))

    print("\n=== Feature histograms: train vs test (quick numeric summary) ===")
    for col in ["amount_paise", "tenure_days"]:
        print(f"\n{col}:")
        print("  train:", train_df[col].describe()[["min", "25%", "50%", "75%", "max"]].to_dict())
        print("  test :", test_df[col].describe()[["min", "25%", "50%", "75%", "max"]].to_dict())

    print("\ndecline_code mix:")
    print("  train:", train_df["decline_code"].value_counts(normalize=True).to_dict())
    print("  test :", test_df["decline_code"].value_counts(normalize=True).to_dict())


def _save_histogram_png(train_df: pd.DataFrame, test_df: pd.DataFrame) -> None:
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 3, figsize=(15, 4))

    axes[0].hist(train_df["amount_paise"], bins=30, alpha=0.5, label="train")
    axes[0].hist(test_df["amount_paise"], bins=30, alpha=0.5, label="test")
    axes[0].set_title("amount_paise")
    axes[0].legend()

    axes[1].hist(train_df["tenure_days"], bins=30, alpha=0.5, label="train")
    axes[1].hist(test_df["tenure_days"], bins=30, alpha=0.5, label="test")
    axes[1].set_title("tenure_days")
    axes[1].legend()

    train_counts = train_df["decline_code"].value_counts(normalize=True)
    test_counts = test_df["decline_code"].value_counts(normalize=True)
    codes = sorted(set(train_counts.index) | set(test_counts.index))
    x = range(len(codes))
    axes[2].bar([i - 0.2 for i in x], [train_counts.get(c, 0) for c in codes], width=0.4, label="train")
    axes[2].bar([i + 0.2 for i in x], [test_counts.get(c, 0) for c in codes], width=0.4, label="test")
    axes[2].set_xticks(list(x))
    axes[2].set_xticklabels(codes, rotation=30, ha="right")
    axes[2].set_title("decline_code mix")
    axes[2].legend()

    fig.tight_layout()
    out_path = DATA_DIR / "train_vs_test_histograms.png"
    fig.savefig(out_path, dpi=120)
    print(f"\nSaved {out_path}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--train-rollouts", type=int, default=2000)
    parser.add_argument("--test-rollouts", type=int, default=500)
    parser.add_argument("--train-seed", type=int, default=1_000_000)
    parser.add_argument("--test-seed", type=int, default=2_000_000)
    args = parser.parse_args()

    DATA_DIR.mkdir(exist_ok=True)
    env = RevenueRecoveryEnv()

    print(f"Generating {args.train_rollouts} train rollouts (default distribution)...")
    train_df = generate_rollouts(env, args.train_rollouts, args.train_seed, TRAIN_CONFIG)

    print(f"Generating {args.test_rollouts} test rollouts (shifted distribution)...")
    test_df = generate_rollouts(env, args.test_rollouts, args.test_seed, TEST_SHIFT_CONFIG)

    train_path = DATA_DIR / "train.parquet"
    test_path = DATA_DIR / "test.parquet"
    train_df.to_parquet(train_path, index=False)
    test_df.to_parquet(test_path, index=False)
    print(f"\nWrote {train_path} ({len(train_df)} rows)")
    print(f"Wrote {test_path} ({len(test_df)} rows)")

    metadata = {
        "train": {
            "n_rollouts": args.train_rollouts,
            "base_seed": args.train_seed,
            "n_rows": len(train_df),
            "config": "default (GenerationConfig())",
        },
        "test": {
            "n_rollouts": args.test_rollouts,
            "base_seed": args.test_seed,
            "n_rows": len(test_df),
            "config": {
                "amount_paise_min": TEST_SHIFT_CONFIG.amount_paise_min,
                "amount_paise_max": TEST_SHIFT_CONFIG.amount_paise_max,
                "decline_code_weights": {k.value: v for k, v in TEST_SHIFT_CONFIG.decline_code_weights.items()},
                "tenure_days_min": TEST_SHIFT_CONFIG.tenure_days_min,
                "tenure_days_max": TEST_SHIFT_CONFIG.tenure_days_max,
            },
            "shift_description": "decline_code skewed toward bank_timeout, wider amount range, tenure skewed younger",
        },
    }
    with open(DATA_DIR / "dataset_metadata.json", "w") as f:
        json.dump(metadata, f, indent=2)
    print(f"Wrote {DATA_DIR / 'dataset_metadata.json'}")

    _print_verification_summary(train_df, test_df)
    _save_histogram_png(train_df, test_df)


if __name__ == "__main__":
    main()
