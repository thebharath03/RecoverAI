"""Per-action success-probability models with calibrated uncertainty.

One LightGBM binary classifier per intervention type (4 total), 5-fold
stratified CV. The 5 fold-models are RETAINED as the uncertainty ensemble -
this is decided, not compared against a pooled alternative, and there is no
separate bootstrapping step.
"""

from __future__ import annotations

from pathlib import Path

import joblib
import lightgbm as lgb
import pandas as pd
from sklearn.model_selection import StratifiedKFold

from env.simulator import Action
from modeling.features import CATEGORICAL_COLUMNS, FEATURE_COLUMNS, prepare_frame

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
MODELS_DIR = Path(__file__).resolve().parent / "models"
N_FOLDS = 5


def train_action_models(train_df: pd.DataFrame, action: Action) -> list[lgb.LGBMClassifier]:
    """Trains N_FOLDS LightGBM classifiers for one action, each on 4/5 of the
    action's rows. Returns the list of fold-models (the uncertainty ensemble)."""
    action_df = prepare_frame(train_df[train_df["action"] == action.value])
    X = action_df[FEATURE_COLUMNS]
    y = action_df["success"].astype(int)

    skf = StratifiedKFold(n_splits=N_FOLDS, shuffle=True, random_state=42)
    fold_models = []
    for fold_idx, (train_idx, _) in enumerate(skf.split(X, y)):
        model = lgb.LGBMClassifier(
            n_estimators=200,
            max_depth=4,
            learning_rate=0.05,
            random_state=42 + fold_idx,
            verbosity=-1,
        )
        model.fit(X.iloc[train_idx], y.iloc[train_idx], categorical_feature=CATEGORICAL_COLUMNS)
        fold_models.append(model)
    return fold_models


def train_all(train_path: Path = DATA_DIR / "train.parquet") -> dict[Action, list[lgb.LGBMClassifier]]:
    train_df = pd.read_parquet(train_path)
    all_models = {}
    for action in Action:
        print(f"Training {N_FOLDS}-fold ensemble for {action.value}...")
        all_models[action] = train_action_models(train_df, action)
    return all_models


def save_models(all_models: dict[Action, list[lgb.LGBMClassifier]]) -> None:
    MODELS_DIR.mkdir(exist_ok=True)
    for action, fold_models in all_models.items():
        for fold_idx, model in enumerate(fold_models):
            path = MODELS_DIR / f"{action.value}_fold{fold_idx}.joblib"
            joblib.dump(model, path)
    print(f"Saved {sum(len(m) for m in all_models.values())} fold-models to {MODELS_DIR}")


def main() -> None:
    all_models = train_all()
    save_models(all_models)


if __name__ == "__main__":
    main()
