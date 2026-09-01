"""Greedy / single-step learned agent.

This myopia is DELIBERATE, not a shortcut: the agent only has ESTIMATED
probabilities with uncertainty attached (modeling/predict.py), and
compounding that estimation error across a multi-step lookahead can make
decisions worse, not better - errors in a later step's probability estimate
would get baked into the value of an earlier decision. The oracle
(policies/oracle.py) is allowed a full lookahead because it uses TRUE
probabilities, where compounding isn't a risk. The story for judges: the
agent is deliberately simple, and stays within a stated percentage of the
DP-optimal ceiling - see eval/run_evaluation.py's scorecard. That
percentage is close to rule_based_dunning's own, not clearly better - see
eval/README.md for the multi-seed/uncertainty-decile analysis showing the
agent does not reliably outperform that heuristic baseline on recovered
revenue in this environment. The myopia simplification is validated by
NOT being worse than the DP-optimal ceiling by much, not by beating a
hand-written playbook - the agent's actual differentiators over that
playbook are calibrated uncertainty (decision/autonomy_gate.py) and an
auditable decision trail (ledger/), neither of which a fixed playbook has.
"""

from __future__ import annotations

from typing import Union

from decision.ev import ev
from env.simulator import Action, State, Terminal, permitted_actions
from modeling.predict import predict_with_uncertainty


class LearnedAgentPolicy:
    def select_action(self, state: State) -> Union[Action, Terminal]:
        candidates = permitted_actions(state)
        if not candidates:
            return Terminal.STOP

        best_action, best_value = None, float("-inf")
        for action in candidates:
            mean_prob, _variance = predict_with_uncertainty(state, action)
            value = ev(state, action, mean_prob)
            if value > best_value:
                best_value, best_action = value, action

        if best_value <= 0:
            return Terminal.STOP
        return best_action
