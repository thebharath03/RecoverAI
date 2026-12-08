# Revenue Recovery Agent

Built for Track 03, Razorpay Hackathon 2026. When a recurring payment fails, this agent decides which recovery intervention (if any) to attempt — a full-amount retry, a partial-amount ask, a discounted link, or a plain reminder — executes within hard regulatory and business compliance bounds, and logs every decision to a tamper-evident audit ledger. A human approves any decision the model itself is uncertain about before it fires.

The project is evaluated two ways:

- **Track B** (decision quality): the agent and a DP-optimal oracle are run against the same modeled ground-truth function, so the comparison is about decision-making, not real revenue. See "Evaluation & scorecard" below — and read it in full before quoting any number from it, since the honest result is more nuanced than a single headline percentage suggests.
- **Track A** (real integration): the identical decision loop runs against real Razorpay test-mode Payment Links, with webhook payloads verified via the exact HMAC scheme Razorpay uses. Inbound webhook delivery is currently replayed locally rather than live — Razorpay's own dashboard confirms this is a platform-side issue on their end, unrelated to this project (see `docs/PHASE0_SETUP.md`'s "Known blocker" section) — while the outbound Payment Link creation is genuinely live.

## Try it

```bash
pip install -r requirements.txt
cp .env.example .env                            # then paste your Razorpay test keys + webhook secret
python -m env.generate_dataset                  # writes data/{train,test}.parquet (gitignored)
python -m modeling.train_action_models          # writes modeling/models/*.joblib (gitignored)
pytest                                          # ~90s; needs the trained models above
python -m eval.run_evaluation                   # writes data/scorecard.json
(cd dashboard && npm install && npm run build)   # builds dashboard/dist, served by the API at /
uvicorn api.main:app --reload --port 8000       # API (+ dashboard)
python scripts/replay_webhook.py                # simulate a failed payment
```

Then open `http://localhost:8000/` for the dashboard (built by the `npm run build` step above; building after the API has started works too - no restart needed, and the API logs a warning at startup if `dashboard/dist` is missing), or see `docs/PHASE0_SETUP.md` for the full live-Razorpay walkthrough including the webhook-registration caveat above.

## Status

All 12 build phases are complete:

- [x] Phase 0 — Track A skeleton (Razorpay webhook + signature verification)
- [x] Phase 1 — Environment & ground truth
- [x] Phase 2 — Data generation
- [x] Phase 3 — Modeling
- [x] Phase 4 — Oracle & baselines
- [x] Phase 5 — Economic layer
- [x] Phase 6 — Decision gates
- [x] Phase 7 — Audit ledger
- [x] Phase 8 — Orchestration
- [x] Phase 9 — Evaluation & scorecard
- [x] Phase 10 — Dashboard
- [x] Phase 11 — Testing & hardening
- [x] Phase 12 — Documentation & demo prep

The sections below are a tour of the system layer by layer, roughly in build order. For a live walkthrough sequence, start with "Try it" above.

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
- `orchestrator/approvals.py` — the queue `HOLD_FOR_APPROVAL` decisions sit in until a human resolves them; `scripts/resolve_approval.py` is the scriptable/CI-friendly way to do that, alongside the Phase 10 dashboard's Approvals tab below.
- `orchestrator/loop.py` — ties the above together as `run_step()` (one case, one decision), `resolve_external_success()` (a `payment_link.paid` webhook closing out a Track A case), and `resolve_approval_and_execute()` (a resolved approval firing the held action).

`api/routes/webhooks.py` routes `payment.failed` into `run_step()` and `payment_link.paid` into `resolve_external_success()`. Both are currently exercised via `scripts/replay_webhook.py`, not live delivery — see the "Track A" note at the top of this README and `docs/PHASE0_SETUP.md`'s "Phase 8 live-verification note" for exactly which leg of the round trip is genuinely live (only the outbound Payment Link creation is).

## Evaluation & scorecard (eval/)

`eval/run_evaluation.py` runs all four policies — `oracle` (the DP-optimal ceiling, true probabilities), `learned_agent`, `rule_based_dunning`, and `static_retry` — through `env/generate_dataset.py`'s shared `rollout()`, one identical seed per case per policy, so every policy faces the same cases and only how each one acts differs. Financial scoring sums `decision/ev.py`'s `sunk_cost()` over every attempt actually fired (not just the last one) against `gross_recovered_paise()` on the final outcome — see `eval/run_evaluation.py:score_trace()`.

A 300-case run (`python -m eval.run_evaluation`, written to `data/scorecard.json`):

| policy | recovery rate | total net recovered | % of oracle ceiling |
|---|---:|---:|---:|
| oracle | 69.3% | ₹8,13,356 | 100.0% |
| learned_agent | 65.0% | ₹7,45,069 | 91.6% |
| rule_based_dunning | 62.0% | ₹7,45,786 | 91.7% |
| static_retry | 46.0% | ₹6,12,039 | 75.2% |

