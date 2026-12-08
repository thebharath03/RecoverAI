"""Phase 11: create_payment_link() must survive a retried call for the
same reference_id without either crashing or creating a duplicate
resource - see razorpay_integration/payment_links.py's module docstring
for why this is a real scenario (a crash between creating the link and
recording it in the ledger), not a hypothetical.
"""

import razorpay
import pytest

from razorpay_integration import payment_links


class _FakePaymentLinkResource:
    def __init__(self, create_side_effect=None, existing_links=None):
        self._create_side_effect = create_side_effect
        self._existing_links = existing_links or []
        self.create_calls = []
        self.all_calls = []

    def create(self, payload):
        self.create_calls.append(payload)
        if self._create_side_effect is not None:
            raise self._create_side_effect
        return {"id": "plink_new123", "short_url": "https://rzp.io/new123"}

    def all(self, params):
        self.all_calls.append(params)
        return {"payment_links": self._existing_links}


class _FakeClient:
    def __init__(self, payment_link_resource):
        self.payment_link = payment_link_resource


@pytest.fixture
def fake_client(monkeypatch):
    holder = {}

    def _install(resource):
        client = _FakeClient(resource)
        holder["client"] = client
        monkeypatch.setattr(payment_links, "_client", lambda: client)
        return client

    return _install


def test_create_payment_link_happy_path(fake_client):
    resource = _FakePaymentLinkResource()
    fake_client(resource)

    result = payment_links.create_payment_link(
        amount_paise=100_000, description="test", customer={}, reference_id="case-1:0"
    )

    assert result == {"id": "plink_new123", "short_url": "https://rzp.io/new123"}
    assert len(resource.create_calls) == 1
    assert resource.all_calls == []  # never needed the idempotency fallback


def test_retry_with_duplicate_reference_id_returns_existing_link(fake_client):
    duplicate_error = razorpay.errors.BadRequestError(
        "payment link with given reference_id: case-1:0 already exists. "
        "Please create a payment link with a different reference_id"
    )
    resource = _FakePaymentLinkResource(
        create_side_effect=duplicate_error,
        existing_links=[{"id": "plink_existing456", "short_url": "https://rzp.io/existing456", "reference_id": "case-1:0"}],
    )
    fake_client(resource)

    result = payment_links.create_payment_link(
        amount_paise=100_000, description="retry", customer={}, reference_id="case-1:0"
    )

    assert result == {"id": "plink_existing456", "short_url": "https://rzp.io/existing456"}
    assert resource.all_calls == [{"reference_id": "case-1:0"}]


def test_duplicate_reference_id_error_but_no_matching_link_reraises(fake_client):
    duplicate_error = razorpay.errors.BadRequestError(
        "payment link with given reference_id: case-1:0 already exists."
    )
    resource = _FakePaymentLinkResource(create_side_effect=duplicate_error, existing_links=[])
    fake_client(resource)

    with pytest.raises(razorpay.errors.BadRequestError):
        payment_links.create_payment_link(
            amount_paise=100_000, description="retry", customer={}, reference_id="case-1:0"
        )


def test_unrelated_bad_request_error_is_not_treated_as_idempotent_retry(fake_client):
    other_error = razorpay.errors.BadRequestError("Recurring digits in customer contact are disallowed")
    resource = _FakePaymentLinkResource(create_side_effect=other_error)
    fake_client(resource)

    with pytest.raises(razorpay.errors.BadRequestError):
        payment_links.create_payment_link(
            amount_paise=100_000, description="retry", customer={"contact": "+919999999999"}, reference_id="case-1:0"
        )

    assert resource.all_calls == []  # never attempted the idempotency lookup for an unrelated error


def test_no_reference_id_never_attempts_idempotency_fallback(fake_client):
    other_error = razorpay.errors.BadRequestError("something else went wrong")
    resource = _FakePaymentLinkResource(create_side_effect=other_error)
    fake_client(resource)

    with pytest.raises(razorpay.errors.BadRequestError):
        payment_links.create_payment_link(amount_paise=100_000, description="no ref", customer={}, reference_id=None)

    assert resource.all_calls == []


@pytest.mark.parametrize(
    "key_id,key_secret",
    [(None, None), ("rzp_test_xxxxxxxxxxxx", "xxxxxxxxxxxxxxxxxxxxxxxx"), ("rzp_test_real", "")],
)
def test_missing_or_placeholder_keys_raise_clear_config_error(monkeypatch, key_id, key_secret):
    """Not a bare KeyError: api/routes/approvals.py used to turn that into a
    misleading '404 no approval with id N'."""
    for name, value in (("RAZORPAY_KEY_ID", key_id), ("RAZORPAY_KEY_SECRET", key_secret)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)

    with pytest.raises(payment_links.RazorpayConfigError) as excinfo:
        payment_links._client()
    assert not isinstance(excinfo.value, KeyError)
