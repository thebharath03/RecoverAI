# Revenue Recovery Agent

**Track B validates that the agent makes near-optimal decisions under a modeled uncertainty distribution — the oracle and the agent are evaluated against the same ground-truth function, which demonstrates decision quality, not real recovered revenue. Track A runs the identical decision loop against real Razorpay test-mode payment links and real webhooks.**

Built for Track 03, Razorpay Hackathon 2026. Detects failed recurring payments, decides which recovery intervention (if any) to attempt, executes within hard compliance bounds, and logs every decision to a tamper-evident audit ledger.

This README is filled in incrementally, phase by phase. See `docs/PHASED_IMPLEMENTATION_PLAN.md` for the full plan.

## Status

- [x] Phase 0 — Track A skeleton (Razorpay webhook + signature verification)
- [x] Phase 1 — Environment & ground truth
- [x] Phase 2 — Data generation
- [x] Phase 3 — Modeling
- [ ] Phase 4 — Oracle & baselines
- [ ] Phase 5 — Economic layer
- [ ] Phase 6 — Decision gates
- [ ] Phase 7 — Audit ledger
- [ ] Phase 8 — Orchestration
- [ ] Phase 9 — Evaluation & scorecard
- [ ] Phase 10 — Dashboard
- [ ] Phase 11 — Testing & hardening
- [ ] Phase 12 — Documentation & demo prep

## Regulatory constants (config/constants.py)

- `MAX_ATTEMPTS = 4` — NPCI mandate-retry cap: 1 original + 3 retries, then the mandate is cancelled.
- `MIN_RETRY_GAP_HOURS = 24` — RBI 2026 E-Mandate Framework: no same-day re-presentation.
- `WINDOW_HOURS = 72` — derived, not chosen: `MIN_RETRY_GAP_HOURS × (MAX_ATTEMPTS − 1)`.

## Phase 0 — quick start

```bash
python -m venv .venv
.venv/Scripts/activate       # Windows
pip install -r requirements.txt
pytest tests/test_webhook_signature.py -v
cp .env.example .env         # fill in real Razorpay test-mode keys
uvicorn api.main:app --reload --port 8000
```

Then see `docs/PHASE0_SETUP.md` for the ngrok + webhook registration steps to do the live round-trip.
