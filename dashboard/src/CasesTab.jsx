import { useEffect, useState } from "react";
import { api } from "./api.js";
import { formatPaise, formatPct, formatTimestamp } from "./format.js";

// Plain-language text for each policy-gate reason code
// (decision/policy_gate.py GateReasonCode). Words only - no numbers here;
// any figure shown on screen comes from the API.
const POLICY_REASON_TEXT = {
  MAX_ATTEMPTS_REACHED: "the regulatory attempt cap has been reached",
  MIN_RETRY_GAP_NOT_ELAPSED: "the regulatory minimum gap since the last attempt has not elapsed",
  DISCOUNT_EXCEEDS_POLICY_LIMIT: "the discount exceeds the configured policy limit",
  HIGH_RISK_ACTION_UNAPPROVED: "a high-risk action was attempted without a recorded approval",
};

// Execution reasons the loop writes when it declines to execute for a
// reason other than a gate (orchestrator/loop.py).
const EXECUTION_REASON_TEXT = {
  AGENT_STOPPED_NEGATIVE_EV: "Agent stopped: no intervention has positive expected value.",
  NO_PERMITTED_ACTIONS: "Stopped: no permitted actions remain.",
  APPROVAL_REJECTED: "A human rejected this action; the case was stopped.",
  APPROVAL_EXPIRED: "The approval expired before it was resolved; nothing was executed.",
  STALE_STATE: "State changed after scoring; the action was not executed.",
};

// Everything on screen here is read straight from the ledger row. Returns
// null when nothing was refused/held.
function describeRefusal(row) {
  const exec = row.execution_result || {};
  if (row.policy_gate_result === "BLOCKED") {
    const code = row.policy_gate_reason;
    return {
      kind: "refused",
      title: "Policy gate REFUSED this action",
      text: `${code}${POLICY_REASON_TEXT[code] ? ` - ${POLICY_REASON_TEXT[code]}` : ""}`,
    };
  }
  if (row.staleness_check_result === "BLOCKED") {
    return {
      kind: "refused",
      title: "Staleness gate REFUSED this action",
      text: EXECUTION_REASON_TEXT[exec.reason] || exec.reason || "state changed since scoring",
    };
  }
  const auto = row.autonomy_gate_result || {};
  if (auto.decision === "HOLD_FOR_APPROVAL") {
    return {
      kind: "held",
      title: "Autonomy gate HELD this action for human approval",
      text:
        auto.uncertainty !== undefined && auto.cutoff_uncertainty !== undefined
          ? `uncertainty ${auto.uncertainty.toFixed(4)} is above the derived cutoff ${auto.cutoff_uncertainty.toFixed(4)}`
          : "uncertainty is above the derived cutoff",
    };
  }
  if (EXECUTION_REASON_TEXT[exec.reason]) {
    return { kind: "refused", title: "Not executed", text: EXECUTION_REASON_TEXT[exec.reason] };
  }
  return null;
}

