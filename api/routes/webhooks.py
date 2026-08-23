"""POST /webhooks/razorpay - Phase 0 endpoint.

Scope (Phase 0 only): verify signature, log the event. No dedup, no
decision logic, no database beyond the structured log line. Those are
later-phase concerns (dedup: Phase 11; decision routing: Phase 8).
"""

import json
import logging
import os
import time

from fastapi import APIRouter, Request, Response

from razorpay_integration.webhook_verify import verify_signature

logger = logging.getLogger("razorpay.webhooks")
router = APIRouter()


@router.post("/webhooks/razorpay")
async def receive_webhook(request: Request) -> Response:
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

    payload = json.loads(raw_body)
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

    return Response(status_code=200, content="ok")
