# Phase 0 Setup — Live Razorpay Webhook

Steps to complete the live round-trip that only you can do (needs your own
Razorpay account and a public tunnel).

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
    customer={"name": "Test Customer", "email": "test@example.com", "contact": "+919999999999"},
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
