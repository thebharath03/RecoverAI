#!/usr/bin/env bash
# Demo sequence, in order, so nothing depends on typing under pressure.
#
# Prereqs: venv active, .env filled (Razorpay test keys + webhook secret),
# models trained, `python -m eval.run_evaluation` run once, API running:
#     uvicorn api.main:app --port 8000
#
# Honest framing for the room:
#   * Inbound webhooks are REPLAYED (signed locally) - Razorpay's own
#     webhook registration is blocked platform-side. See README, Track A.
#   * Outbound Payment Link creation is LIVE test-mode.
#   * The 24h retry gap is enforced on the case's simulated clock
#     (state.elapsed_hours, advanced 24h per attempt), not wall-clock time.
#   * The pivot (DISCOUNTED -> FULL) is what these models choose for this
#     fixture (Rs 5,000, insufficient funds, 365d tenure). This script
#     CHECKS it from the ledger and aborts if the agent did not pivot.
#
# Set DEMO_AUTO=1 to skip the Enter-to-continue pauses (used for dry runs).
set -euo pipefail
cd "$(dirname "$0")/.."

API="${API:-http://localhost:8000}"
CASE_ID="pay_Demo$(date +%s)"
LEDGER_DB="${LEDGER_DB_PATH:-data/ledger.db}"

step() {
  echo; echo "=== $1 ==="
  if [ "${DEMO_AUTO:-0}" != "1" ]; then read -r -p "[Enter to run] " _; fi
}
# -f: any HTTP error status fails the script loudly (no silent 4xx/5xx).
get()  { curl -sSf "$API$1"; }
# POST with one retry: Razorpay test mode rate-limits bursts, which the API
# reports as 502 (or 429). Wait ~20s and try once more; any other non-2xx,
# or a second failure, aborts. Body is printed on success; never any secret.
post() {
  local body code attempt
  for attempt in 1 2; do
    body="$(mktemp)"
    code="$(curl -sS -o "$body" -w '%{http_code}' -X POST -H 'Content-Type: application/json' -d "$2" "$API$1")"
    if [ "${code:0:1}" = "2" ]; then cat "$body"; rm -f "$body"; return 0; fi
    if { [ "$code" = "502" ] || [ "$code" = "429" ]; } && [ "$attempt" = "1" ]; then
      echo "HTTP $code: $(cat "$body") - waiting ${DEMO_RETRY_WAIT:-20}s, retrying once" >&2
      rm -f "$body"; sleep "${DEMO_RETRY_WAIT:-20}"; continue
    fi
    echo "FAIL: POST $1 -> HTTP $code: $(cat "$body")" >&2; rm -f "$body"; return 1
  done
}
pj()   { python -m json.tool; }
# Replay a webhook, hide the signature line, and fail unless the API said 200.
replay() {
  local out; out="$(python scripts/replay_webhook.py --url "$API/webhooks/razorpay" "$@")"
  echo "$out" | grep -v -e '^signature:' -e '^case_id:'
  echo "$out" | grep -q '^status: 200' || { echo "FAIL: webhook not accepted" >&2; exit 1; }
}
# Print a Python expression over the case's ledger rows (variable: rows).
ledger() { get "/cases/$CASE_ID/ledger" | python -c "import json,sys; rows=json.load(sys.stdin); $1"; }
pending_id() {  # approval id queued for this case; fails if there is none
  get /approvals/pending | python -c "
import json,sys
ids=[a['approval_id'] for a in json.load(sys.stdin) if a['case_id']=='$CASE_ID']
sys.exit('FAIL: no pending approval for $CASE_ID') if not ids else print(ids[-1])"
}
approve() {
  local id; id="$(pending_id)"
  echo "approving approval_id=$id (human-in-the-loop step)"
  post "/approvals/$id/resolve" '{"approved": true}' | pj
}

step "1. At-risk portfolio (cases the agent is tracking)"
get /cases | pj

step "2. Track A: payment fails -> agent scores, and HOLDS the first action for human approval (case $CASE_ID)"
replay --case-id "$CASE_ID"
ledger "r=rows[-1]; print('chosen:', r['chosen_action'], '| autonomy:', r['autonomy_gate_result']['decision'], '| result:', r['execution_result'].get('reason')); print('EV by action:', {k: round(v['ev']) for k,v in r['all_candidate_scores'].items()})"
FIRST_ACTION="$(ledger "print(rows[-1]['chosen_action'])")"

step "3. Approve -> REAL test-mode Payment Link is created; customer does not pay (unanswered)"
approve
ledger "r=rows[-1]; print('executed:', r['execution_result'])"

step "4. Unanswered -> second failure signal -> agent re-scores on the updated state and PIVOTS"
sleep 1   # webhook body carries a timestamp; a new second means it is not deduped
replay --case-id "$CASE_ID"
SECOND_ACTION="$(ledger "print(rows[-1]['chosen_action'])")"
ledger "r=rows[-1]; print('re-scored (not deduped, not blocked): case clock now', r['state_snapshot']['elapsed_hours'], 'h, attempts so far:', r['state_snapshot']['attempt_index']); print('EV by action:', {k: round(v['ev']) for k,v in r['all_candidate_scores'].items()})"
echo "first action : $FIRST_ACTION"
echo "second action: $SECOND_ACTION"
if [ "$FIRST_ACTION" = "$SECOND_ACTION" ]; then
  echo "FAIL: agent did not pivot ($FIRST_ACTION twice) - do not narrate a pivot" >&2; exit 1
fi
echo "PIVOT CONFIRMED: $FIRST_ACTION -> $SECOND_ACTION"
approve
# The regulatory gates run at execution time, i.e. after approval.
ledger "r=rows[-1]; print('policy gate:', r['policy_gate_result'], '| reason:', r['policy_gate_reason'], '| staleness:', r['staleness_check_result'])"

step "5. Customer pays the pivoted link -> case resolves (reference_id read from the ledger)"
# RazorpayExecutionAdapter builds reference_id = "<case_id>:<attempt_index>",
# attempt_index being the history length when the link was created. Read it
# from the last EXECUTED ledger row rather than assuming it.
REF_ID="$(ledger "
ex=[r for r in rows if r['execution_result'].get('payment_link_id')]
sys.exit('FAIL: no executed payment link in ledger') if not ex else print('$CASE_ID:%d' % ex[-1]['state_snapshot']['attempt_index'])")"
echo "reference_id: $REF_ID"
replay --event payment_link.paid --reference-id "$REF_ID"
get "/cases/$CASE_ID" | pj

step "6. Scorecard (gross vs net, gap-to-oracle with CI)"
get /scorecard | pj

step "7. Tamper-evident ledger chain for this case (verified over the whole file)"
python -m ledger.audit_log "$LEDGER_DB" --case-id "$CASE_ID"

step "8. LIVE gate test: high-risk action without approval is blocked"
python -m pytest tests/test_policy_gates.py::test_high_risk_action_without_approval_blocked -v
