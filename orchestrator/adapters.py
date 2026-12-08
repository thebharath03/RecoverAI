"""ExecutionAdapter - the dual-track abstraction called out in
tests/test_audit_ledger.py as "explicitly Phase 8's job".

Track A (RazorpayExecutionAdapter) and Track B (SimulatedExecutionAdapter)
both run through the SAME scoring/gate pipeline (orchestrator/loop.py) -
only what "executing the chosen action" means differs:

  Track B: env.step() draws an outcome immediately, synchronously, from
  the modeled ground truth - success is known the instant execute()
  returns.

  Track A: creating a real Payment Link does NOT tell you whether the
  customer pays. That answer arrives later, asynchronously, as a
  `payment_link.paid` webhook (or never, if it expires within the
  MIN_RETRY_GAP_HOURS window). execute() can only append the ATTEMPT to
  state.history - with success=False as a placeholder - so the gates'
  retry-gap/max-attempts bookkeeping stays correct. The real success gets
  folded in later via resolve_external_success() once a webhook confirms
  it; until then the case stays open and unresolved. See
  orchestrator/loop.py for how the two return shapes are consumed
  identically by the ledger-writing step.

RECOVERY_NUDGE has no real send channel wired up yet on Track A (Razorpay
Payment Links' own SMS/email notify is deliberately left off - see
razorpay_integration/payment_links.py - and no separate messaging
integration exists). RazorpayExecutionAdapter logs it as a no-op send
rather than pretending a channel exists; this is a stated scope limit, not
a bug, and does not affect Track B, which always has a modeled outcome for
every action.
"""

from __future__ import annotations

import logging
import random
from dataclasses import dataclass
from typing import Optional, Protocol

from env.simulator import Action, RevenueRecoveryEnv, State
from decision.ev import actual_amount_requested
import razorpay
import requests

from razorpay_integration.payment_links import RazorpayAPIError, create_payment_link, describe_api_error

logger = logging.getLogger("orchestrator.adapters")


@dataclass(frozen=True)
class ExecutionOutcome:
    """What executing one action produced, in a shape both tracks share.

    new_state: state after recording the attempt (success known for Track
        B, a success=False placeholder for Track A pending confirmation).
    execution_result: goes straight into the ledger's DecisionEvent.
    resolved / resolution: whether the CASE (not just this attempt) is now
        closed. Track B can resolve immediately (success, or attempts
        exhausted). Track A only resolves immediately on exhaustion - a
        success resolution comes later from resolve_external_success().
    """

    new_state: State
    execution_result: dict
    resolved: bool
    resolution: Optional[str]  # "SUCCEEDED" | "EXHAUSTED" | None (still open)


class ExecutionAdapter(Protocol):
    def execute(
        self, state: State, action: Action, *, case_id: str, customer: Optional[dict] = None
    ) -> ExecutionOutcome: ...


class SimulatedExecutionAdapter:
    """Track B. Wraps RevenueRecoveryEnv.step() - the same environment
    every policy (agent, baselines, oracle) is evaluated against, so a
    decision made through this adapter is directly comparable to
    eval/run_evaluation.py's headline metric."""

    def __init__(self, env: Optional[RevenueRecoveryEnv] = None, rng: Optional[random.Random] = None):
        self.env = env or RevenueRecoveryEnv()
        self.rng = rng or random.Random()

    def execute(
        self, state: State, action: Action, *, case_id: str, customer: Optional[dict] = None
    ) -> ExecutionOutcome:
        new_state, outcome, done = self.env.step(state, action, rng=self.rng)

        execution_result = {
            "executed": True,
            "success": outcome.success,
            "p_true": outcome.p_true,
            "p_realized": outcome.p_realized,
        }

        resolution = None
        if outcome.success:
            resolution = "SUCCEEDED"
        elif new_state.is_terminal():
            resolution = "EXHAUSTED"

        return ExecutionOutcome(
            new_state=new_state,
            execution_result=execution_result,
            resolved=resolution is not None,
            resolution=resolution,
        )


class RazorpayExecutionAdapter:
    """Track A. Creates a real test-mode Payment Link for the three link
    actions; RECOVERY_NUDGE is a logged no-op (see module docstring).

    Success is never known synchronously here - see module docstring.
    """

    def execute(
        self, state: State, action: Action, *, case_id: str, customer: Optional[dict] = None
    ) -> ExecutionOutcome:
        attempt_no = len(state.history)
        amount_paise = actual_amount_requested(state, action)

        if action == Action.RECOVERY_NUDGE:
            logger.info(
                "RECOVERY_NUDGE for case_id=%s attempt=%d: no send channel wired up "
                "on Track A yet - logged as a no-op, not sent.",
                case_id,
                attempt_no,
            )
            execution_result = {"executed": True, "pending_outcome": True, "channel": "none (logged only)"}
        else:
            # case_id embedded directly (not hashed) so the payment_link.paid
            # webhook can recover it from the reference_id Razorpay echoes
            # back on the payment_link entity - see
            # api/routes/webhooks.py:_case_id_from_reference_id(). Suffixed
            # with attempt_no because Razorpay requires reference_id unique
            # per link, and one case creates up to MAX_ATTEMPTS links. This
            # same determinism is what makes create_payment_link() properly
            # idempotent on retry (Phase 11) - see
            # razorpay_integration/payment_links.py's module docstring. An
            # earlier hash-based idempotency-key helper was dropped: this
            # readable, reference_id-derived scheme already serves as the
            # idempotency key, so a second one would have been dead code.
            reference_id = f"{case_id}:{attempt_no}"
            try:
                link = create_payment_link(
                    amount_paise=amount_paise,
                    description=f"Payment retry ({action.value}) - attempt {attempt_no + 1}",
                    customer=customer or {},
                    reference_id=reference_id,
                )
            except (
                razorpay.errors.BadRequestError,
                razorpay.errors.GatewayError,
                razorpay.errors.ServerError,
                requests.exceptions.RequestException,
            ) as error:
                # One readable error type for callers (the approvals route
                # turns it into HTTP 502). Nothing was recorded yet, so the
                # approval can safely be retried; reference_id keeps a retry
                # idempotent even if Razorpay did create the link.
                raise RazorpayAPIError(describe_api_error(error)) from error
            execution_result = {
                "executed": True,
                "pending_outcome": True,
                "payment_link_id": link["id"],
                "payment_link_url": link["short_url"],
                "amount_paise": amount_paise,
            }

        # Optimistic placeholder: an attempt was made, gates need it on the
        # history for retry-gap/max-attempts bookkeeping. The real outcome
        # is unknown until a webhook confirms it - see
        # orchestrator/loop.py:resolve_external_success().
        new_state = state.append(action, success=False)

        resolution = "EXHAUSTED" if new_state.is_terminal() else None
        return ExecutionOutcome(
            new_state=new_state,
            execution_result=execution_result,
            resolved=resolution is not None,
            resolution=resolution,
        )
