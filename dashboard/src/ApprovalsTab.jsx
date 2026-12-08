import { useEffect, useRef, useState } from "react";
import { api } from "./api.js";
import { formatTimestamp } from "./format.js";

// Turns a failed resolve into something readable on screen. A 409 is the
// common case during a demo: a double-click, or two people/tabs resolving
// the same approval - the first click already went through.
function describeResolveError(e, approvalId, approved) {
  if (e.status === 409) {
    // detail looks like "approval 3 is already APPROVED"
    const match = /already (\w+)/.exec(e.detail || "");
    const state = match ? match[1].toLowerCase() : "resolved";
    return {
      kind: "notice",
      text: `Approval ${approvalId} was already ${state} - your ${approved ? "approve" : "reject"} click wasn't applied again. The list has been refreshed.`,
    };
  }
  if (e.status === 503) {
    return { kind: "error", text: `Couldn't execute approval ${approvalId}: ${e.detail}. It is still pending - fix the config and try again.` };
  }
  if (e.status === 502) {
    return { kind: "error", text: `Couldn't execute approval ${approvalId}: ${e.detail} It is still pending - you can try again.` };
  }
  if (e.status === 404) {
    return { kind: "error", text: `Approval ${approvalId} no longer exists. The list has been refreshed.` };
  }
  return { kind: "error", text: `Couldn't resolve approval ${approvalId}: ${e.message}` };
}

export default function ApprovalsTab() {
  const [approvals, setApprovals] = useState(null);
  const [error, setError] = useState(null); // initial-load failure only
  const [message, setMessage] = useState(null); // { kind: "notice" | "error", text }
  const [busyId, setBusyId] = useState(null);
  const [lastResult, setLastResult] = useState(null);
  // Synchronous guard: setBusyId only disables the button on the NEXT
  // render, so a fast double-click could still send two requests. A ref
  // updates immediately.
  const inFlight = useRef(new Set());

  const load = () => {
    api
      .listPendingApprovals()
      .then((list) => {
        setApprovals(list);
        setError(null);
      })
      .catch((e) => setError(e.message));
  };

  useEffect(() => {
    load();
  }, []);

  const resolve = async (approvalId, approved) => {
    if (inFlight.current.has(approvalId)) return;
    inFlight.current.add(approvalId);
    setBusyId(approvalId);
    setMessage(null);
    try {
      const result = await api.resolveApproval(approvalId, approved);
      setLastResult(result);
    } catch (e) {
      setMessage(describeResolveError(e, approvalId, approved));
    } finally {
      inFlight.current.delete(approvalId);
      setBusyId(null);
      // Refresh either way - after a 409 the row is stale and should go.
      load();
    }
  };

  // Only a failed INITIAL load replaces the whole tab. A failed resolve
  // (e.g. 503 "RAZORPAY_KEY_ID is not set") is shown above the table
  // instead - previously it replaced the tab with no Refresh button, so the
  // only way out was a full page reload.
  if (error && approvals === null) return <p className="error">{error}</p>;
  if (approvals === null) return <p>Loading…</p>;

  return (
    <div>
      <div className="toolbar">
        <button
          onClick={() => {
            setMessage(null);
            load();
          }}
        >
          Refresh
        </button>
        <span className="count">
          {approvals.length} pending approval{approvals.length === 1 ? "" : "s"}
        </span>
      </div>
      {error && <p className="error">Couldn't refresh the list: {error}</p>}
      {message && (
        <p className={message.kind} role={message.kind === "error" ? "alert" : "status"}>
          {message.text}
        </p>
      )}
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
