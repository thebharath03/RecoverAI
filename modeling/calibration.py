"""Calibration evaluation of P(success), kept SEPARATE from uncertainty
quality (modeling/uncertainty.py) - do not merge into one chart.

Evaluated on data/test.parquet: out-of-sample for every one of the 5
fold-models (none of them ever saw test rows during training), and drawn
from the Phase 2 shifted distribution, so this is an honest out-of-
distribution calibration check, not a train-set re-fit.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from env.simulator import Action
from modeling.predict import _load_fold_models
from modeling.features import FEATURE_COLUMNS, prepare_frame

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
# Quantile bins rather than fixed-width: with ~250-290 test rows per action,
# fixed-width bins leave some nearly empty and whipsaw the diagram. Equal-
# count bins keep each point's contribution to the diagram comparable.
N_BINS = 8


def _ensemble_mean_predictions(test_df: pd.DataFrame, action: Action) -> tuple[np.ndarray, np.ndarray]:
    action_df = prepare_frame(test_df[test_df["action"] == action.value])
    X = action_df[FEATURE_COLUMNS]
    y = action_df["success"].astype(int).to_numpy()

    models = _load_fold_models(action)
    fold_probs = np.stack([m.predict_proba(X)[:, 1] for m in models], axis=0)
    mean_probs = fold_probs.mean(axis=0)
    return mean_probs, y


def brier_score(probs: np.ndarray, labels: np.ndarray) -> float:
    return float(np.mean((probs - labels) ** 2))


def _quantile_bin_indices(probs: np.ndarray, n_bins: int) -> np.ndarray:
    return pd.qcut(probs, q=n_bins, labels=False, duplicates="drop")


def expected_calibration_error(probs: np.ndarray, labels: np.ndarray, n_bins: int = N_BINS) -> float:
    bins = _quantile_bin_indices(probs, n_bins)
    ece = 0.0
    n = len(probs)
    for b in sorted(set(bins)):
        mask = bins == b
        bin_conf = probs[mask].mean()
        bin_acc = labels[mask].mean()
        ece += (mask.sum() / n) * abs(bin_acc - bin_conf)
    return float(ece)


def reliability_curve(probs: np.ndarray, labels: np.ndarray, n_bins: int = N_BINS) -> tuple[np.ndarray, np.ndarray]:
    bins = _quantile_bin_indices(probs, n_bins)
    bin_confs, bin_accs = [], []
    for b in sorted(set(bins)):
        mask = bins == b
        bin_confs.append(probs[mask].mean())
        bin_accs.append(labels[mask].mean())
    return np.array(bin_confs), np.array(bin_accs)


def evaluate_all(test_path: Path = DATA_DIR / "test.parquet") -> dict:
    test_df = pd.read_parquet(test_path)
    results = {}
    for action in Action:
        probs, labels = _ensemble_mean_predictions(test_df, action)
        results[action.value] = {
            "brier": brier_score(probs, labels),
            "ece": expected_calibration_error(probs, labels),
            "n": len(probs),
        }
    return results


def plot_reliability_diagrams(test_path: Path = DATA_DIR / "test.parquet") -> None:
    test_df = pd.read_parquet(test_path)
    fig, axes = plt.subplots(1, len(list(Action)), figsize=(18, 4.5), sharey=True)

    for ax, action in zip(axes, Action):
        probs, labels = _ensemble_mean_predictions(test_df, action)
        confs, accs = reliability_curve(probs, labels)
        ax.plot([0, 1], [0, 1], "k--", alpha=0.4, label="perfect calibration")
        ax.plot(confs, accs, "o-", label="observed")
        ax.set_title(f"{action.value}\nBrier={brier_score(probs, labels):.3f}  ECE={expected_calibration_error(probs, labels):.3f}")
        ax.set_xlabel("predicted P(success)")
        ax.set_xlim(0, 1)
        ax.set_ylim(0, 1)

    axes[0].set_ylabel("observed success rate")
    axes[0].legend(fontsize=8)
    fig.suptitle("Calibration (test set, out-of-sample)")
    fig.tight_layout()

    out_path = DATA_DIR / "calibration_reliability_diagrams.png"
    fig.savefig(out_path, dpi=120)
    print(f"Saved {out_path}")


def main() -> None:
    results = evaluate_all()
    print("\n=== Calibration (test set) ===")
    for action, metrics in results.items():
        print(f"  {action:26s} brier={metrics['brier']:.4f}  ece={metrics['ece']:.4f}  n={metrics['n']}")
    plot_reliability_diagrams()


if __name__ == "__main__":
    main()
