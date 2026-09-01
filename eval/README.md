# Evaluation findings: learned_agent vs. rule_based_dunning

`eval/run_evaluation.py`'s single-run scorecard (README's top-level table,
n=300 at `base_seed=3_000_000`) shows `learned_agent` at 91.6% of the
oracle ceiling and `rule_based_dunning` at 91.7% - i.e. already
essentially tied in that one run, with the heuristic fractionally ahead.
That's easy to read past if you only look at "91.6% of oracle" as the
headline. This doc exists because a single run isn't enough to tell
whether that tie is real or just which way one sample happened to land,
and the honest answer, checked below, is: **it's noise. The learned agent
does not demonstrate a reliable edge over the rule-based baseline in this
environment**, at the sample sizes tested.

## 1. Multi-seed distribution of the agent-vs-rule_based_dunning gap

`gap = learned_agent.total_net_recovered_paise - rule_based_dunning.total_net_recovered_paise`,
5 independent runs, n=150 cases each (`eval/run_evaluation.py`'s own
`TEST_SHIFT_CONFIG`), raw data in `data/multi_seed_gap_distribution.json`:

| base_seed | agent total (paise) | rule_based total (paise) | gap (paise) | gap (% of rule_based) |
|---:|---:|---:|---:|---:|
| 1,000,000 | 34,971,558 | 36,119,076 | -1,147,518 | -3.18% |
| 2,000,000 | 32,792,321 | 33,747,623 | -955,302 | -2.83% |
| 3,000,000 | 34,430,346 | 34,732,684 | -302,338 | -0.87% |
| 4,000,000 | 36,259,352 | 38,452,753 | -2,193,401 | -5.70% |
| 5,000,000 | 41,340,471 | 39,847,482 | +1,492,989 | +3.75% |

