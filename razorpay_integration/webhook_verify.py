"""X-Razorpay-Signature verification.

Razorpay signs the RAW request body with HMAC-SHA256 using the webhook
secret. Verification must happen against those raw bytes, before any JSON
parsing - re-serializing and re-hashing a parsed-then-dumped body is not
guaranteed to reproduce the same bytes Razorpay signed.
"""

import hmac
import hashlib


def verify_signature(raw_body: bytes, signature_header: str | None, webhook_secret: str) -> bool:
    """Return True iff signature_header matches HMAC-SHA256(raw_body, webhook_secret).

    Uses a constant-time comparison to avoid leaking timing information
    about how much of the signature matched.
    """
    if not signature_header:
        return False
    if not webhook_secret:
        # An empty secret is publicly known: anyone could compute
        # HMAC-SHA256(body, b"") and forge a "valid" signature. Fail closed
        # when RAZORPAY_WEBHOOK_SECRET isn't configured.
        return False

    expected = hmac.new(
        key=webhook_secret.encode("utf-8"),
        msg=raw_body,
        digestmod=hashlib.sha256,
    ).hexdigest()

    return hmac.compare_digest(expected, signature_header)
