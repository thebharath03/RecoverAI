"""POST /webhooks/razorpay - decision routing (Phase 8).

Phase 0 only verified the signature and logged the event. This phase wires
the two events the decision loop cares about into
orchestrator/loop.py:

  payment.failed     -> load-or-create the case, run one decision step
                        (orchestrator/loop.run_step) through Track A's
                        RazorpayExecutionAdapter.
  payment_link.paid  -> a customer paid a link this agent created earlier;
                        resolve that case as SUCCEEDED
                        (orchestrator/loop.resolve_external_success).

Every other event type (payment_link.expired, refunds, ...) is still just
logged, same as Phase 0 - only these two are wired into the decision loop
for now.

Phase 11 adds redelivery dedup (razorpay_integration/webhook_dedup.py) -
every event, regardless of type, is claimed by a hash of its raw body
before dispatch; a redelivery of the same event is acked 200 without
being routed a second time.

Scope note: tenure_days isn't available from a bare payment.failed payload
without an extra Razorpay customer-fetch call, so Track A uses a fixed
placeholder (DEFAULT_TENURE_DAYS below). This doesn't undermine the
project's decision-quality claim - Track A exists to validate the live
webhook/execution wiring, not decision quality; that comparison is Track
B's job, run entirely inside env/, against the same ground truth for every
policy. See README.
"""

import json
import logging
import os
import time

from fastapi import APIRouter, Depends, Request, Response

from api.db import LEDGER_DB_PATH, ORCHESTRATOR_DB_PATH
from env.simulator import DeclineCode, State, StaticContext
from ledger import audit_log
from orchestrator import approvals, case_store, loop
from orchestrator.adapters import ExecutionAdapter, RazorpayExecutionAdapter
from razorpay_integration import webhook_dedup
from razorpay_integration.decline_mapping import map_decline_code
from razorpay_integration.webhook_verify import verify_signature

logger = logging.getLogger("razorpay.webhooks")
router = APIRouter()

DEFAULT_TENURE_DAYS = 365  # see module docstring's scope note


def get_execution_adapter() -> ExecutionAdapter:
    return RazorpayExecutionAdapter()


def _case_id_from_reference_id(reference_id: str | None) -> str | None:
    """Inverse of RazorpayExecutionAdapter's f"{case_id}:{attempt_no}"
    reference_id (orchestrator/adapters.py). rsplit, not split, because a
    real Razorpay payment id (case_id) never contains ':' itself, but this
    keeps the parse robust either way."""
    if not reference_id or ":" not in reference_id:
        return None
    return reference_id.rsplit(":", 1)[0]


def _handle_payment_failed(payload: dict, adapter: ExecutionAdapter) -> None:
    entity = payload.get("payload", {}).get("payment", {}).get("entity", {})
    case_id = entity.get("id")
    amount_paise = entity.get("amount")
    if not case_id or amount_paise is None:
        logger.warning(json.dumps({"event": "payment_failed_missing_fields", "payload_id": case_id}))
        return

    decline_code = map_decline_code(entity.get("error_reason"))
    customer = {k: v for k, v in {"email": entity.get("email"), "contact": entity.get("contact")}.items() if v}

    def new_state() -> State:
        return State(
            static_context=StaticContext(
                amount_paise=amount_paise, decline_code=decline_code, tenure_days=DEFAULT_TENURE_DAYS
            ),
            history=(),
            elapsed_hours=0.0,
            version=0,
        )

    ledger_conn = audit_log.connect(LEDGER_DB_PATH)
    case_conn = case_store.connect(ORCHESTRATOR_DB_PATH)
    approval_conn = approvals.connect(ORCHESTRATOR_DB_PATH)

    case = case_store.get_or_create_case(
        case_conn, case_id, track="A", new_state_factory=new_state, customer=customer or None
    )
    if case.resolved:
        logger.info(json.dumps({"event": "case_already_resolved", "case_id": case_id, "resolution": case.resolution}))
        return

    result = loop.run_step(ledger_conn, case_conn, approval_conn, case_id, case.state, adapter, customer=case.customer)
    logger.info(
        json.dumps(
            {
                "event": "decision_step",
                "case_id": case_id,
                "chosen_action": result.chosen.value,
                "executed": result.executed,
                "resolved": result.resolved,
                "resolution": result.resolution,
                "approval_id": result.approval_id,
            }
        )
    )


