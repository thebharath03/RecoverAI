"""Does the learned agent's edge over rule_based_dunning concentrate in
high-uncertainty decisions, or is it just noise?

eval/run_evaluation.py's single-run scorecard showed learned_agent and
rule_based_dunning within ~0.1% of each other in total net recovered -
close enough that it's not obvious from one run whether the agent is
actually adding value anywhere, or whether the two are just
indistinguishable given sampling noise. This module answers that
directly: for each case, get the uncertainty
(modeling/predict.py's ensemble variance) on the SAME first decision the
agent would act on, then compare the agent's and rule_based_dunning's
full-rollout net recovered on that case, bucketed by that uncertainty
into deciles - the same bucketing decision/autonomy_gate.py's cutoff was
derived from (decision/derive_autonomy_thresholds.py).

Both policies run the SAME seed (same starting case); their trajectories
can diverge after the first action since they may choose different
actions, so the first decision's uncertainty is used as the case's
bucketing key - it's the only point at which "the same case" is directly
comparable between the two policies before any divergence.
"""

from __future__ import annotations

import argparse

import pandas as pd

from decision.ev import ev
from env.generate_dataset import TEST_SHIFT_CONFIG, rollout
from env.simulator import RevenueRecoveryEnv, permitted_actions
from eval.run_evaluation import score_trace
from modeling.predict import predict_with_uncertainty
from policies.learned_agent import LearnedAgentPolicy
from policies.rule_based_dunning import RuleBasedDunningPolicy

N_DECILES = 10


def first_decision_uncertainty(env: RevenueRecoveryEnv, seed: int) -> float:
    """The ensemble variance of whichever action LearnedAgentPolicy would
    fire first on this case - i.e. exactly the uncertainty value
    decision/autonomy_gate.py would gate on for this decision in
    production."""
    state = env.reset(seed=seed, config=TEST_SHIFT_CONFIG)
    best_value, best_uncertainty = float("-inf"), None
    for action in permitted_actions(state):
        mean_prob, variance = predict_with_uncertainty(state, action)
        value = ev(state, action, mean_prob)
        if value > best_value:
            best_value, best_uncertainty = value, variance
    return best_uncertainty


def per_case_comparison(n_cases: int, base_seed: int) -> pd.DataFrame:
    env = RevenueRecoveryEnv()
    agent = LearnedAgentPolicy()
    rule_based = RuleBasedDunningPolicy()

    rows = []
    for i in range(n_cases):
        seed = base_seed + i
        uncertainty = first_decision_uncertainty(env, seed)
        agent_net = score_trace(rollout(env, agent, seed=seed, config=TEST_SHIFT_CONFIG)).net_recovered_paise
        rb_net = score_trace(rollout(env, rule_based, seed=seed, config=TEST_SHIFT_CONFIG)).net_recovered_paise
        rows.append(
            {
                "seed": seed,
                "uncertainty": uncertainty,
                "agent_net_paise": agent_net,
                "rule_based_net_paise": rb_net,
                "gap_paise": agent_net - rb_net,
            }
        )
    return pd.DataFrame(rows)


def decile_breakdown(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["uncertainty_decile"] = pd.qcut(df["uncertainty"], q=N_DECILES, labels=False, duplicates="drop")
    summary = (
        df.groupby("uncertainty_decile")
        .agg(
            n=("gap_paise", "size"),
            mean_uncertainty=("uncertainty", "mean"),
            mean_agent_net_paise=("agent_net_paise", "mean"),
            mean_rule_based_net_paise=("rule_based_net_paise", "mean"),
            mean_gap_paise=("gap_paise", "mean"),
            agent_win_rate=("gap_paise", lambda g: float((g > 0).mean())),
        )
        .reset_index()
    )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--n-cases", type=int, default=300)
    parser.add_argument("--base-seed", type=int, default=7_000_000)
    args = parser.parse_args()

    df = per_case_comparison(args.n_cases, args.base_seed)
    summary = decile_breakdown(df)

    print(f"\n=== Aggregate ({args.n_cases} cases, base_seed={args.base_seed}) ===")
    print(f"mean gap (agent - rule_based), paise: {df['gap_paise'].mean():,.0f}")
    print(f"agent win rate (agent_net > rule_based_net): {(df['gap_paise'] > 0).mean()*100:.1f}%")

    print("\n=== Uncertainty-decile breakdown (agent vs rule_based_dunning) ===")
    print(summary.to_string(index=False))

    from pathlib import Path

    out_path = Path(__file__).resolve().parent.parent / "data" / "uncertainty_decile_breakdown.csv"
    summary.to_csv(out_path, index=False)
    print(f"\nWrote {out_path}")


if __name__ == "__main__":
    main()
