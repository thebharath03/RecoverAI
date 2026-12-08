"""Thin wrapper around Razorpay's test-mode Payment Links API.

Create a link, idempotently when reference_id is given. Discount/partial-
amount variants are just different `amount_paise` / `description` inputs
to the same call - the decision of *which* to create belongs to
decision/ev.py and policies/, not here.

IDEMPOTENCY (Phase 11): reference_id is enforced unique account-wide by
Razorpay itself (confirmed empirically - a repeat create with the same
reference_id 400s with "payment link with given reference_id: ... already
exists"). orchestrator/adapters.py's RazorpayExecutionAdapter derives
reference_id deterministically from (case_id, attempt_no), so a retried
create_payment_link call for the SAME attempt - e.g. our process crashed
between creating the link and recording it in the ledger, and
orchestrator/loop.run_step() gets re-driven on the same stale state - hits
that exact collision. Rather than let it surface as an unhandled 400,
this looks the existing link up by reference_id (confirmed working via
client.payment_link.all({"reference_id": ...})) and returns it, so a
retry is a no-op that converges on the same resource instead of a crash
or a duplicate charge target.
"""

import os

import razorpay


class RazorpayConfigError(RuntimeError):
    """Razorpay API keys are missing or still the .env.example placeholders.

    Deliberately NOT a KeyError: the old os.environ["RAZORPAY_KEY_ID"]
    lookup raised a bare KeyError, which api/routes/approvals.py's
    `except KeyError` misreported as "404 no approval with id N" whenever
    an approval was resolved without keys configured.
    """


class RazorpayAPIError(RuntimeError):
    """Razorpay (or the network path to it) failed while executing an action:
    rate limit, 4xx/5xx, gateway error, timeout. The message is written to be
    shown to a person (api/routes/approvals.py maps it to HTTP 502 and the
    dashboard prints it). It never contains keys: only Razorpay's own error
    description is included."""


def describe_api_error(error: Exception) -> str:
    """Readable one-liner for a Razorpay/network failure."""
    detail = str(error).strip() or type(error).__name__
    if "too many requests" in detail.lower():
        return (
            "Razorpay is rate-limiting requests (\"Too many requests\"). "
            "Wait about 20 seconds and retry."
        )
    return f"Razorpay API error ({type(error).__name__}): {detail}"


def _require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    # .env.example ships placeholders like "rzp_test_xxxxxxxxxxxx" - treat
    # an unedited copy the same as a missing key instead of sending it to
    # Razorpay and getting back an opaque 401.
    if not value or "xxxx" in value:
        raise RazorpayConfigError(
            f"{name} is not set (or is still the .env.example placeholder). "
            "Copy .env.example to .env and paste your Razorpay test-mode keys - "
            "see docs/PHASE0_SETUP.md step 1-2."
        )
    return value


def _client() -> razorpay.Client:
    key_id = _require_env("RAZORPAY_KEY_ID")
    key_secret = _require_env("RAZORPAY_KEY_SECRET")
    return razorpay.Client(auth=(key_id, key_secret))


def _is_duplicate_reference_id_error(error: Exception) -> bool:
    message = str(error).lower()
    return "reference_id" in message and "already exists" in message


def _find_by_reference_id(client: razorpay.Client, reference_id: str) -> dict | None:
    result = client.payment_link.all({"reference_id": reference_id})
    links = result.get("payment_links", [])
    return links[0] if links else None


def create_payment_link(
    amount_paise: int,
    description: str,
    customer: dict,
    reference_id: str | None = None,
) -> dict:
    """Create a test-mode Payment Link, or return the existing one if
    reference_id was already used by an earlier (possibly crashed-mid-way)
    call - see module docstring.

    Args:
        amount_paise: integer paise. Never a float.
        description: shown to the customer on the link.
        customer: dict with optional keys name/email/contact.
        reference_id: idempotency key, e.g. "{case_id}:{attempt_no}".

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

    try:
        link = client.payment_link.create(payload)
    except razorpay.errors.BadRequestError as error:
        if reference_id and _is_duplicate_reference_id_error(error):
            existing = _find_by_reference_id(client, reference_id)
            if existing is not None:
                return {"id": existing["id"], "short_url": existing["short_url"]}
        raise

    return {"id": link["id"], "short_url": link["short_url"]}