def _handle_payment_link_paid(payload: dict) -> None:
    entity = payload.get("payload", {}).get("payment_link", {}).get("entity", {})
    case_id = _case_id_from_reference_id(entity.get("reference_id"))
    if case_id is None:
        logger.warning(
            json.dumps({"event": "payment_link_paid_unresolvable_case", "payment_link_id": entity.get("id")})
        )
        return

    ledger_conn = audit_log.connect(LEDGER_DB_PATH)
    case_conn = case_store.connect(ORCHESTRATOR_DB_PATH)
    loop.resolve_external_success(ledger_conn, case_conn, case_id)
    logger.info(json.dumps({"event": "case_resolved_succeeded", "case_id": case_id}))


@router.post("/webhooks/razorpay")
async def receive_webhook(
    request: Request, adapter: ExecutionAdapter = Depends(get_execution_adapter)
) -> Response:
    raw_body = await request.body()
    signature = request.headers.get("X-Razorpay-Signature")
    webhook_secret = os.environ.get("RAZORPAY_WEBHOOK_SECRET", "")

    signature_valid = verify_signature(raw_body, signature, webhook_secret)

    if not signature_valid:
        logger.warning(
            json.dumps(
                {
                    "event": "webhook_rejected",
                    "reason": "invalid_signature",
                    "timestamp": time.time(),
                }
            )
        )
        # Reject BEFORE parsing the body - an unverified payload is not
        # trusted enough to even deserialize into application logic.
        return Response(status_code=400, content="invalid signature")

    try:
        payload = json.loads(raw_body)
    except json.JSONDecodeError:
        # A valid signature only proves the secret matches - it says
        # nothing about whether the signed bytes are well-formed JSON.
        logger.warning(json.dumps({"event": "webhook_rejected", "reason": "malformed_json", "timestamp": time.time()}))
        return Response(status_code=400, content="malformed JSON body")

    event_type = payload.get("event", "unknown")
    payload_id = (
        payload.get("payload", {})
        .get("payment_link", {})
        .get("entity", {})
        .get("id")
        or payload.get("payload", {}).get("payment", {}).get("entity", {}).get("id")
        or "unknown"
    )

    logger.info(
        json.dumps(
            {
                "event": "webhook_received",
                "event_type": event_type,
                "payload_id": payload_id,
                "signature_valid": signature_valid,
                "timestamp": time.time(),
            }
        )
    )

    dedup_conn = webhook_dedup.connect(ORCHESTRATOR_DB_PATH)
    key = webhook_dedup.dedup_key(raw_body)
    if not webhook_dedup.claim(dedup_conn, key, event_type):
        # A redelivery of an event we already routed - ack it as successful
        # (Razorpay should stop retrying) without re-running the decision
        # loop a second time. See razorpay_integration/webhook_dedup.py.
        logger.info(
            json.dumps({"event": "webhook_duplicate_ignored", "event_type": event_type, "payload_id": payload_id})
        )
        return Response(status_code=200, content="ok (duplicate, already processed)")

    try:
        if event_type == "payment.failed":
            _handle_payment_failed(payload, adapter)
        elif event_type == "payment_link.paid":
            _handle_payment_link_paid(payload)
    except Exception:
        # Reverse the claim - Razorpay retries on a 5xx, and that retry
        # must be treated as new, not swallowed as a "duplicate" of an
        # attempt that never actually succeeded. Re-raise so FastAPI's
        # default handling returns 500, the signal that triggers the retry.
        webhook_dedup.unclaim(dedup_conn, key)
        raise

    return Response(status_code=200, content="ok")
