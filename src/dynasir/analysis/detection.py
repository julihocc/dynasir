"""Outbreak detection utilities for epidemiological surveillance and forecasts."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Union

import numpy as np
import pandas as pd

ALERT_COLUMNS = [
    "start_date",
    "end_date",
    "duration",
    "peak_date",
    "peak_value",
    "trigger",
    "severity",
]


def _sustained_runs(mask: np.ndarray, min_length: int) -> np.ndarray:
    """Flag all positions belonging to contiguous True runs of length >= min_length."""
    flagged = np.zeros(len(mask), dtype=bool)
    n = len(mask)
    idx = 0
    while idx < n:
        if not mask[idx]:
            idx += 1
            continue
        end = idx
        while end < n and mask[end]:
            end += 1
        if (end - idx) >= min_length:
            flagged[idx:end] = True
        idx = end
    return flagged


def _classify_severity(
    peak_value: float,
    threshold: Optional[float],
    peak_r0: Optional[float],
    n_triggers: int,
) -> str:
    """Map episode intensity to a deterministic categorical severity."""
    if threshold is not None and threshold > 0.0:
        ratio = peak_value / threshold
        if ratio < 1.5:
            return "low"
        if ratio < 3.0:
            return "moderate"
        if ratio < 5.0:
            return "high"
        return "critical"

    if peak_r0 is not None and math.isfinite(peak_r0):
        if peak_r0 < 1.5:
            return "low"
        if peak_r0 < 2.5:
            return "moderate"
        if peak_r0 < 4.0:
            return "high"
        return "critical"

    if n_triggers >= 3:
        return "high"
    if n_triggers == 2:
        return "moderate"
    return "low"


def detect_outbreaks(
    data: Union[pd.DataFrame, pd.Series],
    threshold: Optional[float] = None,
    r0_threshold: float = 1.0,
    r0_consecutive_periods: int = 3,
    acceleration_threshold: Optional[float] = None,
    column: str = "I",
    r0_column: str = "R0",
    r0_series: Optional[pd.Series] = None,
) -> pd.DataFrame:
    """Detect contiguous outbreak episodes from incidence, R0, and acceleration.

    Args:
        data: Surveillance or forecast DataFrame (containing ``column``) or
            a 1D Series of case counts.
        threshold: Optional non-negative static case threshold. Periods with
            ``value > threshold`` are flagged.
        r0_threshold: Reproduction number threshold for sustained growth
            detection (default ``1.0``). Used when ``r0_series`` is provided or
            ``r0_column`` is present in ``data``.
        r0_consecutive_periods: Minimum number of consecutive periods with
            ``R0 > r0_threshold`` required to raise an alert (default ``3``).
        acceleration_threshold: Optional discrete acceleration threshold on
            ``Delta^2 x_t`` (requires positive growth ``Delta x_t > 0``).
        column: Column name to inspect when ``data`` is a DataFrame.
        r0_column: Optional column name for ``R0`` in ``data``.
        r0_series: Optional external ``R0`` Series aligned to ``data.index``.

    Returns:
        DataFrame with columns ``ALERT_COLUMNS`` describing each contiguous
        outbreak episode.
    """
    if (
        isinstance(r0_consecutive_periods, bool)
        or not isinstance(r0_consecutive_periods, (int, np.integer))
        or int(r0_consecutive_periods) < 1
    ):
        raise ValueError(
            f"r0_consecutive_periods must be an integer >= 1, got {r0_consecutive_periods!r}"
        )
    r0_min_len = int(r0_consecutive_periods)

    if threshold is not None:
        if isinstance(threshold, bool) or not isinstance(
            threshold, (int, float, np.number)
        ):
            raise ValueError(f"threshold must be a finite number, got {threshold!r}")
        threshold_val: Optional[float] = float(threshold)
        if not math.isfinite(threshold_val) or threshold_val < 0.0:
            raise ValueError(
                f"threshold must be finite and non-negative, got {threshold_val!r}"
            )
    else:
        threshold_val = None

    if isinstance(data, pd.DataFrame):
        if column not in data.columns:
            raise KeyError(f"Column {column!r} not found in data")
        values = data[column].astype(float)
        r0_vals_series = (
            r0_series
            if r0_series is not None
            else (data[r0_column] if r0_column in data.columns else None)
        )
    elif isinstance(data, pd.Series):
        values = data.astype(float)
        r0_vals_series = r0_series
    else:
        raise TypeError("data must be a pandas DataFrame or Series")

    if len(values) == 0:
        return pd.DataFrame(columns=ALERT_COLUMNS)

    vals_arr = values.to_numpy(dtype=float)
    n = len(vals_arr)

    threshold_mask = (
        (np.isfinite(vals_arr) & (vals_arr > threshold_val))
        if threshold_val is not None
        else np.zeros(n, dtype=bool)
    )

    if r0_vals_series is not None:
        aligned_r0 = r0_vals_series.reindex(values.index).to_numpy(dtype=float)
        raw_r0_mask = np.isfinite(aligned_r0) & (aligned_r0 > float(r0_threshold))
        r0_mask = _sustained_runs(raw_r0_mask, r0_min_len)
    else:
        aligned_r0 = None
        r0_mask = np.zeros(n, dtype=bool)

    if acceleration_threshold is not None:
        d1 = values.diff().to_numpy(dtype=float)
        d2 = values.diff().diff().to_numpy(dtype=float)
        accel_mask = (
            np.isfinite(d1)
            & np.isfinite(d2)
            & (d1 > 0.0)
            & (d2 > float(acceleration_threshold))
        )
    else:
        accel_mask = np.zeros(n, dtype=bool)

    combined = threshold_mask | r0_mask | accel_mask
    if not combined.any():
        return pd.DataFrame(columns=ALERT_COLUMNS)

    rows: List[Dict[str, Any]] = []
    idx = 0
    index = values.index
    while idx < n:
        if not combined[idx]:
            idx += 1
            continue
        end = idx
        while end < n and combined[end]:
            end += 1

        ep_slice = slice(idx, end)
        ep_vals = vals_arr[ep_slice]
        rel_peak = int(np.nanargmax(ep_vals)) if np.isfinite(ep_vals).any() else 0
        peak_pos = idx + rel_peak

        triggers: List[str] = []
        if accel_mask[ep_slice].any():
            triggers.append("acceleration")
        if r0_mask[ep_slice].any():
            triggers.append("r0")
        if threshold_mask[ep_slice].any():
            triggers.append("threshold")
        triggers.sort()

        peak_r0: Optional[float] = None
        if aligned_r0 is not None and np.isfinite(aligned_r0[ep_slice]).any():
            peak_r0 = float(np.nanmax(aligned_r0[ep_slice]))

        peak_val = float(vals_arr[peak_pos])
        rows.append(
            {
                "start_date": index[idx],
                "end_date": index[end - 1],
                "duration": int(end - idx),
                "peak_date": index[peak_pos],
                "peak_value": peak_val,
                "trigger": ",".join(triggers),
                "severity": _classify_severity(
                    peak_value=peak_val,
                    threshold=threshold_val,
                    peak_r0=peak_r0,
                    n_triggers=len(triggers),
                ),
            }
        )
        idx = end

    return pd.DataFrame(rows, columns=ALERT_COLUMNS)