function CandidatesTable({ row }) {
  const scores = row.all_candidate_scores || {};
  const uncertainty = row.uncertainty_values || {};
  const actions = Object.keys(scores).sort((a, b) => scores[b].ev - scores[a].ev);
  if (actions.length === 0) {
    return <p className="no-candidates">No candidate scoring on this event (resolution or terminal event).</p>;
  }
  return (
    <table className="table candidates">
      <thead>
        <tr>
          <th>action</th>
          <th>P(success)</th>
          <th>uncertainty (ensemble variance)</th>
          <th>EV</th>
          <th></th>
        </tr>
      </thead>
      <tbody>
        {actions.map((action) => (
          <tr key={action} className={action === row.chosen_action ? "chosen" : ""}>
            <td>{action}</td>
            <td>{formatPct(scores[action].p)}</td>
            <td>{uncertainty[action] !== undefined ? uncertainty[action].toFixed(4) : "-"}</td>
            <td>{formatPaise(scores[action].ev)}</td>
            <td>{action === row.chosen_action ? "◀ chosen" : ""}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function LedgerRow({ row }) {
  const hasCandidates = Object.keys(row.all_candidate_scores || {}).length > 0;
  const [open, setOpen] = useState(hasCandidates);
  const refusal = describeRefusal(row);
  return (
    <div className="ledger-row">
      <button className="ledger-row-header" onClick={() => setOpen(!open)}>
        <span className="chevron">{open ? "▾" : "▸"}</span>
        <span className="ledger-time">{formatTimestamp(row.timestamp)}</span>
        <span className="ledger-action">{row.chosen_action}</span>
        <span className={`badge badge-${row.policy_gate_result.toLowerCase()}`}>
          policy: {row.policy_gate_result}
        </span>
        <span className={`badge badge-${row.staleness_check_result.toLowerCase()}`}>
          staleness: {row.staleness_check_result}
        </span>
      </button>
      {refusal && (
        <div className={`banner banner-${refusal.kind}`} role="status">
          <strong>{refusal.title}.</strong> {refusal.text}
        </div>
      )}
      {open && (
        <div className="ledger-row-body">
          <CandidatesTable row={row} />
          <div>
            <strong>autonomy gate:</strong> {JSON.stringify(row.autonomy_gate_result)}
          </div>
          {row.policy_gate_reason && (
            <div>
              <strong>policy gate reason:</strong> {row.policy_gate_reason}
            </div>
          )}
          <div>
            <strong>execution result:</strong> {JSON.stringify(row.execution_result)}
          </div>
          <div className="entry-hash">
            <strong>entry_hash:</strong> {row.entry_hash.slice(0, 16)}...
          </div>
        </div>
      )}
    </div>
  );
}

function CaseDetail({ caseId, onClose }) {
  const [ledger, setLedger] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    let cancelled = false;
    api
      .getCaseLedger(caseId)
      .then((rows) => !cancelled && setLedger(rows))
      .catch((e) => !cancelled && setError(e.message));
    return () => {
      cancelled = true;
    };
  }, [caseId]);

  return (
    <div className="case-detail">
      <div className="case-detail-header">
        <h3>Ledger trajectory: {caseId}</h3>
        <button onClick={onClose}>Close</button>
      </div>
      {error && <p className="error">{error}</p>}
      {ledger === null && !error && <p>Loading…</p>}
      {ledger !== null && ledger.length === 0 && <p>No ledger events yet for this case.</p>}
      {ledger !== null &&
        ledger.map((row) => <LedgerRow key={row.event_id} row={row} />)}
    </div>
  );
}

export default function CasesTab() {
  const [cases, setCases] = useState(null);
  const [error, setError] = useState(null);
  const [selected, setSelected] = useState(null);
  // Chain verification: null = not run yet; otherwise
  // { kind: "ok" | "broken" | "error", text }
  const [verify, setVerify] = useState(null);
  const [verifying, setVerifying] = useState(false);

  const runVerify = async () => {
    setVerifying(true);
    setVerify(null);
    try {
      const r = await api.verifyLedger();
      setVerify(
        r.verified
          ? { kind: "ok", text: `Chain verified clean (${r.event_count} events)` }
          : {
              kind: "broken",
              text: `CHAIN BROKEN at event_id ${r.first_broken_event_id} (${r.event_count} events in the file)`,
            }
      );
    } catch (e) {
      setVerify({ kind: "error", text: `Couldn't verify the ledger: ${e.message}` });
    } finally {
      setVerifying(false);
    }
  };

  const load = () => {
    api
      .listCases()
      .then((list) => {
        setCases(list);
        setError(null);
      })
      .catch((e) => setError(e.message));
  };

  useEffect(() => {
    load();
  }, []);

  // Only a failed INITIAL load replaces the tab - a failed Refresh used to
  // hide the table and the Refresh button with it, forcing a page reload.
  if (error && cases === null) return <p className="error">{error}</p>;
  if (cases === null) return <p>Loading…</p>;

  return (
    <div>
      <div className="toolbar">
        <button onClick={load}>Refresh</button>
        <span className="count">{cases.length} case{cases.length === 1 ? "" : "s"}</span>
        <button onClick={runVerify} disabled={verifying} title="Hash-chain check over the whole ledger. Tamper-evident, not tamper-proof.">
          {verifying ? "Verifying…" : "Verify ledger"}
        </button>
        {verify && (
          <span
            className={`verify verify-${verify.kind}`}
            role={verify.kind === "ok" ? "status" : "alert"}
          >
            {verify.text}
          </span>
        )}
      </div>
      {error && <p className="error">Couldn't refresh the list: {error}</p>}
      {cases.length === 0 ? (
        <p>No cases yet. Replay a webhook (scripts/replay_webhook.py) to create one.</p>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>case_id</th>
              <th>track</th>
              <th>amount</th>
              <th>decline_code</th>
              <th>attempts</th>
              <th>latest action</th>
              <th>resolved</th>
              <th>resolution</th>
            </tr>
          </thead>
          <tbody>
            {cases.map((c) => (
              <tr key={c.case_id} className="clickable" onClick={() => setSelected(c.case_id)}>
                <td>{c.case_id}</td>
                <td>{c.track}</td>
                <td>{formatPaise(c.amount_paise)}</td>
                <td>{c.decline_code}</td>
                <td>{c.attempt_count}</td>
                <td>{c.latest_action ?? "-"}</td>
                <td>{c.resolved ? "yes" : "no"}</td>
                <td className="status-cell">
                  {c.held && (
                    <span
                      className="badge badge-held"
                      title={`Held: waiting for a human decision on approval #${c.pending_approval_id} in the Approvals tab`}
                    >
                      HELD #{c.pending_approval_id}
                    </span>
                  )}
                  {!c.held && (c.resolution ?? "-")}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {selected && <CaseDetail caseId={selected} onClose={() => setSelected(null)} />}
    </div>
  );
}
