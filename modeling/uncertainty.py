"""Uncertainty quality evaluation, kept SEPARATE from calibration
(modeling/calibration.py). Bins predictions by ensemble variance and checks
that higher-variance bins have higher error - this is what proves the
uncertainty signal feeding the autonomy gate (decision/autonomy_gate.py,
Phase 6) is real rather than decorative.

Evaluated on data/test.parquet for the same out-of-sample reason as
calibration.py.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.stats import spearmanr

from env.simulator import Action
from modeling.features import FEATURE_COLUMNS, prepare_frame
from modeling.predict import _load_fold_models

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
N_DECILES = 10


def _ensemble_mean_and_variance(test_df: pd.DataFrame, action: Action) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    action_df = prepare_frame(test_df[test_df["action"] == action.value])
    X = action_df[FEATURE_COLUMNS]
    y = action_df["success"].astype(int).to_numpy()

    models = _load_fold_models(action)
    fold_probs = np.stack([m.predict_proba(X)[:, 1] for m in models], axis=0)
    mean_probs = fold_probs.mean(axis=0)
    variances = fold_probs.var(axis=0)
    return mean_probs, variances, y


def variance_error_table(test_path: Path = DATA_DIR / "test.parquet") -> pd.DataFrame:
    """One row per (action, variance decile): mean variance and mean absolute
    error in that decile."""
    test_df = pd.read_parquet(test_path)
    rows = []
    for action in Action:
        mean_probs, variances, labels = _ensemble_mean_and_variance(test_df, action)
        abs_error = np.abs(mean_probs - labels)

        deciles = pd.qcut(variances, q=N_DECILES, labels=False, duplicates="drop")
        for decile in sorted(set(deciles)):
            mask = deciles == decile
            rows.append(
                {
                    "action": action.value,
                    "variance_decile": int(decile),
                    "mean_variance": float(variances[mask].mean()),
                    "mean_abs_error": float(abs_error[mask].mean()),
                    "n": int(mask.sum()),
                }
            )
    return pd.DataFrame(rows)


def pooled_variance_error_table(test_path: Path = DATA_DIR / "test.parquet") -> pd.DataFrame:
    """Global deciles across ALL actions pooled together, rather than one
    decile ranking per action. This matches how decision/autonomy_gate.py
    (Phase 6) will actually use the signal - it buckets decisions by
    uncertainty decile across the whole portfolio, not per action."""
    test_df = pd.read_parquet(test_path)
    all_probs, all_vars, all_labels = [], [], []
    for action in Action:
        probs, variances, labels = _ensemble_mean_and_variance(test_df, action)
        all_probs.append(probs)
        all_vars.append(variances)
        all_labels.append(labels)
    probs = np.concatenate(all_probs)
    variances = np.concatenate(all_vars)
    labels = np.concatenate(all_labels)
    abs_error = np.abs(probs - labels)

    deciles = pd.qcut(variances, q=N_DECILES, labels=False, duplicates="drop")
    rows = []
    for decile in sorted(set(deciles)):
        mask = deciles == decile
        rows.append(
            {
                "variance_decile": int(decile),
                "mean_variance": float(variances[mask].mean()),
                "mean_abs_error": float(abs_error[mask].mean()),
                "n": int(mask.sum()),
            }
        )
    return pd.DataFrame(rows)


def is_monotonic_ish(table: pd.DataFrame, action: str, min_spearman: float = 0.5) -> tuple[bool, float]:
    """Loose monotonicity check via Spearman rank correlation between
    variance decile and error, rather than counting adjacent-bin dips -
    with ~25-30 points per decile, local dips in a plateau are expected
    noise, not evidence against the overall trend."""
    sub = table[table["action"] == action].sort_values("variance_decile")
    corr, _ = spearmanr(sub["variance_decile"], sub["mean_abs_error"])
    return corr >= min_spearman, float(corr)


def plot_variance_vs_error(table: pd.DataFrame) -> None:
    fig, axes = plt.subplots(1, len(list(Action)), figsize=(18, 4.5), sharey=True)
    for ax, action in zip(axes, Action):
        sub = table[table["action"] == action.value].sort_values("variance_decile")
        ax.plot(sub["variance_decile"], sub["mean_abs_error"], "o-")
        ax.set_title(action.value)
        ax.set_xlabel("ensemble variance decile (low -> high)")
    axes[0].set_ylabel("mean absolute error")
    fig.suptitle("Uncertainty quality: variance decile vs error (test set)")
    fig.tight_layout()

    out_path = DATA_DIR / "uncertainty_variance_vs_error.png"
    fig.savefig(out_path, dpi=120)
    print(f"Saved {out_path}")


def main() -> None:
    table = variance_error_table()
    print("\n=== Variance decile vs mean absolute error (test set, per action) ===")
    print(table.to_string(index=False))

    print("\n=== Monotonic-ish check per action (Spearman corr, variance decile vs error) ===")
    for action in Action:
        ok, corr = is_monotonic_ish(table, action.value)
        print(f"  {action.value:26s} spearman={corr:.3f}  monotonic-ish={ok}")

    pooled = pooled_variance_error_table()
    pooled_corr, _ = spearmanr(pooled["variance_decile"], pooled["mean_abs_error"])
    print("\n=== Pooled (cross-action) variance decile vs error - the signal decision/autonomy_gate.py will use ===")
    print(pooled.to_string(index=False))
    print(f"\n  pooled spearman={pooled_corr:.3f}  monotonic-ish={pooled_corr >= 0.5}")

    plot_variance_vs_error(table)


if __name__ == "__main__":
    main()
