"""Phase 0 fallback: replay a locally-constructed Razorpay webhook payload.

This replays a locally-constructed payload rather than receiving a live
webhook from Razorpay, because webhook registration currently fails on
Razorpay's own platform - confirmed via their dashboard's own error
("We're currently fixing an unexpected issue") after KYC, payload shape
(missing alert_email), and event name/count were each investigated and
ruled out in turn. See docs/PHASE0_SETUP.md's "Known blocker" section for
the full investigation. Signature verification logic is identical either
way: this script computes the real HMAC-SHA256 over the raw JSON body
using RAZORPAY_WEBHOOK_SECRET, exactly as Razorpay would, and the
receiving endpoint (api/routes/webhooks.py) cannot tell the difference
between this and a real delivery.

The block is on INBOUND webhook delivery of any event type - it is not
specific to payment.failed. So --event payment_link.paid below is exactly
as "replayed, not live" as payment.failed is; the ONLY genuinely live leg
of a Track A round trip is the OUTBOUND payment-link creation Phase 8's
orchestrator makes once a decision is approved (razorpay_integration/
payment_links.py) - see docs/PHASE0_SETUP.md for the precise boundary.

Usage:
    python scripts/replay_webhook.py
    python scripts/replay_webhook.py --url http://localhost:8000/webhooks/razorpay --event payment.failed
    python scripts/replay_webhook.py --event payment_link.paid --reference-id pay_RpLReplay0000001:0
"""

import argparse
import hashlib
import hmac
import json
import os
import time
from pathlib import Path

import requests
from dotenv import load_dotenv


def build_payload(event: str, reference_id: str | None = None, case_id: str | None = None) -> dict:
    now = int(time.time())
    # Unique by default: once approved, Phase 8's orchestrator creates a
    # REAL payment link against this case_id with reference_id
    # "{case_id}:{attempt_no}" (orchestrator/adapters.py) - Razorpay
    # enforces reference_id uniqueness account-wide, so replaying the same
    # hardcoded case_id twice against the live API fails the second time
    # with "payment link ... already exists", not because anything broke.
    case_id = case_id or f"pay_RpLReplay{now}"

    if event == "payment_link.paid":
        # Real shape: payload.payment_link.entity, not payload.payment.entity
        # - api/routes/webhooks.py:_handle_payment_link_paid() reads
        # reference_id from here to recover the case_id an earlier
        # payment.failed decision created (orchestrator/adapters.py embeds
        # it as "{case_id}:{attempt_no}").
        if reference_id is None:
            raise SystemExit("--reference-id is required for --event payment_link.paid (no case to close out otherwise)")
        payment_link_entity = {
            "id": "plink_ReplayLink0000001",
            "entity": "payment_link",
            "reference_id": reference_id,
            "status": "paid",
            "amount": 500000,
            "amount_paid": 500000,
            "currency": "INR",
            "created_at": now,
        }
        return {
            "entity": "event",
            "account_id": "acc_ReplayAccount001",
            "event": event,
            "contains": ["payment_link"],
            "payload": {"payment_link": {"entity": payment_link_entity}},
            "created_at": now,
        }

    payment_entity = {
        "id": case_id,
        "entity": "payment",
        "amount": 500000,
        "currency": "INR",
        "status": "failed",
        "order_id": None,
        "invoice_id": None,
        "international": False,
        "method": "card",
        "amount_refunded": 0,
        "refund_status": None,
        "captured": False,
        "description": "Revenue Recovery Agent - Phase 0 replay",
        "card_id": "card_RpLReplayCard001",
        "bank": None,
        "wallet": None,
        "vpa": None,
        "email": "test.customer@example.com",
        # Not +919999999999 - Razorpay's create-payment-link validation
        # rejects recurring-digit numbers even in test mode, and this
        # fixture's contact is fed to a real create_payment_link call once
        # a HOLD_FOR_APPROVAL decision is approved (orchestrator/adapters.py).
        "contact": "+919876543210",
        "notes": [],
        "fee": None,
        "tax": None,
        "error_code": "BAD_REQUEST_ERROR",
        "error_description": "Payment failed due to insufficient funds in the customer account.",
        "error_source": "customer",
        "error_step": "payment_authorization",
        "error_reason": "insufficient_funds",
        "created_at": now,
    }

    return {
        "entity": "event",
        "account_id": "acc_ReplayAccount001",
        "event": event,
        "contains": ["payment"],
        "payload": {"payment": {"entity": payment_entity}},
        "created_at": now,
    }


def sign(raw_body: bytes, webhook_secret: str) -> str:
    return hmac.new(
        key=webhook_secret.encode("utf-8"),
        msg=raw_body,
        digestmod=hashlib.sha256,
    ).hexdigest()


def main() -> None:
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8000/webhooks/razorpay")
    parser.add_argument("--event", default="payment.failed", choices=["payment.failed", "payment_link.paid"])
    parser.add_argument(
        "--reference-id",
        default=None,
        help="payment_link.paid only, required: '{case_id}:{attempt_no}' from the payment.failed run you're closing out",
    )
    parser.add_argument(
        "--case-id",
        default=None,
        help="payment.failed only: id to use as both case_id and the payment entity id "
        "(default: a fresh pay_RpLReplay<timestamp> each run, so repeated live runs don't "
        "collide on Razorpay's account-wide reference_id uniqueness - see build_payload())",
    )
    parser.add_argument("--bad-signature", action="store_true", help="send a wrong signature, to test rejection")
    args = parser.parse_args()

    webhook_secret = os.environ.get("RAZORPAY_WEBHOOK_SECRET", "")
    if not webhook_secret:
        raise SystemExit("RAZORPAY_WEBHOOK_SECRET not set in .env")

    payload = build_payload(args.event, reference_id=args.reference_id, case_id=args.case_id)
    # sort_keys=True so the raw bytes are deterministic across runs.
    raw_body = json.dumps(payload, sort_keys=True).encode("utf-8")

    signature = sign(raw_body, webhook_secret)
    if args.bad_signature:
        signature = "0" * len(signature)

    print("--- replaying locally-constructed webhook (not a live Razorpay delivery) ---")
    print("event:", args.event)
    print("target:", args.url)
    print("signature:", signature)
    if args.event == "payment.failed":
        case_id = payload["payload"]["payment"]["entity"]["id"]
        print(f"case_id: {case_id}  (use as --reference-id {case_id}:0 to later close this case out)")

    resp = requests.post(
        args.url,
        data=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-Razorpay-Signature": signature,
        },
    )

    print("--- response ---")
    print("status:", resp.status_code)
    print("body:", resp.text)


if __name__ == "__main__":
    main()
