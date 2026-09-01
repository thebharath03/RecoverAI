# Revenue Recovery Agent

**Track B validates that the agent makes near-optimal decisions under a modeled uncertainty distribution — the oracle and the agent are evaluated against the same ground-truth function, which demonstrates decision quality, not real recovered revenue. Track A runs the identical decision loop against real Razorpay test-mode payment links, with webhook payloads verified via the exact same HMAC signature scheme Razorpay uses — currently replayed locally rather than delivered live, because webhook registration is currently broken on Razorpay's platform itself (confirmed via their own dashboard error, independent of this project's account, KYC status, or payload — see `docs/PHASE0_SETUP.md`'s "Known blocker" section for the full investigation and the precise live-vs-replayed boundary).**

Built for Track 03, Razorpay Hackathon 2026. Detects failed recurring payments, decides which recovery intervention (if any) to attempt, executes within hard compliance bounds, and logs every decision to a tamper-evident audit ledger.

This README is filled in incrementally, phase by phase. See `docs/PHASED_IMPLEMENTATION_PLAN.md` for the full plan.

## Status

- [x] Phase 0 — Track A skeleton (Razorpay webhook + signature verification)
- [x] Phase 1 — Environment & ground truth
- [x] Phase 2 — Data generation
- [x] Phase 3 — Modeling
- [x] Phase 4 — Oracle & baselines
- [x] Phase 5 — Economic layer
- [x] Phase 6 — Decision gates
- [x] Phase 7 — Audit ledger
- [x] Phase 8 — Orchestration
- [ ] Phase 9 — Evaluation & scorecard
- [ ] Phase 10 — Dashboard
- [ ] Phase 11 — Testing & hardening
- [ ] Phase 12 — Documentation & demo prep

## Regulatory constants (config/constants.py)

- `MAX_ATTEMPTS = 4` — NPCI mandate-retry cap: 1 original + 3 retries, then the mandate is cancelled.
- `MIN_RETRY_GAP_HOURS = 24` — RBI 2026 E-Mandate Framework: no same-day re-presentation.
- `WINDOW_HOURS = 72` — derived, not chosen: `MIN_RETRY_GAP_HOURS × (MAX_ATTEMPTS − 1)`.

## Business policy constants (decision/policy_gate.py) — not regulatory citations

Unlike the constants above, these are reasoned defaults calibrated by judgment, not derived from an external mandate — worth being explicit about the difference so neither gets mistaken for the other:

- `MAX_DISCOUNT_FRACTION = 0.25` — hard discount cap. Not derivable from the EV formula: almost any discount with `P(success) > 0` is EV-positive versus recovering nothing, so EV alone puts no ceiling on it. The real reason a cap exists is business risk the EV formula doesn't price in — worst-case margin erosion at scale, and the gaming/precedent risk of an uncapped discretionary discount. Set at 2.5× the standard rate.
- `HIGH_RISK_DISCOUNT_THRESHOLD = DISCOUNT_FRACTION` (0.10) — any discount above the standard rate needs a recorded human approval before it fires, even though it's still within the cap. Three tiers, no new numbers introduced: ≤10% auto-permitted, 10–25% held for approval, >25% hard-blocked (never reaches the approval question).
- `decision/autonomy_gate.py`'s auto-execute uncertainty cutoff is *derived*, not chosen: see `decision/derive_autonomy_thresholds.py` and `data/autonomy_thresholds.json` for the regret-bucketed table it was read off.

## Audit ledger (ledger/)

Hash-chained: `entry_hash = SHA256(canonical_json(row) + prev_hash)`. This is **tamper-evident, not tamper-proof** — `verify_chain()` makes silent tampering detectable, it does not prevent someone with direct database access from rewriting the whole chain including the hashes. Pretty-print any ledger file end to end with `python -m ledger.audit_log <db_path>` (add `--case-id <id>` to filter the printout to one case — the chain itself is still verified over the whole file).

## Orchestration (orchestrator/)

Formalizes the score → autonomy gate → policy gate → staleness gate → execute → ledger sequence Phase 7 proved end to end, generalized to run one case at a time, driven by webhook events:

- `orchestrator/adapters.py` — the dual-track `ExecutionAdapter`. `SimulatedExecutionAdapter` (Track B) wraps `env.step()` and knows the outcome the instant it returns. `RazorpayExecutionAdapter` (Track A) creates a real test-mode Payment Link and does **not** know the outcome synchronously — a real payment confirmation only arrives later as a `payment_link.paid` webhook.
- `orchestrator/case_store.py` — persists each case's `State` between webhook calls (one HTTP request per event has no memory of the last).
- `orchestrator/approvals.py` — the queue `HOLD_FOR_APPROVAL` decisions sit in until a human resolves them; `scripts/resolve_approval.py` is the interim way to do that before the Phase 10 dashboard exists.
- `orchestrator/loop.py` — ties the above together as `run_step()` (one case, one decision), `resolve_external_success()` (a `payment_link.paid` webhook closing out a Track A case), and `resolve_approval_and_execute()` (a resolved approval firing the held action).

`api/routes/webhooks.py` routes `payment.failed` into `run_step()` and `payment_link.paid` into `resolve_external_success()`. Both are currently exercised via `scripts/replay_webhook.py`, not live delivery — see the platform-side webhook-registration blocker under Phase 0 quick start below and `docs/PHASE0_SETUP.md`'s "Phase 8 live-verification note" for exactly which leg of the round trip is genuinely live (only the outbound Payment Link creation is).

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
