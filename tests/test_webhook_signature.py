import hmac
import hashlib

from razorpay_integration.webhook_verify import verify_signature


SECRET = "test_webhook_secret"


def _sign(body: bytes, secret: str = SECRET) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_valid_signature_accepted():
    body = b'{"event": "payment_link.paid"}'
    signature = _sign(body)
    assert verify_signature(body, signature, SECRET) is True


def test_invalid_signature_rejected():
    body = b'{"event": "payment_link.paid"}'
    assert verify_signature(body, "deadbeef", SECRET) is False


def test_missing_signature_rejected():
    body = b'{"event": "payment_link.paid"}'
    assert verify_signature(body, None, SECRET) is False


def test_tampered_body_rejected():
    body = b'{"event": "payment_link.paid"}'
    signature = _sign(body)
    tampered_body = b'{"event": "payment_link.paid", "amount": 999999999}'
    assert verify_signature(tampered_body, signature, SECRET) is False


def test_wrong_secret_rejected():
    body = b'{"event": "payment_link.paid"}'
    signature = _sign(body, secret="wrong_secret")
    assert verify_signature(body, signature, SECRET) is False


def test_empty_secret_rejects_even_a_matching_signature():
    """An unset RAZORPAY_WEBHOOK_SECRET must fail closed - otherwise anyone
    can forge a signature by computing HMAC with the empty key."""
    body = b'{"event": "payment.failed"}'
    assert verify_signature(body, _sign(body, secret=""), "") is False
