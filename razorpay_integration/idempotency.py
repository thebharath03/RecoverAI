"""Idempotency-key helper for outbound Razorpay-facing calls.

Scope note: Phase 0 only defines the helper. Wiring it into every
resource-creating call is Phase 11 (see decision doc: dedup/idempotency are
explicitly out of scope for Phase 0).
"""

import hashlib


def idempotency_key(*parts: str) -> str:
    """Deterministic key from stable identifiers (e.g. event_id, action, attempt_no).

    Same inputs -> same key, so a retried call can be recognized as a repeat
    rather than creating a duplicate payment link.
    """
    joined = "|".join(parts)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()
