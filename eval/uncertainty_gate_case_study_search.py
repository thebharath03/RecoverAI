"""Task 3 search: find a case where the autonomy gate held the SAME
action rule_based_dunning would have fired immediately, with no
hesitation - the concrete evidence (or lack of it) behind "the agent's
edge isn't revenue, it's knowing when it doesn't know."

Searches only the FIRST decision point of each case (attempt_index=0):
that's the only point where rule_based_dunning's action is a pure,
context-free function of decline_code (DECLINE_CODE_ACTION_MAP) directly
comparable to learned_agent's top-EV choice on the identical starting
state. Beyond the first decision, the two policies' trajectories diverge
(different actions taken -> different subsequent states), so there is no
literal "same state, two policies" comparison to make - see
eval/README.md's stated scope for why the decile analysis is also
first-decision-only.

Uses the SAME 5 seeds x 150 cases = 750 cases as eval/README.md's
multi-seed distribution and pooled decile breakdown, so this is drawn
from data already reported elsewhere in this analysis, not a fresh
cherry-picked sample.
"""

from __future__ import annotations

import json

from decision import autonomy_gate
from decision.ev import ev
from env.generate_dataset import TEST_SHIFT_CONFIG
from env.simulator import RevenueRecoveryEnv, permitted_actions
from modeling.predict import predict_with_uncertainty
from policies.rule_based_dunning import DECLINE_CODE_ACTION_MAP

BASE_SEEDS = [1_000_000, 2_000_000, 3_000_000, 4_000_000, 5_000_000]
N_CASES = 150


def first_decision_record(env: RevenueRecoveryEnv, seed: int) -> dict:
    state = env.reset(seed=seed, config=TEST_SHIFT_CONFIG)

    best_action, best_value, best_p, best_uncertainty = None, float("-inf"), None, None
    for action in permitted_actions(state):
        mean_prob, variance = predict_with_uncertainty(state, action)
        value = ev(state, action, mean_prob)
        if value > best_value:
            best_action, best_value, best_p, best_uncertainty = action, value, mean_prob, variance

    rule_based_action = DECLINE_CODE_ACTION_MAP[state.static_context.decline_code]
    gate_result = autonomy_gate.check(best_uncertainty)

    return {
        "seed": seed,
        "amount_paise": state.static_context.amount_paise,
        "decline_code": state.static_context.decline_code.value,
        "tenure_days": state.static_context.tenure_days,
        "elapsed_hours": state.elapsed_hours,
        "agent_action": best_action.value,
        "agent_p_success": best_p,
        "agent_ev": best_value,
        "agent_uncertainty": best_uncertainty,
        "autonomy_cutoff": gate_result.cutoff_uncertainty,
        "autonomy_decision": gate_result.decision.value,
        "rule_based_action": rule_based_action.value,
        "actions_match": best_action == rule_based_action,
    }


def main() -> None:
    env = RevenueRecoveryEnv()
    records = []
    for base_seed in BASE_SEEDS:
        for i in range(N_CASES):
            records.append(first_decision_record(env, base_seed + i))

    matches = [r for r in records if r["actions_match"]]
    held_matches = [r for r in matches if r["autonomy_decision"] == "HOLD_FOR_APPROVAL"]
    all_held = [r for r in records if r["autonomy_decision"] == "HOLD_FOR_APPROVAL"]

    print(f"Total cases searched: {len(records)}")
    print(f"Held for approval overall (any action, matching or not): {len(all_held)} ({len(all_held)/len(records)*100:.1f}%)")
    print(f"Cases where agent's top action == rule_based_dunning's action: {len(matches)}")
    print(f"...of those, held for approval by the autonomy gate: {len(held_matches)}")

    with open("data/uncertainty_gate_case_study_search.json", "w") as f:
        json.dump(
            {
                "n_searched": len(records),
                "n_held_overall": len(all_held),
                "n_action_matches": len(matches),
                "n_held_matches": len(held_matches),
                "held_matches": held_matches,
                "all_action_matches": matches,
            },
            f,
            indent=2,
        )
    print("Wrote data/uncertainty_gate_case_study_search.json")

    if held_matches:
        print("\nExample held match:")
        print(json.dumps(held_matches[0], indent=2))


if __name__ == "__main__":
    main()
