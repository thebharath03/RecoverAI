"""p_star(state, action) - the true success probability the simulator draws
outcomes from. The oracle (policies/oracle.py) is the only policy allowed to
call this directly; learned_agent.py must go through modeling/predict.py
instead, or the Phase 4 policy comparison stops being fair.

Encodes exactly four dynamic effects, deliberately no more:
  1. Same-action repetition decay
  2. ONE cross-action effect (failed nudge -> raised subsequent link prob)
  3. Time decay as elapsed_hours grows
  4. ONE continuous non-monotonic interaction (nudge effectiveness bump,
     6-12h post-failure, scaled by tenure) - the term that justifies ML
     over a lookup table.

BASE_RATE / DECLINE_CODE_MULTIPLIER / tenure scaling below are simulator
design parameters (how the synthetic world behaves), not measured or
regulatory constants - unlike config/constants.py, changing them does not
require asking first.
"""

import math

from env.simulator import Action, DeclineCode, State

BASE_RATE: dict[Action, float] = {
    Action.FULL_PAYMENT_LINK: 0.32,
    Action.PARTIAL_PAYMENT_LINK: 0.42,
    Action.DISCOUNTED_PAYMENT_LINK: 0.50,
    Action.RECOVERY_NUDGE: 0.18,
}

DECLINE_CODE_MULTIPLIER: dict[DeclineCode, float] = {
    DeclineCode.BANK_TIMEOUT: 1.15,       # transient failure, retry more likely to land
    DeclineCode.INSUFFICIENT_FUNDS: 0.85,
    DeclineCode.RISK_DECLINED: 0.55,
    DeclineCode.OTHER: 1.0,
}

REPEAT_DECAY = 0.65          # effect 1: multiplier per prior failed attempt of the SAME action
CROSS_ACTION_BOOST = 1.12    # effect 2: boost to a link action right after a failed nudge
TIME_DECAY_HALFLIFE_HOURS = 96.0  # effect 3

NUDGE_BUMP_PEAK_HOURS = 9.0  # midpoint of the 6-12h window
NUDGE_BUMP_SIGMA_HOURS = 3.0
NUDGE_BUMP_MAX = 0.6         # effect 4: additive bump magnitude at the peak, before tenure scaling

MIN_P, MAX_P = 0.01, 0.95


def _tenure_baseline_multiplier(tenure_days: int) -> float:
    """Longer-tenure customers trust the merchant more -> modestly higher
    baseline conversion. Smooth logistic in [0.8, 1.2]."""
    x = (tenure_days - 180) / 90
    sigmoid = 1 / (1 + math.exp(-x))
    return 0.8 + 0.4 * sigmoid


def _repeat_decay_multiplier(state: State, action: Action) -> float:
    prior_failures_same_action = sum(
        1 for a in state.history if a.action == action and not a.success
    )
    return REPEAT_DECAY ** prior_failures_same_action


def _cross_action_multiplier(state: State, action: Action) -> float:
    if not state.history:
        return 1.0
    last = state.history[-1]
    if last.action == Action.RECOVERY_NUDGE and not last.success and action != Action.RECOVERY_NUDGE:
        return CROSS_ACTION_BOOST
    return 1.0


def _time_decay_multiplier(elapsed_hours: float) -> float:
    return math.exp(-elapsed_hours / TIME_DECAY_HALFLIFE_HOURS)


def _nudge_bump_multiplier(state: State, action: Action) -> float:
    if action != Action.RECOVERY_NUDGE:
        return 1.0
    elapsed = state.elapsed_hours
    gaussian = math.exp(-((elapsed - NUDGE_BUMP_PEAK_HOURS) ** 2) / (2 * NUDGE_BUMP_SIGMA_HOURS ** 2))
    tenure_scale = min(max(state.static_context.tenure_days / 365, 0.2), 1.8)
    return 1.0 + NUDGE_BUMP_MAX * gaussian * tenure_scale


def p_star(state: State, action: Action) -> float:
    base = BASE_RATE[action]
    decline_mult = DECLINE_CODE_MULTIPLIER[state.static_context.decline_code]
    tenure_mult = _tenure_baseline_multiplier(state.static_context.tenure_days)
    time_mult = _time_decay_multiplier(state.elapsed_hours)
    repeat_mult = _repeat_decay_multiplier(state, action)
    cross_mult = _cross_action_multiplier(state, action)
    nudge_mult = _nudge_bump_multiplier(state, action)

    p = base * decline_mult * tenure_mult * time_mult * repeat_mult * cross_mult * nudge_mult
    return min(max(p, MIN_P), MAX_P)
