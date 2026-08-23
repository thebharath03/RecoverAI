"""DP-optimal oracle via backward induction - NOT greedy.

Uses TRUE p_star. This is the only policy allowed to import env.ground_truth
directly; policies/learned_agent.py must go through modeling/predict.py
instead, or the Phase 4 policy comparison stops being fair.

Simplification vs the original pseudocode: State already carries attempt
count via len(state.history) and the case clock via elapsed_hours, so
state.is_terminal() subsumes the separate `remaining_attempts == 0` check -
no extra recursion parameter is needed.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Union

from decision.ev import ev
from env.ground_truth import p_star
from env.simulator import Action, State, Terminal, permitted_actions


@lru_cache(maxsize=None)
def oracle_value(state: State) -> float:
    """Expected value of behaving optimally from this state onward, under
    TRUE dynamics. With MAX_ATTEMPTS=4 and 4 actions this is at most a few
    hundred memoized calls per case (4^4 branches without memoization,
    far fewer with it - fail_states from different first actions can
    still repeat, e.g. two different first actions both continuing greedily
    have independent fail paths, so memoization mainly saves against the
    recursive within-path recomputation across the choice loop below)."""
    if state.is_terminal():
        return 0.0

    best = float("-inf")
    for action in permitted_actions(state):
        best = max(best, _action_value(state, action))
    return best


def _action_value(state: State, action: Action) -> float:
    p = p_star(state, action)
    immediate_ev = ev(state, action, p)
    # immediate_ev already includes p * (R - ContingentCost); we only need
    # to add the continuation value on the (1-p) failure branch.
    fail_state = state.append(action, success=False)
    continuation = (1 - p) * oracle_value(fail_state)
    return immediate_ev + continuation


def oracle_select_action(state: State) -> Union[Action, Terminal]:
    candidates = permitted_actions(state)
    if not candidates:
        return Terminal.STOP

    best_action, best_value = None, float("-inf")
    for action in candidates:
        value = _action_value(state, action)
        if value > best_value:
            best_value, best_action = value, action

    # Soft-stop: even the oracle, with true probabilities, won't fire an
    # action whose value is negative.
    if best_value <= 0:
        return Terminal.STOP
    return best_action


class OraclePolicy:
    def select_action(self, state: State) -> Union[Action, Terminal]:
        return oracle_select_action(state)
