"""Plots p_star vs elapsed_hours for fixed contexts across all 4 interventions.

Run this and look at the PNG BEFORE generating any dataset (Phase 2). This is
a pure function evaluation over elapsed_hours - it does not run the discrete
env.step() loop, so it can show the full continuous curve shape (including
the 6-12h nudge bump) even though a real rollout only ever visits elapsed_hours
in multiples of MIN_RETRY_GAP_HOURS after the initial detection lag.
"""

import matplotlib.pyplot as plt
import numpy as np

from env.ground_truth import p_star
from env.simulator import Action, DeclineCode, State, StaticContext

CONTEXTS = {
    "young_tenure_insufficient_funds": StaticContext(
        amount_paise=200_000, decline_code=DeclineCode.INSUFFICIENT_FUNDS, tenure_days=45
    ),
    "mid_tenure_bank_timeout": StaticContext(
        amount_paise=300_000, decline_code=DeclineCode.BANK_TIMEOUT, tenure_days=400
    ),
    "long_tenure_risk_declined": StaticContext(
        amount_paise=150_000, decline_code=DeclineCode.RISK_DECLINED, tenure_days=1200
    ),
}

HOURS = np.linspace(0, 96, 200)


def main() -> None:
    fig, axes = plt.subplots(1, len(CONTEXTS), figsize=(18, 5), sharey=True)

    for ax, (label, ctx) in zip(axes, CONTEXTS.items()):
        for action in Action:
            probs = []
            for h in HOURS:
                state = State(static_context=ctx, history=(), elapsed_hours=float(h), version=0)
                probs.append(p_star(state, action))
            ax.plot(HOURS, probs, label=action.value)

        ax.axvspan(6, 12, color="orange", alpha=0.15, label="nudge peak window")
        ax.set_title(label)
        ax.set_xlabel("elapsed_hours")
        ax.set_ylim(0, 1)

    axes[0].set_ylabel("p_star")
    axes[0].legend(fontsize=8, loc="upper right")
    fig.suptitle("p_star(state, action) vs elapsed_hours - sanity check")
    fig.tight_layout()

    out_path = "data/p_star_sanity_check.png"
    fig.savefig(out_path, dpi=120)
    print(f"Saved {out_path}")


if __name__ == "__main__":
    main()
