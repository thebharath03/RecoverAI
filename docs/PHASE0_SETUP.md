# Phase 0 Setup — Live Razorpay Webhook

Steps to complete the live round-trip that only you can do (needs your own
Razorpay account and a public tunnel). Despite the name, this file covers
two things: the original Phase 0 webhook-signature setup below, and (at
the bottom) the "Phase 8 live-verification note" - exactly which parts of
the full orchestrator round trip are genuinely live vs. locally replayed.
Read that note before describing any webhook flow as "live" anywhere.

## Known blocker: webhook registration fails - confirmed platform-side on Razorpay's end

`POST /v1/webhooks` returns `400 {"error":{"reason":"input_validation_failed",
"description":"the json request could not be decoded"}}` regardless of
payload. This was first suspected to be a KYC gate (the dashboard's
`Settings -> Webhooks` redirected to a "Complete your Video KYC" screen at
the time), but that has since been ruled out: **KYC was completed, and the
identical error persisted.** Two more root causes were investigated and
also ruled out before landing on the real one:

- **Missing `alert_email` field**: adding it changed the API's error from
  the generic decode failure to a more specific `"Invalid event name/names: 1"`
  - genuine progress, but still not a success.
- **Event name/count**: tested a single-event array (fails with the
  generic decode error again), a two-event array with a known-valid second
  event name (still rejected at index 1), and a two-event array with a
  literal *duplicate* of the first, already-accepted event (still rejected
  at index 1) - ruling out the event name's validity as the cause.
- **Dashboard registration**: attempted directly in the Razorpay dashboard
  (not just the API) after KYC cleared. Razorpay's own UI returned:
  **"We're currently fixing an unexpected issue."** This is Razorpay
  self-reporting a platform-side problem, independent of this project's
  account, payload, KYC status, or event selection - confirming the root
  cause was never anything on this project's side.

**Fallback used instead of live webhook registration:**
`scripts/replay_webhook.py` constructs a realistic Razorpay-shaped
`payment.failed` or `payment_link.paid` payload locally, signs it with
`RAZORPAY_WEBHOOK_SECRET` using the exact same HMAC-SHA256-over-raw-body
scheme Razorpay uses, and POSTs it to the local `/webhooks/razorpay`
endpoint with the resulting `X-Razorpay-Signature` header.

**This replays a locally-constructed payload rather than receiving a live
webhook from Razorpay, because webhook registration is currently broken on
Razorpay's platform (see above) - not an issue in this project's code or
account configuration. Signature verification logic is identical either
way** - `razorpay_integration/webhook_verify.py` verifies the raw bytes
against the header the same way regardless of who sent the request, so this
fallback exercises the real code path Phase 0's exit criterion cares about.
It is **not** a substitute for the "real Payment Link created" half of the
round-trip (that part works fine live - see step 6 below) - only webhook
*delivery* is simulated.

This blocks inbound webhook delivery of every event type, not just
`payment.failed` - `payment_link.paid` (Phase 8's other routed event, see
`api/routes/webhooks.py`) is exactly as replayed, not live, as
`payment.failed` is. Every "webhook" a manual or automated test sends this
project is a replay via this script until Razorpay resolves the platform
issue; only the OUTBOUND payment-link creation Phase 8's orchestrator
makes once a decision is approved is genuinely live (see "Phase 8
live-verification note" below).

Run it with:
```bash
.venv/Scripts/python.exe scripts/replay_webhook.py
.venv/Scripts/python.exe scripts/replay_webhook.py --event payment_link.paid --reference-id <case_id>:<attempt_no>
```

## 1. Get test-mode API keys

1. Log in to the [Razorpay Dashboard](https://dashboard.razorpay.com/).
2. Switch to **Test Mode** (toggle top-left).
3. Settings -> API Keys -> Generate Test Key. Copy the Key ID and Key Secret.

## 2. Configure this project

```bash
cp .env.example .env
# edit .env and paste RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET
```

## 3. Start the API

```bash
pip install -r requirements.txt
uvicorn api.main:app --reload --port 8000
```

## 4. Start an ngrok tunnel

```bash
ngrok http 8000
```

Copy the `https://<random>.ngrok-free.app` URL it prints.

## 5. Register the webhook in the Razorpay dashboard

**This step currently fails - see "Known blocker" above.** Razorpay's own
dashboard returns "We're currently fixing an unexpected issue" when
attempting it, confirming the problem is platform-side, not anything in
this project or account setup. Retry periodically; until it succeeds, use
`scripts/replay_webhook.py` (steps below) instead.

1. Settings -> Webhooks -> Add New Webhook.
2. Webhook URL: `https://<random>.ngrok-free.app/webhooks/razorpay`
3. Active events: at minimum `payment_link.paid`, `payment.failed`.
4. Set a Webhook Secret (any strong random string) — paste the same value
   into `.env` as `RAZORPAY_WEBHOOK_SECRET`. Restart uvicorn after editing `.env`.

## 6. Create a test-mode Payment Link and trigger a webhook

```python
from dotenv import load_dotenv
load_dotenv()
from razorpay_integration.payment_links import create_payment_link

link = create_payment_link(
    amount_paise=100000,  # Rs 1,000
    description="Phase 0 round-trip test",
    customer={"name": "Test Customer", "email": "test@example.com", "contact": "+919876543210"},  # not +919999999999 - Razorpay rejects recurring-digit numbers
)
print(link["short_url"])
```

Open the printed URL and pay with a [Razorpay test card](https://razorpay.com/docs/payments/payments/test-card-upi-details/).

## 7. Confirm the round trip

Watch the uvicorn logs. You should see two JSON log lines:

```
{"event": "webhook_received", "event_type": "payment_link.paid", "payload_id": "...", "signature_valid": true, ...}
```

`signature_valid: true` on a real payload is the Phase 0 exit criterion.

## Phase 8 live-verification note

The Phase 8 orchestrator round trip was verified against the running API
with the following split between replayed and live:

1. `payment.failed` -> `scripts/replay_webhook.py` (**replayed**, per the
   platform-side webhook-registration blocker above).
2. The agent scored candidates and held `DISCOUNTED_PAYMENT_LINK` for
   approval (real model uncertainty exceeded the autonomy cutoff).
3. `scripts/resolve_approval.py --approve` -> a **real, live** test-mode
   Payment Link was created via the Razorpay API
   (`razorpay_integration/payment_links.py`) - this is the one leg of the
   round trip that is never simulated, since it's an outbound call this
   project makes, not an inbound webhook Razorpay has to deliver.
4. `payment_link.paid` -> `scripts/replay_webhook.py --event
   payment_link.paid --reference-id <case_id>:<attempt_no>` (**replayed**
   - nobody actually paid the link).
5. The case resolved `SUCCEEDED`, and `ledger.audit_log.verify_chain()`
   reported a clean 3-event chain.

Do not describe step 4 (or step 1) as a live Razorpay delivery in status
updates, docs, or demo narration - only step 3 is.
