"""Causal Stage 1 observation preprocessing, distributed kernels, and waning priors.

All functions in this module operate strictly causally on data at or before
the forecast origin ``t_0``, preserving zero post-cutoff leakage and O(T)
complexity in series length T.
"""

from __future__ import annotations

import dataclasses
from typing import Optional, Tuple

import numpy as np
import pandas as pd


@dataclasses.dataclass(frozen=True)
class Stage1Config:
    """Configuration for stabilized Stage 1 observation and compartment proxies.

    When all fields keep their default values (``None`` / ``False`` / ``0.0``),
    :func:`~dynasir.models.constrained.reconstruction.reconstruct_latent_rates`
    reproduces ``dynasir`` version 1.1.0 bit-for-bit.
    """

    hampel_window: Optional[int] = None
    hampel_n_sigmas: float = 3.0
    weekday_adjust: bool = False
    weekday_trailing_weeks: int = 4
    recovery_kernel: Optional[Tuple[float, ...]] = None
    death_kernel: Optional[Tuple[float, ...]] = None
    waning_rate: float = 0.0


def causal_hampel_filter(
    increments: np.ndarray,
    window: int = 7,
    n_sigmas: float = 3.0,
) -> Tuple[np.ndarray, np.ndarray]:
    """Suppress administrative reporting spikes causally via trailing Hampel filtering.

    At each step ``t``, computes the local median ``m_t`` and median absolute
    deviation ``MAD_t`` over ``increments[max(0, t - window + 1) : t + 1]``.
    Upward spikes exceeding ``m_t + n_sigmas * scale_t`` (with a positive scale
    guard when ``MAD_t == 0`` following multi-week zero reporting) and negative
    revisions are clamped to ``max(m_t, 0.0)``.

    Returns:
        Tuple of ``(filtered_increments, obs_scales)`` where ``obs_scales >= 1.0``
        records the standardized spike magnitude at each step.
    """
    arr = np.asarray(increments, dtype=float).reshape(-1)
    n_obs = len(arr)
    if window < 1:
        raise ValueError(f"window must be at least 1, got {window}")
    if n_sigmas <= 0.0:
        raise ValueError(f"n_sigmas must be positive, got {n_sigmas}")

    filtered = arr.copy()
    scales = np.ones(n_obs, dtype=float)
    for t in range(n_obs):
        val = float(arr[t])
        start = max(0, t - window + 1)
        win_vals = np.maximum(arr[start : t + 1], 0.0)
        med = float(np.median(win_vals))
        mad = float(np.median(np.abs(win_vals - med)))
        hist_start = max(0, t - 4 * window)
        hist_mean = float(np.mean(np.maximum(arr[hist_start:t], 0.0))) if t > 0 else 0.0
        scale = max(1.4826 * mad, 0.25 * max(med, hist_mean), 1.0)
        if val < 0.0:
            filtered[t] = max(med, 0.0)
            scales[t] = max(1.0, abs(val - med) / scale)
        elif t >= 2 and val > med + n_sigmas * scale:
            if med <= 0.0 and hist_mean > 0.0:
                filtered[t] = hist_mean
            else:
                filtered[t] = max(med + n_sigmas * scale, 0.0)
            scales[t] = max(1.0, (val - med) / scale)
    return filtered, scales


