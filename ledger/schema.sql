-- Hash-chained, tamper-evident audit ledger. One row per decision event.
-- TAMPER-EVIDENT, not tamper-proof: the chain makes silent tampering
-- detectable (see ledger/audit_log.py:verify_chain), it does not prevent
-- someone with direct DB access from rewriting the whole chain.

-- case_id (Phase 8): groups rows into per-case trajectories once multiple
-- cases interleave through the same ledger file. It does not change the
-- tamper-evidence model - there is still one continuous hash chain across
-- ALL cases (case_id is itself part of the hashed row), so interleaving
-- cases doesn't create separate weaker chains. fetch_case_trajectory() in
-- audit_log.py filters by it for display; verify_chain() still walks the
-- whole file.
CREATE TABLE IF NOT EXISTS ledger_events (
    event_id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp                TEXT NOT NULL,
    case_id                  TEXT NOT NULL,
    state_snapshot           TEXT NOT NULL,   -- JSON
    all_candidate_scores     TEXT NOT NULL,   -- JSON: {action: {p, ev}}
    uncertainty_values       TEXT NOT NULL,   -- JSON: {action: variance}
    autonomy_gate_result     TEXT NOT NULL,   -- JSON
    policy_gate_result       TEXT NOT NULL,   -- 'ALLOWED' | 'BLOCKED' | 'N/A'
    policy_gate_reason       TEXT,            -- reason code, or NULL
    staleness_check_result   TEXT NOT NULL,   -- 'ALLOWED' | 'BLOCKED' | 'N/A'
    chosen_action            TEXT NOT NULL,
    execution_result         TEXT NOT NULL,   -- JSON
    resulting_state_version  INTEGER,
    prev_hash                TEXT NOT NULL,
    entry_hash                TEXT NOT NULL UNIQUE
);

CREATE INDEX IF NOT EXISTS idx_ledger_events_case_id ON ledger_events(case_id);
