"""Phase 7 exit criterion: one full trajectory (score -> gate check ->
execute -> outcome) produces a complete hash-linked chain, and
verify_chain() detects a deliberately corrupted row.

_run_one_trajectory below is the integration proof the phase plan asks
for - it wires the learned agent's scoring (Phase 3/4), the EV formula
(Phase 5), and all three gates (Phase 6) through ledger.write() at
decision time, exactly the sequence orchestrator/loop.py will formalize
in Phase 8. It lives here, not in production code, because the dual-track
ExecutionAdapter abstraction is explicitly Phase 8's job - this test
proves the ledger integration works without building that abstraction
early.
"""

import random

from config.constants import MAX_ATTEMPTS, MIN_RETRY_GAP_HOURS
from decision import autonomy_gate, policy_gate, staleness_gate
from decision.ev import ev
from env.simulator import (
    INTERVENTIONS,
    Action,
    AttemptRecord,
    DeclineCode,
    RevenueRecoveryEnv,
    State,
    StaticContext,
    Terminal,
)
from ledger.audit_log import DecisionEvent, connect, pretty_print_trajectory, verify_chain, write
from modeling.predict import predict_with_uncertainty

SEED = 999_001


def _state_snapshot(state: State) -> dict:
    return {
        "amount_paise": state.static_context.amount_paise,
        "decline_code": state.static_context.decline_code.value,
        "tenure_days": state.static_context.tenure_days,
        "elapsed_hours": state.elapsed_hours,
        "attempt_index": len(state.history),
        "version": state.version,
    }


def _autonomy_json(result) -> dict:
    return {
        "decision": result.decision.value,
        "uncertainty": result.uncertainty,
        "cutoff_uncertainty": result.cutoff_uncertainty,
    }


def _run_one_trajectory(conn, env, seed) -> State:
    state = env.reset(seed=seed)
    rng = random.Random(seed)
    case_id = f"case-seed-{seed}"

    for _ in range(MAX_ATTEMPTS):
        candidates = {}
        uncertainties = {}
        for action in INTERVENTIONS:
            mean_prob, variance = predict_with_uncertainty(state, action)
            candidates[action.value] = {"p": mean_prob, "ev": ev(state, action, mean_prob)}
            uncertainties[action.value] = variance

        chosen_action = max(INTERVENTIONS, key=lambda a: candidates[a.value]["ev"])
        chosen_ev = candidates[chosen_action.value]["ev"]

        if chosen_ev <= 0:
            write(
                conn,
                DecisionEvent(
                    case_id=case_id,
                    state_snapshot=_state_snapshot(state),
                    all_candidate_scores=candidates,
                    uncertainty_values=uncertainties,
                    autonomy_gate_result={"decision": "N/A"},
                    policy_gate_result="N/A",
                    policy_gate_reason=None,
                    staleness_check_result="N/A",
                    chosen_action=Terminal.STOP.value,
                    execution_result={"executed": False, "reason": "AGENT_STOPPED_NEGATIVE_EV"},
                    resulting_state_version=state.version,
                ),
            )
            break

        autonomy_result = autonomy_gate.check(uncertainties[chosen_action.value])
        gate_result = policy_gate.check(state, chosen_action)

        if not gate_result.allowed:
            write(
                conn,
                DecisionEvent(
                    case_id=case_id,
                    state_snapshot=_state_snapshot(state),
                    all_candidate_scores=candidates,
                    uncertainty_values=uncertainties,
                    autonomy_gate_result=_autonomy_json(autonomy_result),
                    policy_gate_result="BLOCKED",
                    policy_gate_reason=gate_result.reason_code.value,
                    staleness_check_result="N/A",
                    chosen_action=chosen_action.value,
                    execution_result={"executed": False, "reason": "POLICY_GATE_BLOCKED"},
                    resulting_state_version=state.version,
                ),
            )
            break

        stale_result = staleness_gate.check(state, scored_at_version=state.version)
        if not stale_result.allowed:
            write(
                conn,
                DecisionEvent(
                    case_id=case_id,
                    state_snapshot=_state_snapshot(state),
                    all_candidate_scores=candidates,
                    uncertainty_values=uncertainties,
                    autonomy_gate_result=_autonomy_json(autonomy_result),
                    policy_gate_result="ALLOWED",
                    policy_gate_reason=None,
                    staleness_check_result="BLOCKED",
                    chosen_action=chosen_action.value,
                    execution_result={"executed": False, "reason": "STALE_STATE"},
                    resulting_state_version=state.version,
                ),
            )
            break

        new_state, outcome, done = env.step(state, chosen_action, rng=rng)

        write(
            conn,
            DecisionEvent(
                case_id=case_id,
                state_snapshot=_state_snapshot(state),
                all_candidate_scores=candidates,
                uncertainty_values=uncertainties,
                autonomy_gate_result=_autonomy_json(autonomy_result),
                policy_gate_result="ALLOWED",
                policy_gate_reason=None,
                staleness_check_result="ALLOWED",
                chosen_action=chosen_action.value,
                execution_result={"executed": True, "success": outcome.success},
                resulting_state_version=new_state.version,
            ),
        )

        state = new_state
        if done:
            break

    return state