**This table alone overstates the agent's edge over the heuristic baseline — `rule_based_dunning` is fractionally AHEAD of `learned_agent` even in this one run.** A multi-seed distribution (5 runs) and an uncertainty-decile breakdown in `eval/README.md` confirm that's not a fluke of this particular seed: the agent-vs-`rule_based_dunning` gap averages **-1.77%** across seeds with a standard deviation (3.53%) larger than the mean, and the gap does not concentrate in high-uncertainty decisions either. Read `eval/README.md` before citing this comparison anywhere — the honest claim is that `learned_agent` and `rule_based_dunning` are statistically indistinguishable in this environment, both clearly ahead of `static_retry`'s floor, with the agent's real differentiators being calibrated uncertainty (the autonomy gate) and an auditable decision trail (the ledger), not raw recovered revenue. `tests/test_evaluation.py` only asserts oracle's stable, wide margin over `static_retry` — not a strict ranking against every baseline, for the same reason.

## Dashboard (dashboard/, api/routes/{cases,approvals,scorecard}.py)

A small Vite + React app with three tabs, backed by a read/action API:

- **Cases** — every case (`GET /cases`), click through to a case's full
  hash-chained ledger trajectory (`GET /cases/{case_id}/ledger`), expandable
  per decision event.
- **Approvals** — every `HOLD_FOR_APPROVAL` decision currently queued
  (`GET /approvals/pending`), with Approve/Reject buttons that call
  `POST /approvals/{id}/resolve` - the exact same
  `orchestrator/loop.resolve_approval_and_execute()` path
  `scripts/resolve_approval.py` uses, not a second implementation of it.
- **Scorecard** — the last `eval/run_evaluation.py` output (`GET /scorecard`),
  including the same "don't over-read this table" caveat this README's
  Evaluation section states, so the caveat travels with the number wherever
  it's shown.

Dev: `cd dashboard && npm install && npm run dev` (proxies API calls to
`localhost:8000` - run `uvicorn api.main:app --port 8000` alongside it).
Production: `npm run build` in `dashboard/`, then `api/main.py` serves
`dashboard/dist/` directly at `/` - one process, no separate static host.

## Testing & hardening (razorpay_integration/webhook_dedup.py, payment_links.py)

Two real correctness gaps, deferred since Phase 0/8 and closed here:

- **Webhook redelivery**: Razorpay's webhook delivery is at-least-once, not
  exactly-once. `razorpay_integration/webhook_dedup.py` claims a SHA256 of
  the raw, signature-verified request body before dispatch; a redelivery
  of the same event is acked 200 without re-running the decision loop. The
  claim is reversed (`unclaim()`) if the handler raises, so a genuine
  Razorpay retry after a real failure - a 500 is exactly what triggers
  that retry - gets reprocessed instead of being silently swallowed as a
  "duplicate" of an attempt that never succeeded.
- **Outbound idempotency**: `orchestrator/adapters.py`'s
  `RazorpayExecutionAdapter` derives each Payment Link's `reference_id`
  deterministically from `(case_id, attempt_no)`. Razorpay enforces
  `reference_id` uniqueness account-wide (confirmed empirically - a repeat
  create 400s with "already exists"), so `razorpay_integration/payment_links.py`
  now catches that specific error and looks the existing link up by
  `reference_id` instead of failing - a retried call (e.g. our process
  crashed between creating the link and recording it in the ledger)
  converges on the same resource rather than crashing or double-creating.
  An earlier hash-based idempotency-key helper was dropped as dead code
  once this reference_id-based scheme covered the same need.

Also hardened: a well-signed but malformed-JSON body now 400s instead of
raising a raw JSON decode error - a valid signature only proves the
secret matches, not that the signed bytes parse.

## Out of scope (deliberately not built)

- PSI distribution-shift quantification (the train/test shift is configured and histogrammed, not scored)
- Per-action vs pooled model ablation
- Autonomy-gate ablation
- Risk/friction penalty sensitivity tables
- Three of the five designed concurrency tests (see `tests/README.md`)
- 1-step-lookahead variant of the learned agent (it is greedy by design)

## Full setup (from a clean clone)

The "Try it" commands above assume a working virtualenv and `.env`. From scratch:

```bash
python -m venv .venv
.venv/Scripts/activate       # Windows
pip install -r requirements.txt
pytest tests/test_webhook_signature.py -v    # Phase 0's own exit criterion
cp .env.example .env         # fill in real Razorpay test-mode keys
uvicorn api.main:app --reload --port 8000
```

Then see `docs/PHASE0_SETUP.md` for the ngrok + webhook registration steps to attempt the live round-trip (currently blocked platform-side - see that doc's "Known blocker" section before spending time on it).