- **Mean gap: -621,114 paise (-1.77% of rule_based's total)**
- Stdev of the gap: 1,363,077 paise (3.53% of rule_based's total) - **larger than the mean**
- **`learned_agent` led in 1 of 5 seeds (5,000,000); `rule_based_dunning` led in 4 of 5 seeds (1,000,000 / 2,000,000 / 3,000,000 / 4,000,000).**

The gap's standard deviation exceeds its mean, and the sign flips across
seeds (4 negative, 1 positive) rather than clustering around a consistent
value. That is the signature of noise around zero, not a real effect in
either direction. If anything, the point estimate and the seed count both
slightly favor `rule_based_dunning`, consistent with the single-run
scorecard's 91.6% vs. 91.7%.

## 2. Does the agent's performance concentrate in high-uncertainty decisions?

The natural next question: even if the AGGREGATE gap is a wash, maybe the
agent is winning specifically on the decisions where its ensemble
uncertainty (`modeling/predict.py`) is high - i.e. exactly where
`decision/autonomy_gate.py` would hold it for human approval in
production anyway, which would still be a meaningful finding (the agent
adds value precisely where a human would double-check it). Both policies
run on the same seeds so each pair of rollouts starts from the identical
case; the FIRST decision's ensemble variance - the value `learned_agent`'s
top-EV candidate would actually be gated on - buckets each case into a
decile, matching `decision/derive_autonomy_thresholds.py`'s own bucketing
method.

**Two independent checks, reported both, because they disagree on the
sign of the top decile - which is itself the finding.**

**Check A** - `eval/uncertainty_breakdown.py`, n=300, `base_seed=7_000_000`
(a separate sample from Task 1's 5 seeds), 30 cases/decile:

| uncertainty decile | n | mean uncertainty | mean gap (paise) | agent win rate |
|---:|---:|---:|---:|---:|
| 0 (lowest) | 30 | 0.0017 | +34,343 | 23.3% |
| 1 | 30 | 0.0040 | -23,355 | 20.0% |
| 2 | 30 | 0.0061 | +33,034 | 30.0% |
| 3 | 30 | 0.0082 | +13,785 | 23.3% |
| 4 | 30 | 0.0110 | +345 | 20.0% |
| 5 | 30 | 0.0139 | +6,226 | 23.3% |
| 6 | 30 | 0.0190 | -43,061 | 23.3% |
| 7 | 30 | 0.0244 | +90,859 | 46.7% |
| 8 | 30 | 0.0330 | +32,453 | 33.3% |
| 9 (highest) | 30 | 0.0511 | **-42,650** | 23.3% |

Raw data: `data/uncertainty_decile_breakdown.csv`.

**Check B** - the SAME 750 cases as Task 1's 5-seed run (1,000,000 /
2,000,000 / 3,000,000 / 4,000,000 / 5,000,000, 150 each), pooled and
re-bucketed into deciles, 75 cases/decile:

| uncertainty decile | n | mean uncertainty | mean gap (paise) | agent win rate |
|---:|---:|---:|---:|---:|
| 0 (lowest) | 75 | 0.0018 | -32,768 | 16.0% |
| 1 | 75 | 0.0043 | +510 | 28.0% |
| 2 | 75 | 0.0063 | -13,209 | 16.0% |
| 3 | 75 | 0.0087 | -7,193 | 25.3% |
| 4 | 75 | 0.0111 | **+21,250** | 24.0% |
| 5 | 75 | 0.0142 | +2,450 | 22.7% |
| 6 | 75 | 0.0179 | -17,617 | 22.7% |
| 7 | 75 | 0.0227 | +939 | 20.0% |
| 8 | 75 | 0.0313 | -3,414 | 20.0% |
| 9 (highest) | 75 | 0.0493 | +7,645 | 26.7% |

Raw data: `data/uncertainty_decile_breakdown_5seed.csv` (per-case rows:
`data/pooled_per_case_5seed.csv`).

**Finding: no, the hypothesis does not hold up, and it is not a case of a
real effect getting averaged out.** Two things rule that out:

1. **The top decile's sign is not stable across the two checks.** Check A
   says the highest-uncertainty decile is the agent's worst decile
   (-42,650). Check B, pooling more than double the cases across a
   different seed set, says the same decile is mildly positive (+7,645) -
   but SMALLER in magnitude than decile 4, which sits in the low-middle of
   the uncertainty range, not the top. A real "agent wins more as
   uncertainty rises" effect would show the same direction, and ideally a
   growing magnitude, at the top end regardless of which sample you pull -
   it doesn't.
2. **No monotonic trend in either check.** Both tables alternate sign
   decile-to-decile with no visible ramp - Check B's win-rate column
   (16%, 28%, 16%, 25%, 24%, 23%, 23%, 20%, 20%, 27%) is flat and noisy
   from decile 0 straight through decile 9, not rising.

If there were a real but small effect concentrated at high uncertainty
that the aggregate mean (Task 1) washed out, it would show up as a
consistent-direction, ideally growing-magnitude signal in the top 2-3
deciles across both independent checks. It doesn't appear in either
check individually, and the two checks don't even agree with each other
on the top decile's sign - the more parsimonious explanation is
per-decile sampling noise (30-75 cases per bucket), not a real
uncertainty-concentrated advantage. See `eval/uncertainty_gate_case_study.md`
for what the uncertainty signal DOES demonstrably buy: not better
revenue, but the ability to flag exactly the decisions a fixed rule table
would fire with no equivalent hesitation.

## 3. Concrete case study: the gate holds what the rule table fires blind

Section 2 rules out "the agent wins on revenue when uncertain." The
remaining, different claim - "the agent knows when it doesn't know, and
the rule table has no equivalent" - is checked directly in
`eval/uncertainty_gate_case_study.md` via
`eval/uncertainty_gate_case_study_search.py`, searching the same 750
cases for a first decision where `learned_agent` and `rule_based_dunning`
choose the identical action but the autonomy gate holds it anyway.

**Found, and not rare**: 239 of 750 cases (31.9%) have the two policies
agree on the first action; 172 of those 239 (72.0%) are held for
approval. One concrete example (seed 1,000,002, ₹569.19 owed,
INSUFFICIENT_FUNDS): both policies pick `DISCOUNTED_PAYMENT_LINK`, but
the agent's ensemble uncertainty (0.0352) is ~6.4x the autonomy cutoff
(0.0055), so it's held rather than auto-fired.

**Important caveat, not buried**: `HOLD_FOR_APPROVAL` fires on 590 of all
750 cases overall (78.7%) - agreement-with-the-rule-table cases are held
at *close to that same rate* (72.0%), not a conspicuously higher one. The
finding is real (a rule table genuinely cannot express "I'm not sure
about this one" the way the agent can), but the honest framing is that
holds are the default behavior under this evaluation's deliberately
shifted test distribution (`TEST_SHIFT_CONFIG`), not a rare, special
occurrence this case is evidence of. Full details, including why the
hold rate is this high, in `eval/uncertainty_gate_case_study.md`.

## Conclusion

At the sample sizes tested, `learned_agent` and `rule_based_dunning` are
**statistically indistinguishable** in this simulator, with the point
estimate slightly favoring the rule-based baseline. This is a real,
substantive finding about this environment, not a caveat to bury in a
parenthetical: `env/ground_truth.py` deliberately encodes only four
dynamic effects (see its docstring), which is apparently simple enough
structure that a hand-written decline-code -> action playbook captures
most of the exploitable signal, leaving little room for a learned,
per-step-EV-greedy agent to add value on top - especially once its own
estimation error (the uncertainty the autonomy gate exists to catch) is
netted out.

What the evaluation DOES support, robustly, across every run in this
analysis:
- `learned_agent` and `rule_based_dunning` both clearly and consistently
  beat `static_retry`'s naive floor.
- `oracle`'s ceiling is real, though its margin over the two heuristics is
  itself small (a few percent) and can occasionally be beaten by a lucky
  finite sample - see `tests/test_evaluation.py`'s docstring.
- The agent can flag its own low-confidence decisions and a fixed rule
  table structurally cannot - demonstrated concretely, not just claimed,
  in `eval/uncertainty_gate_case_study.md`, with the important caveat
  that holds are common under this evaluation's shifted test
  distribution rather than a rare, special event.

What it does NOT support: a claim that `learned_agent` reliably
outperforms `rule_based_dunning`, or that its value concentrates in
high-uncertainty decisions. The project's honest pitch is that the agent
matches a well-built heuristic while additionally producing calibrated
uncertainty (the autonomy gate) and an auditable decision trail (the
ledger) that the heuristic has neither of - not that it wins on raw
recovered revenue.
