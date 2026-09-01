"""Maps a real Razorpay payment's `error_reason` (see the payment.failed
webhook payload, e.g. scripts/replay_webhook.py's fixture) onto this
project's four-value DeclineCode - the only classification
env/ground_truth.py and modeling/features.py know about.

Razorpay's error_reason vocabulary is larger and more granular than the
four buckets our model was trained on (see env/simulator.DeclineCode);
anything not explicitly mapped below is deliberately OTHER rather than
raising, since a webhook handler cannot afford to reject a real payment
event over an unrecognized string.
"""

from __future__ import annotations

from env.simulator import DeclineCode

_ERROR_REASON_TO_DECLINE_CODE: dict[str, DeclineCode] = {
    "insufficient_funds": DeclineCode.INSUFFICIENT_FUNDS,
    "payment_timeout": DeclineCode.BANK_TIMEOUT,
    "gateway_timeout": DeclineCode.BANK_TIMEOUT,
    "bank_timeout": DeclineCode.BANK_TIMEOUT,
    "fraud_suspected": DeclineCode.RISK_DECLINED,
    "risk_declined": DeclineCode.RISK_DECLINED,
    "authentication_failed": DeclineCode.RISK_DECLINED,
}


def map_decline_code(error_reason: str | None) -> DeclineCode:
    if error_reason is None:
        return DeclineCode.OTHER
    return _ERROR_REASON_TO_DECLINE_CODE.get(error_reason.lower(), DeclineCode.OTHER)
