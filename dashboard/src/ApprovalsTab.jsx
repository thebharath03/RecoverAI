import { useEffect, useState } from "react";
import { api } from "./api.js";
import { formatTimestamp } from "./format.js";

export default function ApprovalsTab() {
  const [approvals, setApprovals] = useState(null);
  const [error, setError] = useState(null);
  const [busyId, setBusyId] = useState(null);
  const [lastResult, setLastResult] = useState(null);

  const load = () => {
    api
      .listPendingApprovals()
      .then(setApprovals)
      .catch((e) => setError(e.message));
  };

  useEffect(load, []);

  const resolve = async (approvalId, approved) => {
    setBusyId(approvalId);
    setError(null);
    try {
      const result = await api.resolveApproval(approvalId, approved);
      setLastResult(result);
      load();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusyId(null);
    }
  };

  if (error) return <p className="error">{error}</p>;
  if (approvals === null) return <p>Loading…</p>;

  return (
    <div>
      <div className="toolbar">
        <button onClick={load}>Refresh</button>
        <span className="count">
          {approvals.length} pending approval{approvals.length === 1 ? "" : "s"}
        </span>
      </div>
      {lastResult && (
        <div className="last-result">
          Resolved approval {lastResult.approval_id}: {lastResult.approved ? "approved" : "rejected"} →{" "}
          {lastResult.executed ? `executed (${lastResult.chosen_action})` : "not executed"}
          {lastResult.resolution && ` — case resolved: ${lastResult.resolution}`}
        </div>
      )}
      {approvals.length === 0 ? (
        <p>Nothing held for approval right now.</p>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>approval_id</th>
              <th>case_id</th>
              <th>action</th>
              <th>queued_at</th>
              <th>ttl (h)</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {approvals.map((a) => (
              <tr key={a.approval_id}>
                <td>{a.approval_id}</td>
                <td>{a.case_id}</td>
                <td>{a.action}</td>
                <td>{formatTimestamp(new Date(a.queued_at * 1000).toISOString())}</td>
                <td>{(a.ttl_seconds / 3600).toFixed(1)}</td>
                <td className="actions">
                  <button disabled={busyId === a.approval_id} onClick={() => resolve(a.approval_id, true)}>
                    Approve
                  </button>
                  <button
                    className="reject"
                    disabled={busyId === a.approval_id}
                    onClick={() => resolve(a.approval_id, false)}
                  >
                    Reject
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
