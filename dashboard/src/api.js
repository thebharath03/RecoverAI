async function request(path, options) {
  const resp = await fetch(path, options);
  if (!resp.ok) {
    let detail = resp.statusText;
    try {
      const body = await resp.json();
      detail = body.detail || detail;
    } catch {
      // response wasn't JSON - keep statusText
    }
    const error = new Error(`${resp.status} ${detail}`);
    // Callers branch on status (e.g. ApprovalsTab's friendly 409 message)
    // instead of parsing it back out of the message string.
    error.status = resp.status;
    error.detail = detail;
    throw error;
  }
  if (resp.status === 204) return null;
  return resp.json();
}

export const api = {
  listCases: () => request("/cases"),
  getCase: (caseId) => request(`/cases/${encodeURIComponent(caseId)}`),
  getCaseLedger: (caseId) => request(`/cases/${encodeURIComponent(caseId)}/ledger`),
  listPendingApprovals: () => request("/approvals/pending"),
  resolveApproval: (approvalId, approved) =>
    request(`/approvals/${approvalId}/resolve`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ approved }),
    }),
  verifyLedger: () => request("/ledger/verify"),
  getScorecard: () => request("/scorecard"),
};
