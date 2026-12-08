import { useEffect, useState } from "react";
import { api } from "./api.js";
import { formatPaise, formatTimestamp } from "./format.js";

function LedgerRow({ row }) {
  const [open, setOpen] = useState(false);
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
      {open && (
        <div className="ledger-row-body">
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
          <div>
            <strong>candidate scores:</strong> {JSON.stringify(row.all_candidate_scores)}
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
                <td>{c.resolved ? "yes" : "no"}</td>
                <td>{c.resolution ?? "-"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {selected && <CaseDetail caseId={selected} onClose={() => setSelected(null)} />}
    </div>
  );
}
