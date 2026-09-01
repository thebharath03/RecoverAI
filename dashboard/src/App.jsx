import { useState } from "react";
import CasesTab from "./CasesTab.jsx";
import ApprovalsTab from "./ApprovalsTab.jsx";
import ScorecardTab from "./ScorecardTab.jsx";

const TABS = {
  cases: { label: "Cases", component: CasesTab },
  approvals: { label: "Approvals", component: ApprovalsTab },
  scorecard: { label: "Scorecard", component: ScorecardTab },
};

export default function App() {
  const [tab, setTab] = useState("cases");
  const Tab = TABS[tab].component;

  return (
    <div className="app">
      <header>
        <h1>Revenue Recovery Agent</h1>
        <nav>
          {Object.entries(TABS).map(([key, { label }]) => (
            <button key={key} className={key === tab ? "active" : ""} onClick={() => setTab(key)}>
              {label}
            </button>
          ))}
        </nav>
      </header>
      <main>
        <Tab />
      </main>
    </div>
  );
}
