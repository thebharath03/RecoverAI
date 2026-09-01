"""Thin wrapper around Razorpay's test-mode Payment Links API.

Only what Phase 0 needs: create a link. Discount/partial-amount variants are
just different `amount_paise` / `description` inputs to the same call - the
decision of *which* to create belongs to decision/ev.py and policies/, not
here.
"""

import os
import razorpay


def _client() -> razorpay.Client:
    key_id = os.environ["RAZORPAY_KEY_ID"]
    key_secret = os.environ["RAZORPAY_KEY_SECRET"]
    return razorpay.Client(auth=(key_id, key_secret))


def create_payment_link(
    amount_paise: int,
    description: str,
    customer: dict,
    reference_id: str | None = None,
) -> dict:
    """Create a test-mode Payment Link.

    Args:
        amount_paise: integer paise. Never a float.
        description: shown to the customer on the link.
        customer: dict with optional keys name/email/contact.
        reference_id: idempotency-friendly external reference, e.g. event_id.

    Returns:
        {"id": <link id>, "short_url": <link url>}
    """
    if not isinstance(amount_paise, int):
        raise TypeError("amount_paise must be an int (paise) - no floats in the money path")

    client = _client()
    payload = {
        "amount": amount_paise,
        "currency": "INR",
        "description": description,
        "notify": {"sms": False, "email": False},
        "reminder_enable": False,
    }
    if customer:
        # Razorpay rejects an empty {} customer object outright ("incorrect
        # JSON object received - faulty key: customer") - omit the key
        # entirely rather than send a value it will reject.
        payload["customer"] = customer
    if reference_id:
        payload["reference_id"] = reference_id

    link = client.payment_link.create(payload)
    return {"id": link["id"], "short_url": link["short_url"]}
