"""Baseline 2: fixed decline_code -> action mapping for the first attempt,
then a fixed escalation ladder for subsequent attempts. No learning, no
probability estimate - a human-written playbook.
"""

from __future__ import annotations

from typing import Union

from env.simulator import Action, DeclineCode, State, Terminal, permitted_actions

# First-attempt action, chosen by decline reason. BANK_TIMEOUT/OTHER are
# transient technical failures - just retry the same ask. INSUFFICIENT_FUNDS
# and RISK_DECLINED are harder-to-collect segments where a real ops playbook
# would proactively offer an incentive rather than ask for less outright
# (a 10% discount recovers more value than a 50% partial ask ever could,
# even before accounting for the higher conversion a discount also gets).
DECLINE_CODE_ACTION_MAP: dict[DeclineCode, Action] = {
    DeclineCode.BANK_TIMEOUT: Action.FULL_PAYMENT_LINK,
    DeclineCode.INSUFFICIENT_FUNDS: Action.DISCOUNTED_PAYMENT_LINK,
    DeclineCode.RISK_DECLINED: Action.DISCOUNTED_PAYMENT_LINK,
    DeclineCode.OTHER: Action.FULL_PAYMENT_LINK,
}

# Fixed ladder for attempts after the first (index 0 = 2nd attempt, etc.).
# Alternates action identity to avoid same-action repetition decay.
ESCALATION_LADDER = [Action.RECOVERY_NUDGE, Action.DISCOUNTED_PAYMENT_LINK, Action.FULL_PAYMENT_LINK]


class RuleBasedDunningPolicy:
    def select_action(self, state: State) -> Union[Action, Terminal]:
        if not permitted_actions(state):
            return Terminal.STOP

        attempt_index = len(state.history)
        if attempt_index == 0:
            return DECLINE_CODE_ACTION_MAP[state.static_context.decline_code]

        ladder_index = min(attempt_index - 1, len(ESCALATION_LADDER) - 1)
        return ESCALATION_LADDER[ladder_index]
