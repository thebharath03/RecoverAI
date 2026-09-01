from razorpay_integration import webhook_dedup


def test_first_claim_succeeds_second_fails(tmp_path):
    conn = webhook_dedup.connect(str(tmp_path / "dedup.db"))
    key = webhook_dedup.dedup_key(b'{"event": "payment.failed"}')

    assert webhook_dedup.claim(conn, key, "payment.failed") is True
    assert webhook_dedup.claim(conn, key, "payment.failed") is False


def test_different_bodies_get_different_keys_and_both_claim(tmp_path):
    conn = webhook_dedup.connect(str(tmp_path / "dedup.db"))
    key_a = webhook_dedup.dedup_key(b"body-a")
    key_b = webhook_dedup.dedup_key(b"body-b")

    assert key_a != key_b
    assert webhook_dedup.claim(conn, key_a, "payment.failed") is True
    assert webhook_dedup.claim(conn, key_b, "payment.failed") is True


def test_dedup_key_is_deterministic():
    body = b'{"event": "payment_link.paid"}'
    assert webhook_dedup.dedup_key(body) == webhook_dedup.dedup_key(body)
