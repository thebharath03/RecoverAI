"""Baseline 1: retry the same fixed action every time, regardless of
context, until the regulatory cap or a success ends the case. The naive
floor the other policies should clearly beat.
"""

from __future__ import annotations

from typing import Union

from env.simulator import Action, State, Terminal, permitted_actions


class StaticRetryPolicy:
    def __init__(self, action: Action = Action.FULL_PAYMENT_LINK):
        self._action = action

    def select_action(self, state: State) -> Union[Action, Terminal]:
        if not permitted_actions(state):
            return Terminal.STOP
        return self._action
