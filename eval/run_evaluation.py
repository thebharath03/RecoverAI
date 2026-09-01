"""Phase 9: policy comparison scorecard.

Runs the SAME set of test-distribution cases (TEST_SHIFT_CONFIG, one seed
per case) through all four policies via env/generate_dataset.py's shared
rollout() - reused UNMODIFIED, per that module's docstring - so every
policy is compared on identical starting cases; only how each policy acts
on them differs. Financial outcomes are computed with decision/ev.py's
money functions, the same functions the agent's own EV scoring reads from
- see that module's docstring on why that's one source of truth, not two
numbers that happen to agree.

Headline metric: the learned agent's total net recovered as a percentage
of the oracle's (Track B's ceiling - TRUE probabilities under backward
induction, see policies/oracle.py). This is the number
policies/learned_agent.py's docstring promises: the agent is deliberately
myopic (single-step EV, not the oracle's full lookahead), and this metric
is what validates that simplification rather than hiding it.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional, Union

from decision.ev import RecoveryLabel, gross_recovered_paise, sunk_cost
from env.generate_dataset import TEST_SHIFT_CONFIG, rollout
from env.simulator import Action, Outcome, RevenueRecoveryEnv, State, Terminal
from policies.base import Policy
from policies.learned_agent import LearnedAgentPolicy
from policies.oracle import OraclePolicy
from policies.rule_based_dunning import RuleBasedDunningPolicy
from policies.static_retry import StaticRetryPolicy

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# Order matters only for display - oracle first (the ceiling), agent next
# (the thing being validated against it), baselines last.
POLICIES: dict[str, Policy] = {
    "oracle": OraclePolicy(),
    "learned_agent": LearnedAgentPolicy(),
    "rule_based_dunning": RuleBasedDunningPolicy(),
    "static_retry": StaticRetryPolicy(),
}

Trace = list[tuple[State, Union[Action, Terminal], Optional[Outcome]]]


def _recovery_label(action: Action, success: bool) -> RecoveryLabel:
    """PARTIAL_PAYMENT_LINK success is a deliberate accept-partial outcome
    (see decision/ev.py's RecoveryLabel comment); every other successful
    action fully collects whatever it asked for (the full amount, or the
    discounted amount - DISCOUNTED_PAYMENT_LINK's "left on the table" is
    tracked separately by left_on_table_paise(), not by this label)."""
    if not success:
        return RecoveryLabel.NOT_RECOVERED
    if action == Action.PARTIAL_PAYMENT_LINK:
        return RecoveryLabel.PARTIALLY_RECOVERED
    return RecoveryLabel.FULLY_RECOVERED


@dataclass(frozen=True)
class CaseResult:
    label: RecoveryLabel
    gross_recovered_paise: int
    net_recovered_paise: int
    n_attempts: int


def score_trace(trace: Trace) -> CaseResult:
    """Turns one rollout() trace into its financial outcome.

    Every attempt actually fired costs its own sunk_cost(), win or lose -
    not just the final one. decision/ev.py's net_recovered_paise() is
    scoped to a single action's sunk cost (see its worked-example test,
    tests/test_ev_consistency.py); summing sunk_cost() over every attempt
    in the trace is this module's generalization to a full multi-attempt
    case, not a redefinition of that function.

    A trace's last entry is a Terminal (STOP/ESCALATE) only when the
    POLICY itself chose to stop - env/generate_dataset.rollout() never
    calls env.step() for that entry, so no attempt was actually fired and
    it costs nothing.
    """
    attempts = [(s, a, o) for s, a, o in trace if not isinstance(a, Terminal)]
    total_sunk = sum(sunk_cost(a) for _, a, _ in attempts)

    final_state, final_action, final_outcome = trace[-1]
    if isinstance(final_action, Terminal) or not final_outcome.success:
        return CaseResult(RecoveryLabel.NOT_RECOVERED, 0, -total_sunk, len(attempts))

    label = _recovery_label(final_action, True)
    gross = gross_recovered_paise(final_state, final_action, label)
    return CaseResult(label, gross, gross - total_sunk, len(attempts))


@dataclass(frozen=True)
class PolicyScorecard:
    policy_name: str
    n_cases: int
    recovery_rate: float
    mean_gross_recovered_paise: float
    mean_net_recovered_paise: float
    total_net_recovered_paise: int
    mean_attempts: float


def evaluate_policy(env: RevenueRecoveryEnv, policy: Policy, name: str, seeds: list[int]) -> PolicyScorecard:
    results = [score_trace(rollout(env, policy, seed=seed, config=TEST_SHIFT_CONFIG)) for seed in seeds]
    n = len(results)
    recovered = sum(1 for r in results if r.label != RecoveryLabel.NOT_RECOVERED)
    total_net = sum(r.net_recovered_paise for r in results)

    return PolicyScorecard(
        policy_name=name,
        n_cases=n,
        recovery_rate=recovered / n,
        mean_gross_recovered_paise=sum(r.gross_recovered_paise for r in results) / n,
        mean_net_recovered_paise=total_net / n,
        total_net_recovered_paise=total_net,
        mean_attempts=sum(r.n_attempts for r in results) / n,
    )


def run_evaluation(n_cases: int, base_seed: int) -> dict:
    env = RevenueRecoveryEnv()
    seeds = [base_seed + i for i in range(n_cases)]

    scorecards = {name: evaluate_policy(env, policy, name, seeds) for name, policy in POLICIES.items()}

    oracle_total = scorecards["oracle"].total_net_recovered_paise
    pct_of_oracle_ceiling = {
        name: (sc.total_net_recovered_paise / oracle_total * 100.0) if oracle_total else None
        for name, sc in scorecards.items()
    }

    return {
        "n_cases": n_cases,
        "base_seed": base_seed,
        "config": "TEST_SHIFT_CONFIG (env/generate_dataset.py)",
        "scorecards": {name: asdict(sc) for name, sc in scorecards.items()},
        "pct_of_oracle_ceiling": pct_of_oracle_ceiling,
    }


def _print_scorecard(result: dict) -> None:
    print(f"\n=== Policy scorecard ({result['n_cases']} cases, base_seed={result['base_seed']}) ===\n")
    header = f"{'policy':<20}{'recovery_rate':>15}{'mean_net_paise':>18}{'total_net_paise':>18}{'mean_attempts':>15}{'% of oracle':>13}"
    print(header)
    print("-" * len(header))
    for name, sc in result["scorecards"].items():
        pct = result["pct_of_oracle_ceiling"][name]
        pct_str = f"{pct:.1f}%" if pct is not None else "n/a"
        print(
            f"{name:<20}{sc['recovery_rate']*100:>14.1f}%{sc['mean_net_recovered_paise']:>18,.0f}"
            f"{sc['total_net_recovered_paise']:>18,d}{sc['mean_attempts']:>15.2f}{pct_str:>13}"
        )
    print()
    print(
        f"Headline: learned_agent recovers {result['pct_of_oracle_ceiling']['learned_agent']:.1f}% "
        f"of the oracle's (DP-optimal, true-probability) ceiling."
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--n-cases", type=int, default=300)
    parser.add_argument("--base-seed", type=int, default=3_000_000)
    parser.add_argument("--out", default=str(DATA_DIR / "scorecard.json"))
    args = parser.parse_args()

    result = run_evaluation(args.n_cases, args.base_seed)
    _print_scorecard(result)

    DATA_DIR.mkdir(exist_ok=True)
    with open(args.out, "w") as f:
        json.dump(result, f, indent=2)
    print(f"\nWrote {args.out}")


if __name__ == "__main__":
    main()
