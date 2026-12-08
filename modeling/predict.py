"""The single entry point into the trained models. Every later phase
(learned_agent.py, decision/ev.py, the dashboard) calls predict_with_uncertainty
- none of them load joblib files or touch env.ground_truth.p_star directly.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from env.simulator import Action, State
from modeling.features import FEATURE_COLUMNS, extract_features, prepare_frame
from modeling.train_action_models import N_FOLDS

MODELS_DIR = Path(__file__).resolve().parent / "models"


@lru_cache(maxsize=None)
def _load_fold_models(action: Action) -> tuple:
    models = []
    for fold_idx in range(N_FOLDS):
        path = MODELS_DIR / f"{action.value}_fold{fold_idx}.joblib"
        if not path.exists():
            # Model files are gitignored, so a fresh clone has none.
            raise FileNotFoundError(
                f"{path} not found - trained models aren't committed. Run "
                "`python -m env.generate_dataset` then `python -m modeling.train_action_models` first."
            )
        models.append(joblib.load(path))
    return tuple(models)


def _to_frame(features: dict) -> pd.DataFrame:
    return prepare_frame(pd.DataFrame([features])[FEATURE_COLUMNS])


def predict_with_uncertainty(state: State, action: Action) -> tuple[float, float]:
    """Returns (mean_probability, ensemble_variance) for P(success | state, action).

    mean_probability is the average of the 5 fold-models' predict_proba.
    ensemble_variance is their variance - the uncertainty score the autonomy
    gate (decision/autonomy_gate.py) buckets on.
    """
    models = _load_fold_models(action)
    X = _to_frame(extract_features(state, action))

    probs = np.array([m.predict_proba(X)[0, 1] for m in models])
    return float(probs.mean()), float(probs.var())
