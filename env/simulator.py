"""RevenueRecoveryEnv - the one environment every policy (agent, baselines,
oracle) runs through, so comparisons are fair by construction.

State is immutable; step() and State.append() both advance the case clock by
exactly MIN_RETRY_GAP_HOURS per attempt (not jittered) so the oracle's
backward-induction recursion over State.append() reasons about exactly the
same dynamics the stochastic env produces.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import random

from config.constants import MAX_ATTEMPTS, MIN_RETRY_GAP_HOURS, WINDOW_HOURS


class DeclineCode(str, Enum):
    INSUFFICIENT_FUNDS = "INSUFFICIENT_FUNDS"
    BANK_TIMEOUT = "BANK_TIMEOUT"
    RISK_DECLINED = "RISK_DECLINED"
    OTHER = "OTHER"


class Action(str, Enum):
    FULL_PAYMENT_LINK = "FULL_PAYMENT_LINK"
    PARTIAL_PAYMENT_LINK = "PARTIAL_PAYMENT_LINK"
    DISCOUNTED_PAYMENT_LINK = "DISCOUNTED_PAYMENT_LINK"
    RECOVERY_NUDGE = "RECOVERY_NUDGE"


class Terminal(str, Enum):
    STOP = "STOP"
    ESCALATE = "ESCALATE"


INTERVENTIONS: tuple[Action, ...] = (
    Action.FULL_PAYMENT_LINK,
    Action.PARTIAL_PAYMENT_LINK,
    Action.DISCOUNTED_PAYMENT_LINK,
    Action.RECOVERY_NUDGE,
)


@dataclass(frozen=True)
class StaticContext:
    amount_paise: int
    decline_code: DeclineCode
    tenure_days: int


@dataclass(frozen=True)
class AttemptRecord:
    action: Action
    success: bool
    elapsed_hours_at_attempt: float


@dataclass(frozen=True)
class State:
    static_context: StaticContext
    history: tuple[AttemptRecord, ...]
    elapsed_hours: float
    version: int = 0

    def is_terminal(self) -> bool:
        """True once no further intervention is permitted by the regulatory
        caps. Does not consider success - success ends a rollout externally,
        it isn't a property of the state itself."""
        return len(self.history) >= MAX_ATTEMPTS or self.elapsed_hours >= WINDOW_HOURS

    def append(self, action: Action, success: bool) -> "State":
        """Deterministic state transition (gap = MIN_RETRY_GAP_HOURS exactly).

        Used by the DP oracle (policies/oracle.py) to recurse over TRUE
        dynamics. env.step() below produces the same transition for the
        realized outcome, so oracle and simulator never diverge on timing.
        """
        new_history = self.history + (
            AttemptRecord(action=action, success=success, elapsed_hours_at_attempt=self.elapsed_hours),
        )
        return State(
            static_context=self.static_context,
            history=new_history,
            elapsed_hours=self.elapsed_hours + MIN_RETRY_GAP_HOURS,
            version=self.version + 1,
        )

    def key(self) -> tuple:
        """Hashable key for oracle memoization."""
        return (self.static_context, self.history, self.elapsed_hours)


@dataclass(frozen=True)
class Outcome:
    success: bool
    p_true: float
    p_realized: float


def permitted_actions(state: State) -> tuple[Action, ...]:
    """The 4 interventions if the case is still open, else none.

    Terminal actions (STOP/ESCALATE) are chosen by a Policy directly and are
    not routed through env.step() - they end a rollout without a simulated
    outcome.
    """
    if state.is_terminal():
        return ()
    return INTERVENTIONS


@dataclass
class GenerationConfig:
    """Controls the distribution reset() draws static context from.

    Reused unmodified by env/generate_dataset.py so train and test rollouts
    both go through this same reset() - only the config passed in differs.
    """

    amount_paise_min: int = 50_000       # Rs 500
    amount_paise_max: int = 500_000      # Rs 5,000
    decline_code_weights: dict[DeclineCode, float] = field(
        default_factory=lambda: {
            DeclineCode.INSUFFICIENT_FUNDS: 0.40,
            DeclineCode.BANK_TIMEOUT: 0.25,
            DeclineCode.RISK_DECLINED: 0.15,
            DeclineCode.OTHER: 0.20,
        }
    )
    tenure_days_min: int = 30
    tenure_days_max: int = 1800
    # Detection/processing lag before the first intervention is chosen.
    # Sampled so a first RECOVERY_NUDGE sometimes lands in the 6-12h window
    # where ground_truth's non-monotonic bump peaks - see ground_truth.py.
    initial_elapsed_hours_min: float = 0.0
    initial_elapsed_hours_max: float = 20.0


DEFAULT_CONFIG = GenerationConfig()


class RevenueRecoveryEnv:
    MAX_ATTEMPTS = MAX_ATTEMPTS
    MIN_RETRY_GAP_HOURS = MIN_RETRY_GAP_HOURS
    WINDOW_HOURS = WINDOW_HOURS
    K = 20  # Beta noise concentration - specified directly by the phase plan

    def reset(self, seed: int | None = None, config: GenerationConfig | None = None) -> State:
        cfg = config or DEFAULT_CONFIG
        rng = random.Random(seed)

        amount_paise = rng.randint(cfg.amount_paise_min, cfg.amount_paise_max)
        codes = list(cfg.decline_code_weights.keys())
        weights = list(cfg.decline_code_weights.values())
        decline_code = rng.choices(codes, weights=weights, k=1)[0]
        tenure_days = rng.randint(cfg.tenure_days_min, cfg.tenure_days_max)
        initial_elapsed = rng.uniform(cfg.initial_elapsed_hours_min, cfg.initial_elapsed_hours_max)

        return State(
            static_context=StaticContext(
                amount_paise=amount_paise,
                decline_code=decline_code,
                tenure_days=tenure_days,
            ),
            history=(),
            elapsed_hours=initial_elapsed,
            version=0,
        )

    def step(self, state: State, action: Action, rng: random.Random | None = None) -> tuple[State, Outcome, bool]:
        if action not in permitted_actions(state):
            raise ValueError(f"{action} is not permitted in state with history={state.history}")

        from env import ground_truth  # lazy import: ground_truth imports State/Action from here

        rng = rng or random.Random()

        p_true = ground_truth.p_star(state, action)

        k = self.K
        alpha, beta_param = p_true * k, (1 - p_true) * k
        p_realized = rng.betavariate(alpha, beta_param)
        success = rng.random() < p_realized

        new_state = state.append(action, success)
        done = success or new_state.is_terminal()

        outcome = Outcome(success=success, p_true=p_true, p_realized=p_realized)
        return new_state, outcome, done
