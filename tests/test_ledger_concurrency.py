"""Concurrent writers on separate connections (the approvals route runs in
FastAPI's threadpool while webhooks run on the event loop) must not fork
the hash chain - see ledger/audit_log.py:write()."""

import threading

from ledger.audit_log import DecisionEvent, connect, verify_chain, write


def _event(case_id: str) -> DecisionEvent:
    return DecisionEvent(
        case_id=case_id,
        state_snapshot={},
        all_candidate_scores={},
        uncertainty_values={},
        autonomy_gate_result={"decision": "N/A"},
        policy_gate_result="N/A",
        policy_gate_reason=None,
        staleness_check_result="N/A",
        chosen_action="STOP",
        execution_result={"executed": False},
        resulting_state_version=0,
    )


def test_concurrent_writers_keep_one_unbroken_chain(tmp_path):
    db_path = str(tmp_path / "ledger.db")
    connect(db_path)  # create schema once up front
    n_threads, writes_each = 8, 25
    errors = []
    start = threading.Barrier(n_threads)

    def worker(i):
        try:
            conn = connect(db_path)
            start.wait()
            for j in range(writes_each):
                write(conn, _event(f"case-{i}-{j}"))
        except Exception as e:  # surfaced below, not swallowed
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    conn = connect(db_path)
    assert conn.execute("SELECT COUNT(*) FROM ledger_events").fetchone()[0] == n_threads * writes_each
    assert verify_chain(conn) is None
