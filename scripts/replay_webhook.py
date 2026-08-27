"""Phase 0 fallback: replay a locally-constructed Razorpay webhook payload.

This replays a locally-constructed payload rather than receiving a live
webhook from Razorpay, because webhook registration was blocked by
incomplete account KYC (POST /v1/webhooks returns 400 "the json request
could not be decoded" from three independent HTTP stacks - SDK, requests,
and raw http.client - while other create endpoints like payment_links work
fine on the same key; the dashboard's Settings -> Webhooks also redirects
to a Video KYC gate). Signature verification logic is identical either way:
this script computes the real HMAC-SHA256 over the raw JSON body using
RAZORPAY_WEBHOOK_SECRET, exactly as Razorpay would, and the receiving
endpoint (api/routes/webhooks.py) cannot tell the difference between this
and a real delivery.

Usage:
    python scripts/replay_webhook.py
    python scripts/replay_webhook.py --url http://localhost:8000/webhooks/razorpay --event payment.failed
"""

import argparse
import hashlib
import hmac
import json
import os
import time

import requests
from dotenv import load_dotenv


def build_payload(event: str) -> dict:
    now = int(time.time())
    payment_entity = {
        "id": "pay_RpLReplay0000001",
        "entity": "payment",
        "amount": 500000,
        "currency": "INR",
        "status": "failed" if event == "payment.failed" else "captured",
        "order_id": None,
        "invoice_id": None,
        "international": False,
        "method": "card",
        "amount_refunded": 0,
        "refund_status": None,
        "captured": event != "payment.failed",
        "description": "Revenue Recovery Agent - Phase 0 replay",
        "card_id": "card_RpLReplayCard001",
        "bank": None,
        "wallet": None,
        "vpa": None,
        "email": "test.customer@example.com",
        "contact": "+919999999999",
        "notes": [],
        "fee": None,
        "tax": None,
        "error_code": "BAD_REQUEST_ERROR" if event == "payment.failed" else None,
        "error_description": (
            "Payment failed due to insufficient funds in the customer account."
            if event == "payment.failed"
            else None
        ),
        "error_source": "customer" if event == "payment.failed" else None,
        "error_step": "payment_authorization" if event == "payment.failed" else None,
        "error_reason": "insufficient_funds" if event == "payment.failed" else None,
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
    load_dotenv()

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8000/webhooks/razorpay")
    parser.add_argument("--event", default="payment.failed", choices=["payment.failed", "payment_link.paid"])
    parser.add_argument("--bad-signature", action="store_true", help="send a wrong signature, to test rejection")
    args = parser.parse_args()

    webhook_secret = os.environ.get("RAZORPAY_WEBHOOK_SECRET", "")
    if not webhook_secret:
        raise SystemExit("RAZORPAY_WEBHOOK_SECRET not set in .env")

    payload = build_payload(args.event)
    # sort_keys=True so the raw bytes are deterministic across runs.
    raw_body = json.dumps(payload, sort_keys=True).encode("utf-8")

    signature = sign(raw_body, webhook_secret)
    if args.bad_signature:
        signature = "0" * len(signature)

    print("--- replaying locally-constructed webhook (not a live Razorpay delivery) ---")
    print("event:", args.event)
    print("target:", args.url)
    print("signature:", signature)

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