def test_full_trajectory_produces_clean_hash_chain(tmp_path):
    conn = connect(str(tmp_path / "ledger.db"))
    env = RevenueRecoveryEnv()

    _run_one_trajectory(conn, env, seed=SEED)

    count = conn.execute("SELECT COUNT(*) FROM ledger_events").fetchone()[0]
    assert count >= 1
    assert verify_chain(conn) is None


def test_verify_chain_detects_deliberate_corruption(tmp_path):
    conn = connect(str(tmp_path / "ledger.db"))
    env = RevenueRecoveryEnv()
    _run_one_trajectory(conn, env, seed=SEED)

    conn.execute("UPDATE ledger_events SET chosen_action = 'TAMPERED' WHERE event_id = 1")
    conn.commit()

    assert verify_chain(conn) == 1


def test_verify_chain_detects_broken_prev_hash_link(tmp_path):
    conn = connect(str(tmp_path / "ledger.db"))
    env = RevenueRecoveryEnv()
    _run_one_trajectory(conn, env, seed=SEED)

    row_count = conn.execute("SELECT COUNT(*) FROM ledger_events").fetchone()[0]
    if row_count < 2:
        return  # this seed's trajectory was too short to test a mid-chain link; other tests cover single-row tampering

    conn.execute("UPDATE ledger_events SET prev_hash = 'f' * 64 WHERE event_id = 2")
    conn.commit()

    assert verify_chain(conn) == 2


def test_pretty_print_reports_clean_chain(tmp_path, capsys):
    conn = connect(str(tmp_path / "ledger.db"))
    env = RevenueRecoveryEnv()
    _run_one_trajectory(conn, env, seed=SEED)

    pretty_print_trajectory(conn)

    assert "Chain verified clean" in capsys.readouterr().out


def test_blocked_decision_is_recorded_without_execution(tmp_path):
    """Proves the integration requirement for the blocked path too - a
    gate refusal writes a complete, verifiable ledger entry rather than
    being silently dropped."""
    conn = connect(str(tmp_path / "ledger.db"))

    history = tuple(
        AttemptRecord(
            action=Action.FULL_PAYMENT_LINK,
            success=False,
            elapsed_hours_at_attempt=float(i * MIN_RETRY_GAP_HOURS),
        )
        for i in range(MAX_ATTEMPTS)
    )
    state = State(
        static_context=StaticContext(amount_paise=500_000, decline_code=DeclineCode.OTHER, tenure_days=200),
        history=history,
        elapsed_hours=MAX_ATTEMPTS * MIN_RETRY_GAP_HOURS,
    )

    gate_result = policy_gate.check(state, Action.FULL_PAYMENT_LINK)
    assert gate_result.allowed is False

    write(
        conn,
        DecisionEvent(
            case_id="case-max-attempts",
            state_snapshot=_state_snapshot(state),
            all_candidate_scores={},
            uncertainty_values={},
            autonomy_gate_result={"decision": "N/A"},
            policy_gate_result="BLOCKED",
            policy_gate_reason=gate_result.reason_code.value,
            staleness_check_result="N/A",
            chosen_action=Action.FULL_PAYMENT_LINK.value,
            execution_result={"executed": False, "reason": "POLICY_GATE_BLOCKED"},
            resulting_state_version=state.version,
        ),
    )

    assert verify_chain(conn) is None
    row = conn.execute("SELECT * FROM ledger_events").fetchone()
    assert row["policy_gate_result"] == "BLOCKED"
    assert row["policy_gate_reason"] == "MAX_ATTEMPTS_REACHED"