def causal_weekday_factors(
    increments: np.ndarray,
    index: pd.DatetimeIndex,
    trailing_weeks: int = 4,
    min_factor: float = 0.15,
    max_factor: float = 3.5,
) -> Tuple[np.ndarray, np.ndarray]:
    """Estimate causal multiplicative weekday factors and deseasonalize daily counts.

    At each day ``t``, uses only ``increments[max(0, t - 7 * trailing_weeks + 1) : t + 1]``
    to estimate day-of-week multipliers normalized to unit weekly mean.
    Before 14 days of history are available, factors default to unity.

    Returns:
        Tuple of ``(deseasonalized_increments, origin_factors_7)`` where
        ``origin_factors_7`` holds the seven multipliers indexed by
        ``pandas.DatetimeIndex.dayofweek`` (Monday=0 through Sunday=6) at the
        final observation.
    """
    arr = np.asarray(increments, dtype=float).reshape(-1)
    n_obs = len(arr)
    if len(index) != n_obs:
        raise ValueError("increments and index must have equal length")
    if trailing_weeks < 1:
        raise ValueError(f"trailing_weeks must be at least 1, got {trailing_weeks}")

    dow = index.dayofweek.to_numpy(dtype=int)
    deseas = arr.copy()
    factors_origin = np.ones(7, dtype=float)
    win_len = 7 * trailing_weeks

    for t in range(n_obs):
        if t < 13:
            factors = np.ones(7, dtype=float)
        else:
            start = max(0, t - win_len + 1)
            sub_vals = np.maximum(arr[start : t + 1], 0.0)
            sub_dow = dow[start : t + 1]
            overall = float(np.mean(sub_vals))
            if overall <= 0.0:
                factors = np.ones(7, dtype=float)
            else:
                factors = np.ones(7, dtype=float)
                for d in range(7):
                    mask = sub_dow == d
                    if mask.any():
                        factors[d] = float(np.mean(sub_vals[mask])) / overall
                factors = np.clip(factors, min_factor, max_factor)
                factors = factors / float(np.mean(factors))
        deseas[t] = arr[t] / max(float(factors[dow[t]]), min_factor)
        if t == n_obs - 1:
            factors_origin = factors
    return deseas, factors_origin


def reseasonalize_daily_forecast(
    values: np.ndarray,
    forecast_index: pd.DatetimeIndex,
    origin_factors: np.ndarray,
) -> np.ndarray:
    """Multiply deseasonalized daily forecasts by origin weekday factors."""
    factors = np.asarray(origin_factors, dtype=float).reshape(7)
    dow = forecast_index.dayofweek.to_numpy(dtype=int)
    mult = factors[dow]
    arr = np.asarray(values, dtype=float)
    if arr.ndim == 1:
        return arr * mult
    if arr.ndim == 2:
        return arr * mult[None, :]
    raise ValueError(f"Expected 1D or 2D forecast array, got shape {arr.shape}")


def make_erlang_kernel(
    mean_steps: float,
    shape_k: int = 4,
    max_lag: Optional[int] = None,
) -> np.ndarray:
    """Construct a normalized causal discrete Erlang delay kernel over lags 1..U."""
    if mean_steps <= 0.0:
        raise ValueError(f"mean_steps must be positive, got {mean_steps}")
    if shape_k < 1:
        raise ValueError(f"shape_k must be at least 1, got {shape_k}")
    u_max = (
        int(max_lag)
        if max_lag is not None
        else max(int(round(3.5 * mean_steps)), shape_k + 1)
    )
    if u_max < 1:
        raise ValueError(f"max_lag must be at least 1, got {u_max}")
    lags = np.arange(1, u_max + 1, dtype=float)
    theta = float(mean_steps) / float(shape_k)
    log_w = (float(shape_k) - 1.0) * np.log(lags) - lags / theta
    log_w -= float(np.max(log_w))
    weights = np.exp(log_w)
    weights /= float(np.sum(weights))
    return weights


def causal_delay_convolve(series: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    """Compute causal convolution sum_{u=1}^U kernel[u - 1] * series[t - u] in O(T U)."""
    arr = np.asarray(series, dtype=float).reshape(-1)
    w = np.asarray(kernel, dtype=float).reshape(-1)
    n_obs = len(arr)
    out = np.zeros(n_obs, dtype=float)
    for lag_idx, weight in enumerate(w, start=1):
        if lag_idx >= n_obs:
            break
        if weight != 0.0:
            out[lag_idx:] += float(weight) * arr[: n_obs - lag_idx]
    return out
