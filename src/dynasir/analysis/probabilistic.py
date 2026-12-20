"""Model-agnostic probabilistic outbreak metrics on Monte Carlo path ensembles."""

from __future__ import annotations

import math
from typing import Any, Dict, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

DEFAULT_PROBABILISTIC_QUANTILES = (0.05, 0.25, 0.50, 0.75, 0.95)
DEFAULT_PROBABILISTIC_METRICS = (
    "outbreak_probability",
    "outbreak_size_quantiles",
    "time_to_elimination",
)


def _validate_paths_2d(paths: np.ndarray, name: str = "paths") -> np.ndarray:
    arr = np.asarray(paths, dtype=float)
    if arr.ndim != 2 or arr.shape[0] < 1 or arr.shape[1] < 1:
        raise ValueError(
            f"{name} must be a non-empty 2D array (n_simulations, steps), got {arr.shape}"
        )
    return arr


def _quantile_key(level: float) -> str:
    pct = level * 100.0
    if abs(pct - round(pct)) < 1e-9:
        return f"q{int(round(pct)):02d}"
    return f"q{pct:g}"


def compute_outbreak_probability(
    paths: np.ndarray,
    index: pd.DatetimeIndex,
    threshold: float,
) -> Tuple[pd.Series, float]:
    """Compute per-step and horizon outbreak exceedance probabilities.

    Args:
        paths: Simulated compartment paths of shape ``(n_simulations, steps)``.
        index: Forecast index of length ``steps``.
        threshold: Non-negative finite case threshold ``tau``.

    Returns:
        Tuple of ``(per_step_series, any_outbreak_probability)`` where
        ``per_step_series[h] = P(Y_{m, h} > threshold)`` and
        ``any_outbreak_probability = P(max_h Y_{m, h} > threshold)``.
    """
    arr = _validate_paths_2d(paths, "paths")
    if len(index) != arr.shape[1]:
        raise ValueError(
            f"index length ({len(index)}) must match steps ({arr.shape[1]})"
        )
    if isinstance(threshold, bool) or not isinstance(
        threshold, (int, float, np.number)
    ):
        raise ValueError(f"threshold must be a finite number, got {threshold!r}")
    tau = float(threshold)
    if not math.isfinite(tau) or tau < 0.0:
        raise ValueError(f"threshold must be finite and non-negative, got {tau!r}")

    per_step = np.mean(arr > tau, axis=0)
    any_prob = float(np.mean(np.max(arr, axis=1) > tau))
    series = pd.Series(per_step, index=index, name="outbreak_probability")
    return series, any_prob


def compute_outbreak_size_quantiles(
    paths: np.ndarray,
    quantiles: Sequence[float] = DEFAULT_PROBABILISTIC_QUANTILES,
    statistic: str = "peak",
) -> Dict[str, float]:
    """Compute empirical quantiles of simulated outbreak size across paths.

    Args:
        paths: Simulated compartment paths of shape ``(n_simulations, steps)``.
        quantiles: Quantile levels in ``[0, 1]``.
        statistic: ``"peak"`` (per-path maximum) or ``"total"`` (per-path sum).

    Returns:
        Dictionary mapping quantile labels (for example ``"q05"``, ``"q50"``,
        ``"q95"``) to float values.
    """
    arr = _validate_paths_2d(paths, "paths")
    if statistic == "peak":
        sizes = np.max(arr, axis=1)
    elif statistic == "total":
        sizes = np.sum(arr, axis=1)
    else:
        raise ValueError(f"statistic must be 'peak' or 'total', got {statistic!r}")

    levels = [float(q) for q in quantiles]
    if not levels or any(q < 0.0 or q > 1.0 for q in levels):
        raise ValueError("quantiles must be a non-empty sequence in [0, 1]")

    q_vals = np.quantile(sizes, levels)
    return {_quantile_key(q): float(v) for q, v in zip(levels, q_vals)}


def compute_time_to_elimination(
    r0_paths: np.ndarray,
    r0_threshold: float = 1.0,
    sustained_periods: int = 1,
) -> Dict[str, Any]:
    """Compute time-to-elimination statistics from simulated R0 paths.

    Elimination on path ``m`` occurs at the earliest 1-based step ``h`` where
    ``R0[m, h - 1 : h - 1 + sustained_periods] < r0_threshold`` holds for every
    step in the sustained window.
    """
    arr = _validate_paths_2d(r0_paths, "r0_paths")
    if (
        isinstance(sustained_periods, bool)
        or not isinstance(sustained_periods, (int, np.integer))
        or int(sustained_periods) < 1
    ):
        raise ValueError(
            f"sustained_periods must be an integer >= 1, got {sustained_periods!r}"
        )
    s_len = int(sustained_periods)
    n_paths, steps = arr.shape
    r0_th = float(r0_threshold)

    elim_steps = []
    if s_len <= steps:
        below = np.isfinite(arr) & (arr < r0_th)
        for m in range(n_paths):
            row = below[m]
            for h in range(steps - s_len + 1):
                if row[h : h + s_len].all():
                    elim_steps.append(h + 1)
                    break

    elim_prob = float(len(elim_steps) / n_paths)
    if not elim_steps:
        return {
            "elimination_probability": elim_prob,
            "median_steps": None,
            "mean_steps": None,
            "quantiles": {},
        }

    steps_arr = np.asarray(elim_steps, dtype=float)
    q_vals = np.quantile(steps_arr, DEFAULT_PROBABILISTIC_QUANTILES)
    return {
        "elimination_probability": elim_prob,
        "median_steps": float(np.median(steps_arr)),
        "mean_steps": float(np.mean(steps_arr)),
        "quantiles": {
            _quantile_key(q): float(v)
            for q, v in zip(DEFAULT_PROBABILISTIC_QUANTILES, q_vals)
        },
    }


def summarize_probabilistic_paths(
    paths: np.ndarray,
    index: pd.DatetimeIndex,
    r0_paths: Optional[np.ndarray] = None,
    output_metrics: Optional[Sequence[str]] = None,
    outbreak_threshold: float = 200.0,
    r0_threshold: float = 1.0,
    sustained_periods: int = 1,
    size_statistic: str = "peak",
) -> Dict[str, Any]:
    """Compute requested probabilistic outbreak metrics from simulated paths."""
    metrics = (
        list(DEFAULT_PROBABILISTIC_METRICS)
        if output_metrics is None
        else list(output_metrics)
    )
    summary: Dict[str, Any] = {}

    if "outbreak_probability" in metrics:
        per_step, any_prob = compute_outbreak_probability(
            paths, index=index, threshold=outbreak_threshold
        )
        summary["outbreak_probability"] = per_step
        summary["any_outbreak_probability"] = any_prob

    if "outbreak_size_quantiles" in metrics:
        summary["outbreak_size_quantiles"] = compute_outbreak_size_quantiles(
            paths, statistic=size_statistic
        )

    if "time_to_elimination" in metrics:
        if r0_paths is None:
            raise ValueError(
                "r0_paths must be provided when 'time_to_elimination' is requested"
            )
        summary["time_to_elimination"] = compute_time_to_elimination(
            r0_paths,
            r0_threshold=r0_threshold,
            sustained_periods=sustained_periods,
        )

    return summary
