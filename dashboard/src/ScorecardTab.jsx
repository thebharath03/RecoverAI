import { useEffect, useState } from "react";
import { api } from "./api.js";
import { formatPaise, formatPct } from "./format.js";

export default function ScorecardTab() {
  const [scorecard, setScorecard] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    api
      .getScorecard()
      .then(setScorecard)
      .catch((e) => setError(e.message));
  }, []);

  if (error) {
    return (
      <p className="error">
        {error}
        <br />
        Generate one with: <code>python -m eval.run_evaluation</code>
      </p>
    );
  }
  if (scorecard === null) return <p>Loading…</p>;

  const policyOrder = ["oracle", "learned_agent", "rule_based_dunning", "static_retry"];

  return (
    <div>
      <p>
        {scorecard.n_cases} cases, base_seed={scorecard.base_seed} ({scorecard.config})
      </p>
      <table className="table">
        <thead>
          <tr>
            <th>policy</th>
            <th>recovery rate</th>
            <th>mean net recovered</th>
            <th>total net recovered</th>
            <th>mean attempts</th>
            <th>% of oracle ceiling</th>
          </tr>
        </thead>
        <tbody>
          {policyOrder
            .filter((name) => scorecard.scorecards[name])
            .map((name) => {
              const sc = scorecard.scorecards[name];
              const pct = scorecard.pct_of_oracle_ceiling[name];
              return (
                <tr key={name}>
                  <td>{name}</td>
                  <td>{formatPct(sc.recovery_rate)}</td>
                  <td>{formatPaise(sc.mean_net_recovered_paise)}</td>
                  <td>{formatPaise(sc.total_net_recovered_paise)}</td>
                  <td>{sc.mean_attempts.toFixed(2)}</td>
                  <td>{pct !== null ? `${pct.toFixed(1)}%` : "n/a"}</td>
                </tr>
              );
            })}
        </tbody>
      </table>
      <p className="caveat">
        See <code>eval/README.md</code> before citing learned_agent vs. rule_based_dunning anywhere - a
        single run like this one is not a reliable ranking between them (see that doc's multi-seed and
        uncertainty-decile analysis).
      </p>
    </div>
  );
}
