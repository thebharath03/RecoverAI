# Case study: the autonomy gate holds what the rule table fires blind

**Claim being backed with evidence:** the learned agent's differentiator
over `rule_based_dunning` isn't recovered revenue (see `eval/README.md` -
they're statistically indistinguishable on that). It's that the agent
knows when its own estimate is unreliable, and a fixed rule table has no
equivalent concept - it either has a rule or it doesn't, with no
per-case confidence signal either way.

## The case

From `eval/uncertainty_gate_case_study_search.py`, searching the same 750
cases (5 seeds × 150) used throughout `eval/README.md`, first decision
only (see that script's docstring for why only the first decision is a
valid same-state comparison between the two policies):

| field | value |
|---|---|
| seed | 1,000,002 |
| amount owed | ₹569.19 (56,919 paise) |
| decline code | INSUFFICIENT_FUNDS |
| tenure | 161 days |
| **`rule_based_dunning`'s action** | `DISCOUNTED_PAYMENT_LINK` — fired immediately, no hesitation (`DECLINE_CODE_ACTION_MAP[INSUFFICIENT_FUNDS]`, a fixed lookup) |
| **`learned_agent`'s top-EV action** | `DISCOUNTED_PAYMENT_LINK` — **the identical action** |
| agent's estimated P(success) | 25.4% |
| agent's estimated EV | ₹121.19 (12,119 paise) |
| agent's ensemble uncertainty (variance) | 0.03517 |
| autonomy gate cutoff | 0.00552 |
| **autonomy gate decision** | **`HOLD_FOR_APPROVAL`** — uncertainty is ~6.4x the cutoff |

Both policies land on the exact same action from the exact same state.
`rule_based_dunning` has no mechanism to do anything but fire it -
`policies/rule_based_dunning.py`'s `DECLINE_CODE_ACTION_MAP` is a fixed
dict lookup with no confidence attached. `learned_agent` reaches the same
action but knows, via its own ensemble disagreement, that this
particular estimate is unreliable, and `decision/autonomy_gate.py` routes
it to a human instead of auto-firing it.

Full record and every other matching case: `data/uncertainty_gate_case_study_search.json`.

## How common is this - and an honest caveat about what that means

This is not a rare, hand-picked example:

- Of the 750 cases searched, **239 (31.9%)** had `learned_agent` and
  `rule_based_dunning` choose the identical first action.
- Of those 239, **172 (72.0%)** were held for approval.
- 1,000,002 is simply the first (by seed order) of those 172 - not
  selected for looking good.

**But**: `HOLD_FOR_APPROVAL` fires on **590 of all 750 cases (78.7%)**,
regardless of whether the rule table agrees with the agent or not. The
172-of-239 rate (72.0%) is actually slightly *below* that overall base
rate, not above it. So this case, while real and correctly computed, is
not evidence that the gate holds disproportionately often on the cases
where the two policies agree - it's evidence that the gate holds very
often, period, in this evaluation, and agreement-with-the-rule-table
cases are no exception.

The 78.7% figure was cross-checked independently before being reported:
recomputing it directly from `data/pooled_per_case_5seed.csv` - generated
by a separate code path, `eval/uncertainty_breakdown.py`'s
`per_case_comparison()`, not this script's `first_decision_record()` -
against the cutoff read fresh from `data/autonomy_thresholds.json` gives
the identical 590/750. The pooled uncertainty distribution's 25th
percentile (0.00614) already sits above the cutoff (0.00552), which is
consistent with well over 75% of cases being held. Two independently
written computations agreeing exactly, plus a quantile sanity check,
rules out this being a shared bug rather than a real property of the
data.

The reason the overall hold rate is so high (78.7%, well above what
`decision/derive_autonomy_thresholds.py`'s own train-distribution decile
boundaries would suggest) is that this entire evaluation runs against
`env/generate_dataset.py`'s `TEST_SHIFT_CONFIG` - a distribution
deliberately shifted from what the models were trained on (wider amount
range, different decline-code mix, younger tenure skew). The models are
less confident out-of-distribution, which is expected and by design (that
shift is what `modeling/calibration.py` and `modeling/uncertainty.py`
exist to stress-test) - but it also means "the gate holds most decisions
here" is a property of evaluating under deliberate distribution shift,
not necessarily what the hold rate would look like on in-distribution
production traffic.

## The honest version of the pitch line

"The agent's edge isn't revenue, it's knowing when it doesn't know" is
supported: there's a concrete, reproducible case (and 171 others) where
the agent reaches the same conclusion as a hand-written playbook but,
unlike the playbook, flags that conclusion as uncertain rather than
firing it blind. What's NOT supported is any claim that this happens
*especially* when the two policies agree, or that it's a rare, notable
event this analysis had to dig for - under this test distribution, the
gate holding is closer to the default behavior than the exception.
