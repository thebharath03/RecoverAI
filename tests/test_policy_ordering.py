"""Phase 4 exit criterion: all four policies run through the identical
rollout() loop and produce sane, ordered results:
  static <= rule-based <= agent <= oracle
on mean net value over a held-out seed set (disjoint from the Phase 2
train/test generation seed ranges).

If this ordering breaks, it means something upstream (EV terms, p_star, or
a policy's own logic) is wrong - see decision/ev.py's design-parameter
comments and policies/rule_based_dunning.py's docstring for the diagnosis
that shaped the current design (an earlier rule-based mapping sent the
largest decline-code segment to the second-worst-EV action, so rule-based
scored below static_retry; fixed by aligning the fixed rules with the
actual reward structure, not by loosening this test).
"""

from decision.ev import actual_amount_requested, friction_penalty, risk_penalty, sunk_cost
from env.generate_dataset import rollout
from env.simulator import RevenueRecoveryEnv, Terminal
from policies.learned_agent import LearnedAgentPolicy
from policies.oracle import OraclePolicy
from policies.rule_based_dunning import RuleBasedDunningPolicy
from policies.static_retry import StaticRetryPolicy

HELD_OUT_SEEDS = range(5_000_000, 5_000_000 + 300)


def rollout_net_value(trace) -> float:
    total = 0.0
    for state, action, outcome in trace:
        if isinstance(action, Terminal):
            continue
        cost = sunk_cost(action) + risk_penalty(state, action) + friction_penalty(state, action)
        if outcome.success:
            total += actual_amount_requested(state, action) - cost
        else:
            total -= cost
    return total


def mean_net_value(policy, env, seeds) -> float:
    return sum(rollout_net_value(rollout(env, policy, seed=s)) for s in seeds) / len(seeds)


def test_policy_ordering_static_le_rule_le_agent_le_oracle():
    env = RevenueRecoveryEnv()

    static_value = mean_net_value(StaticRetryPolicy(), env, HELD_OUT_SEEDS)
    rule_value = mean_net_value(RuleBasedDunningPolicy(), env, HELD_OUT_SEEDS)
    agent_value = mean_net_value(LearnedAgentPolicy(), env, HELD_OUT_SEEDS)
    oracle_value_mean = mean_net_value(OraclePolicy(), env, HELD_OUT_SEEDS)

    print(
        f"\nstatic={static_value:.1f} rule={rule_value:.1f} "
        f"agent={agent_value:.1f} oracle={oracle_value_mean:.1f}"
    )

    assert static_value <= rule_value, "rule-based should beat blind static retry"
    assert rule_value <= agent_value, "learned agent should beat the fixed-rule baseline"
    assert agent_value <= oracle_value_mean, "oracle (true probabilities) should be an upper bound"

    best_baseline = max(static_value, rule_value)
    headline = (agent_value - best_baseline) / (oracle_value_mean - best_baseline)
    print(f"headline (agent-best_baseline)/(oracle-best_baseline) = {headline:.4f}")
    assert 0.0 < headline < 1.0, "agent should close some, but not all, of the gap to oracle"
