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
    throw new Error(`${resp.status} ${detail}`);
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
  getScorecard: () => request("/scorecard"),
};
