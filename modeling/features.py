"""Single source of truth for turning a (State, action) pair into a
model-ready feature dict.

Used by env/generate_dataset.py (to build training rows) AND
modeling/predict.py (to build the feature vector for a live prediction) so
the two can never drift apart - a live prediction is computed from exactly
the same feature definition the model was trained on.
"""

import pandas as pd

from env.simulator import Action, State

FEATURE_COLUMNS = [
    "amount_paise",
    "decline_code",
    "tenure_days",
    "elapsed_hours",
    "attempt_index",
    "prior_failed_attempts_same_action",
    "last_action",
]

CATEGORICAL_COLUMNS = ["decline_code", "last_action"]


def extract_features(state: State, action: Action) -> dict:
    last = state.history[-1] if state.history else None
    prior_failed_same_action = sum(1 for a in state.history if a.action == action and not a.success)

    return {
        "amount_paise": state.static_context.amount_paise,
        "decline_code": state.static_context.decline_code.value,
        "tenure_days": state.static_context.tenure_days,
        "elapsed_hours": state.elapsed_hours,
        "attempt_index": len(state.history),
        "prior_failed_attempts_same_action": prior_failed_same_action,
        # "NONE" sentinel keeps this a clean single categorical column rather
        # than needing a separate has_prior_attempt flag. A history entry's
        # action always failed (rollouts stop on the first success), so a
        # separate last_action_success feature would be degenerate.
        "last_action": last.action.value if last else "NONE",
    }


def prepare_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Casts categorical columns to pandas 'category' dtype - the form
    LightGBM expects. Shared by training and evaluation so both cast the
    same columns the same way."""
    df = df.copy()
    for col in CATEGORICAL_COLUMNS:
        df[col] = df[col].astype("category")
    return df
