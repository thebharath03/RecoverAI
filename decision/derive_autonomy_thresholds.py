"""Derives decision/autonomy_gate.py's auto-execute uncertainty cutoff
from mean regret computed over the train set. Run this whenever the
models are retrained; the cutoff is read off the table this script prints
and writes to data/autonomy_thresholds.json - never hand-edited.

REGRET DEFINITION (both terms use TRUE p_star - never the agent's own
estimate, which would let the agent's own miscalibration mark its own
homework):
  best_decision_value   = max(0, max over interventions of
                           ev(state, a, p_star(state, a)))
                           (0 is included because STOP - never firing - is
                           always an available decision worth exactly 0,
                           same convention as policies/oracle.py)
  chosen_decision_value = ev(state, agent_choice, p_star(state, agent_choice))
                           if the agent (using its ESTIMATED probabilities)
                           would fire an intervention, else 0 if it would STOP
  regret = best_decision_value - chosen_decision_value   (>= 0 by construction)

UNCERTAINTY bucketed on: the ensemble variance of whichever action's
ESTIMATED EV drove the agent's decision (the action it would fire, or -
if it would STOP - the best-estimated candidate that still wasn't good
enough). This is "how uncertain was the input to this decision", not just
"how uncertain is the winning action".

Decision points are the exact train-set rollouts (same seed, same config,
same policy) that env/generate_dataset.py used for data/train.parquet -
see data/dataset_metadata.json. Replayed here (not read back from the
parquet) because p_star needs each state's full attempt history to score
hypothetical candidate actions the random-exploration policy didn't
actually take there - not reconstructible from the flattened rows.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

import pandas as pd

from decision.ev import ev
from env.generate_dataset import TRAIN_CONFIG, RandomExplorationPolicy, rollout
from env.ground_truth import p_star
from env.simulator import INTERVENTIONS, RevenueRecoveryEnv, State, Terminal
from modeling.predict import predict_with_uncertainty

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
THRESHOLDS_PATH = DATA_DIR / "autonomy_thresholds.json"

TRAIN_N_ROLLOUTS = 2000  # must match data/dataset_metadata.json's train config
TRAIN_BASE_SEED = 1_000_000
N_DECILES = 10
REGRET_BUDGET_FRACTION = 0.10  # named in the phase plan: "under 10% of mean action value"


def _collect_decision_points() -> list[State]:
    env = RevenueRecoveryEnv()
    states: list[State] = []
    for i in range(TRAIN_N_ROLLOUTS):
        seed = TRAIN_BASE_SEED + i
        policy = RandomExplorationPolicy(rng=random.Random(seed))
        trace = rollout(env, policy, seed=seed, config=TRAIN_CONFIG)
        for state, action, _outcome in trace:
            if isinstance(action, Terminal):
                continue
            states.append(state)
    return states


def _decision_record(state: State) -> dict:
    true_values = {}
    est_values = {}
    est_variance = {}
    for action in INTERVENTIONS:
        true_values[action] = ev(state, action, p_star(state, action))
        mean_prob, variance = predict_with_uncertainty(state, action)
        est_values[action] = ev(state, action, mean_prob)
        est_variance[action] = variance

    agent_choice = max(INTERVENTIONS, key=lambda a: est_values[a])
    agent_fires = est_values[agent_choice] > 0

    best_decision_value = max(0.0, max(true_values.values()))
    chosen_decision_value = true_values[agent_choice] if agent_fires else 0.0

    return {
        "uncertainty": est_variance[agent_choice],
        "regret": best_decision_value - chosen_decision_value,
        "best_decision_value": best_decision_value,
    }


def derive() -> dict:
    states = _collect_decision_points()
    df = pd.DataFrame(_decision_record(s) for s in states)

    df["decile"] = pd.qcut(df["uncertainty"], q=N_DECILES, labels=False, duplicates="drop")

    mean_action_value = df["best_decision_value"].mean()
    regret_budget = REGRET_BUDGET_FRACTION * mean_action_value

    table = []
    for decile in sorted(df["decile"].unique()):
        bucket = df[df["decile"] == decile]
        mean_regret = float(bucket["regret"].mean())
        table.append(
            {
                "decile": int(decile),
                "n": int(len(bucket)),
                "uncertainty_max": float(bucket["uncertainty"].max()),
                "mean_regret": mean_regret,
                "under_budget": bool(mean_regret < regret_budget),
            }
        )

    qualifying = [row for row in table if row["under_budget"]]
    if not qualifying:
        raise RuntimeError(
            "No uncertainty decile stays under the regret budget - the model's "
            "uncertainty signal isn't usable for autonomy gating as derived. "
            "Do not fall back to a guessed threshold; investigate calibration first."
        )
    cutoff_row = max(qualifying, key=lambda row: row["decile"])

    return {
        "n_decision_points": len(df),
        "mean_action_value": float(mean_action_value),
        "regret_budget_fraction": REGRET_BUDGET_FRACTION,
        "regret_budget_value": float(regret_budget),
        "cutoff_decile": cutoff_row["decile"],
        "cutoff_uncertainty": cutoff_row["uncertainty_max"],
        "table": table,
    }


def main() -> None:
    result = derive()
    DATA_DIR.mkdir(exist_ok=True)
    with open(THRESHOLDS_PATH, "w") as f:
        json.dump(result, f, indent=2)

    print(f"n_decision_points = {result['n_decision_points']}")
    print(f"mean_action_value = {result['mean_action_value']:.1f} paise")
    print(
        f"regret_budget ({REGRET_BUDGET_FRACTION:.0%} of mean action value) "
        f"= {result['regret_budget_value']:.1f} paise"
    )
    print()
    print(f"{'decile':>6} {'n':>6} {'uncertainty_max':>16} {'mean_regret':>12} {'under_budget':>13}")
    for row in result["table"]:
        print(
            f"{row['decile']:>6} {row['n']:>6} {row['uncertainty_max']:>16.5f} "
            f"{row['mean_regret']:>12.1f} {str(row['under_budget']):>13}"
        )
    print()
    print(
        f"Derived cutoff: decile {result['cutoff_decile']}, "
        f"uncertainty <= {result['cutoff_uncertainty']:.5f} -> auto-execute"
    )
    print(f"Wrote {THRESHOLDS_PATH}")


if __name__ == "__main__":
    main()
