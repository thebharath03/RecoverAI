# Tests

Run everything with `pytest` (~2 min; needs the trained models:
`python -m env.generate_dataset && python -m modeling.train_action_models`).

## Concurrency tests built

1. **Payment lands between scoring and execution -> staleness gate aborts**
   (`test_staleness_gate.py::test_version_mismatch_aborts`).
2. **Duplicate webhook, same event -> processed exactly once**
   (`test_webhook_dedup.py`, `test_orchestrator.py::test_webhook_redelivery_is_deduplicated`).

Also: `test_ledger_concurrency.py` (concurrent writers keep one unbroken hash chain).

## Phase 6 policy-gate tests (run live in the demo)

`test_policy_gates.py`: max attempts, discount over policy limit, high-risk action without approval.
Each runs alone, e.g. `pytest tests/test_policy_gates.py::test_high_risk_action_without_approval_blocked -v`.

## Designed, not built in this window

- Idempotent retry after a lost response
- Queued-action cancellation on customer payment
- Approval expiry (TTL logic is unit-tested in `test_staleness_gate.py`, but no end-to-end concurrency test)
