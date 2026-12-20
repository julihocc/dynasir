"""Conformal calibration and proper scoring of predictive intervals.

Notation: ``y`` is an observed incident count, ``a`` is the miscoverage
level of a central ``1 - a`` interval (``a`` is not the infection rate
``alpha(t)``), and ``J`` is the number of interval levels in the weighted
interval score.

Calibration works on the ``log(1 + y)`` scale. For a forecast issued at an
origin ``t_k`` with horizon ``h``, the calibration set must contain only
forecasts whose target date is at or before ``t_k`` (see
:func:`causal_calibration_mask`), so every calibration outcome was observed
when the forecast is issued.

- Split conformal: scores ``|log1p(y_j) - log1p(point_j)|``; the interval is
  ``expm1(log1p(point) -/+ q)``.
- Conformalized quantile regression (CQR): scores
  ``max(log1p(L_j) - log1p(y_j), log1p(y_j) - log1p(U_j))``; a positive
  ``q`` widens the model interval ``[L, U]`` and a negative ``q`` narrows it.

Here ``q`` is the finite-sample conformal quantile of the scores: the
``ceil((n + 1)(1 - a))``-th smallest of ``n`` scores. When that rank exceeds
``n`` no finite interval has the nominal guarantee and the interval is
``[0, inf)``. The guarantee assumes exchangeable scores; it does not hold
when the calibration scores come from a calmer period than the test scores.
"""

from __future__ import annotations

import math
from typing import Dict, Sequence, Tuple, Union

import numpy as np
import pandas as pd

ArrayLike = Union[np.ndarray, Sequence[float], float]


def _log1p_pos(x: ArrayLike) -> np.ndarray:
    return np.log1p(np.maximum(np.asarray(x, dtype=float), 0.0))


def _check_alpha(alpha: float) -> float:
    if not 0.0 < float(alpha) < 1.0:
        raise ValueError(f"alpha must be in (0, 1), got {alpha}")
    return float(alpha)


def _no_nan(name: str, x: ArrayLike) -> np.ndarray:
    arr = np.asarray(x, dtype=float)
    if np.isnan(arr).any():
        raise ValueError(f"{name} contains NaN")
    return arr


def _calibration_arrays(**arrays: ArrayLike) -> Dict[str, np.ndarray]:
    """Flatten calibration inputs to 1-D, reject NaN and check equal lengths."""
    out = {name: _no_nan(name, x).reshape(-1) for name, x in arrays.items()}
    lengths = {name: arr.size for name, arr in out.items()}
    if len(set(lengths.values())) > 1:
        raise ValueError(f"Calibration inputs differ in length: {lengths}")
    return out


def conformal_quantile(scores: ArrayLike, alpha: float) -> float:
    """Finite-sample conformal quantile of calibration scores.

    Input: ``n`` calibration scores and the miscoverage level ``a``.
    Output: the ``ceil((n + 1)(1 - a))``-th smallest score, or ``+inf`` when
    that rank exceeds ``n`` (fewer than ``1/a - 1`` scores).
    """
    _check_alpha(alpha)
    s = np.sort(_no_nan("scores", scores).reshape(-1))
    n = len(s)
    tol = 12.0 * float(np.finfo(float).eps) * float(n + 1)
    rank = int(math.ceil((n + 1) * (1.0 - float(alpha)) - tol))
    if n == 0 or rank > n:
        return math.inf
    return float(s[max(rank, 1) - 1])


def split_conformal_interval(
    point: float, calib_point: ArrayLike, calib_obs: ArrayLike, alpha: float
) -> Tuple[float, float]:
    """Split-conformal interval around a point forecast on the log(1 + y) scale.

    Input: the point forecast to calibrate, the point forecasts and observed
    values of the calibration set, and ``a``. Output: ``(lower, upper)`` with
    the lower bound clipped at zero, or ``(0, inf)`` when the calibration set
    is too small for level ``a``.
    """
    cal = _calibration_arrays(calib_point=calib_point, calib_obs=calib_obs)
    scores = np.abs(_log1p_pos(cal["calib_obs"]) - _log1p_pos(cal["calib_point"]))
    q = conformal_quantile(scores, alpha)
    center = float(_log1p_pos(_no_nan("point", point)))
    if not math.isfinite(q):
        return 0.0, math.inf
    return max(float(np.expm1(center - q)), 0.0), float(np.expm1(center + q))


def cqr_interval(
    lower: float,
    upper: float,
    calib_lower: ArrayLike,
    calib_upper: ArrayLike,
    calib_obs: ArrayLike,
    alpha: float,
) -> Tuple[float, float]:
    """Conformalized quantile regression on the log(1 + y) scale.

    Input: the model interval ``[lower, upper]`` to calibrate, the model
    intervals and observed values of the calibration set, and ``a``. Output:
    the calibrated ``(lower, upper)``. If narrowing makes the bounds cross,
    the interval collapses to their log-scale midpoint; ``(0, inf)`` when the
    calibration set is too small for level ``a``.
    """
    cal = _calibration_arrays(
        calib_lower=calib_lower, calib_upper=calib_upper, calib_obs=calib_obs
    )
    ly = _log1p_pos(cal["calib_obs"])
    scores = np.maximum(
        _log1p_pos(cal["calib_lower"]) - ly, ly - _log1p_pos(cal["calib_upper"])
    )
    q = conformal_quantile(scores, alpha)
    if not math.isfinite(q):
        return 0.0, math.inf
    lo_log = float(_log1p_pos(_no_nan("lower", lower))) - q
    hi_log = float(_log1p_pos(_no_nan("upper", upper))) + q
    if lo_log > hi_log:
        lo_log = hi_log = 0.5 * (lo_log + hi_log)
    return max(float(np.expm1(lo_log)), 0.0), max(float(np.expm1(hi_log)), 0.0)


def causal_calibration_mask(target_dates: Sequence, origin) -> np.ndarray:
    """Which past forecasts may calibrate a forecast issued at ``origin``.

    Input: the target dates of candidate calibration forecasts (one horizon)
    and the origin date ``t_k`` of the forecast to calibrate. Output: a
    boolean array that is ``True`` where the target date is at or before
    ``t_k``, so the outcome was observed when the forecast is issued.
    """
    dates = pd.DatetimeIndex(pd.to_datetime(list(target_dates)))
    return np.asarray(dates <= pd.Timestamp(origin), dtype=bool)


def nest_central_intervals(
    median: float, bounds: Dict[float, Tuple[float, float]]
) -> Dict[float, Tuple[float, float]]:
    """Make separately calibrated central intervals nested around the median.

    Each level is calibrated on its own, so a wider nominal level can come out
    narrower than an inner one. Input: the predictive median and a map from
    ``a`` to ``(lower, upper)``. Output: the same map with every interval
    extended, from the innermost (largest ``a``) outwards, so that
    ``lower_wide <= lower_narrow <= median <= upper_narrow <= upper_wide``.
    """
    for alpha in bounds:
        _check_alpha(alpha)
    inner_lo = inner_hi = float(median)
    nested: Dict[float, Tuple[float, float]] = {}
    for alpha in sorted(bounds, reverse=True):
        lo, hi = bounds[alpha]
        inner_lo = min(float(lo), inner_lo)
        inner_hi = max(float(hi), inner_hi)
        nested[alpha] = (inner_lo, inner_hi)
    return {alpha: nested[alpha] for alpha in bounds}


def interval_score(
    lower: ArrayLike, upper: ArrayLike, obs: ArrayLike, alpha: float
) -> np.ndarray:
    """Interval (Winkler) score of a central ``1 - a`` interval; lower is better.

    ``IS_a = (U - L) + (2 / a) (L - y)_+ + (2 / a) (y - U)_+``.
    """
    alpha = _check_alpha(alpha)
    lower = np.asarray(lower, dtype=float)
    upper = np.asarray(upper, dtype=float)
    obs = np.asarray(obs, dtype=float)
    return (
        (upper - lower)
        + (2.0 / alpha) * np.maximum(lower - obs, 0.0)
        + (2.0 / alpha) * np.maximum(obs - upper, 0.0)
    )


def weighted_interval_score(
    median: ArrayLike,
    bounds: Dict[float, Tuple[ArrayLike, ArrayLike]],
    obs: ArrayLike,
) -> np.ndarray:
    """Weighted interval score with the median and ``J`` central intervals.

    ``WIS = (0.5 |y - m| + sum_j (a_j / 2) IS_{a_j}) / (J + 0.5)``, where
    ``bounds`` maps each ``a_j`` to its ``(lower, upper)`` arrays.
    """
    for alpha in bounds:
        _check_alpha(alpha)
    obs = np.asarray(obs, dtype=float)
    total = 0.5 * np.abs(obs - np.asarray(median, dtype=float))
    for alpha, (lo, hi) in bounds.items():
        total = total + (alpha / 2.0) * interval_score(lo, hi, obs, alpha)
    return total / (len(bounds) + 0.5)


def empirical_coverage(lower: ArrayLike, upper: ArrayLike, obs: ArrayLike) -> float:
    """Share of observations inside their closed interval ``[lower, upper]``.

    ``NaN`` in any input raises ``ValueError`` rather than counting as a miss.
    """
    lower = _no_nan("lower", lower)
    upper = _no_nan("upper", upper)
    obs = _no_nan("obs", obs)
    if obs.size == 0:
        raise ValueError("No observations to score")
    return float(np.mean((obs >= lower) & (obs <= upper)))


def weighted_conformal_quantile(
    scores: ArrayLike, weights: ArrayLike, alpha: float
) -> float:
    """Non-exchangeable weighted conformal quantile (Barber et al., 2023).

    Normalizes weights ``w_j in [0, 1]`` by ``1 + sum_j w_j`` with point mass
    ``1 / (1 + sum_j w_j)`` at ``+inf``, returning the smallest score whose
    cumulative normalized weight reaches ``1 - alpha``.
    """
    _check_alpha(alpha)
    s = _no_nan("scores", scores).reshape(-1)
    w = _no_nan("weights", weights).reshape(-1)
    if len(s) != len(w):
        raise ValueError("scores and weights must have equal length")
    if len(s) == 0:
        return math.inf
    if np.any(w < 0.0):
        raise ValueError("weights must be non-negative")
    total_w = float(np.sum(w))
    if total_w <= 0.0:
        return math.inf
    denom = total_w + 1.0
    if total_w / denom < 1.0 - float(alpha):
        return math.inf
    order = np.argsort(s, kind="mergesort")
    cum_w = np.cumsum(w[order]) / denom
    idx = int(np.searchsorted(cum_w, 1.0 - float(alpha) - 1e-12, side="left"))
    idx = min(idx, len(order) - 1)
    return float(s[order[idx]])


def weighted_cqr_interval(
    lower: float,
    upper: float,
    calib_lower: ArrayLike,
    calib_upper: ArrayLike,
    calib_obs: ArrayLike,
    weights: ArrayLike,
    alpha: float,
) -> Tuple[float, float]:
    """Non-exchangeable weighted CQR interval on the ``log(1 + y)`` scale."""
    cal = _calibration_arrays(
        calib_lower=calib_lower,
        calib_upper=calib_upper,
        calib_obs=calib_obs,
        weights=weights,
    )
    ly = _log1p_pos(cal["calib_obs"])
    scores = np.maximum(
        _log1p_pos(cal["calib_lower"]) - ly, ly - _log1p_pos(cal["calib_upper"])
    )
    q = weighted_conformal_quantile(scores, cal["weights"], alpha)
    if not math.isfinite(q):
        return 0.0, math.inf
    lo_log = float(_log1p_pos(_no_nan("lower", lower))) - q
    hi_log = float(_log1p_pos(_no_nan("upper", upper))) + q
    if lo_log > hi_log:
        lo_log = hi_log = 0.5 * (lo_log + hi_log)
    return max(float(np.expm1(lo_log)), 0.0), max(float(np.expm1(hi_log)), 0.0)


def conformal_pid_calibrate(
    pred_lower: ArrayLike,
    pred_upper: ArrayLike,
    obs: ArrayLike,
    origin_dates: Sequence,
    target_dates: Sequence,
    alpha: float,
    decay: float = 0.90,
    lr: float = 0.12,
    ki: float = 0.04,
    integral_cap: float = 1.5,
    min_calib: int = 5,
) -> Tuple[np.ndarray, np.ndarray]:
    """Horizon-specific causal Conformal PID Control on ``log(1 + y)`` CQR scores.

    Iterates sequentially over origins ``k = 0, ..., K - 1`` for one fixed
    horizon step. At origin ``k``, only past forecasts with
    ``target_dates[j] <= origin_dates[k]`` enter the scorecaster (exponentially
    weighted conformal quantile) and the Proportional-Integral feedback state,
    guaranteeing zero look-ahead leakage.
    """
    _check_alpha(alpha)
    lo_arr = _no_nan("pred_lower", pred_lower).reshape(-1)
    hi_arr = _no_nan("pred_upper", pred_upper).reshape(-1)
    y_arr = _no_nan("obs", obs).reshape(-1)
    n_obs = len(y_arr)
    if not (
        len(lo_arr) == len(hi_arr) == len(origin_dates) == len(target_dates) == n_obs
    ):
        raise ValueError("All Conformal PID inputs must have equal length")

    orig_ts = pd.DatetimeIndex(pd.to_datetime(list(origin_dates)))
    targ_ts = pd.DatetimeIndex(pd.to_datetime(list(target_dates)))

    ly = _log1p_pos(y_arr)
    l_lo = _log1p_pos(lo_arr)
    l_hi = _log1p_pos(hi_arr)
    scores = np.maximum(l_lo - ly, ly - l_hi)

    cal_lo = np.empty(n_obs, dtype=float)
    cal_hi = np.empty(n_obs, dtype=float)
    err_hist = np.zeros(n_obs, dtype=float)
    resolved = np.zeros(n_obs, dtype=bool)
    p_state = 0.0
    cum_err = 0.0

    for k in range(n_obs):
        origin_k = orig_ts[k]
        # Update proportional-integral state from origins newly resolved by origin_k
        for j in range(k):
            if not resolved[j] and targ_ts[j] <= origin_k:
                resolved[j] = True
                miss = 1.0 if (y_arr[j] < cal_lo[j] or y_arr[j] > cal_hi[j]) else 0.0
                err_hist[j] = miss
                diff_err = miss - float(alpha)
                p_state += float(lr) * diff_err
                cum_err = float(
                    np.clip(cum_err + diff_err, -integral_cap, integral_cap)
                )

        avail = np.where(resolved[:k])[0]
        if len(avail) >= min_calib:
            ages = (k - 1) - avail
            weights = np.power(float(decay), ages)
            q_hat = weighted_conformal_quantile(scores[avail], weights, alpha)
            if not math.isfinite(q_hat):
                q_hat = float(np.quantile(scores[avail], min(1.0 - float(alpha), 0.99)))
            q_pid = q_hat + p_state + float(ki) * cum_err
            lo_k = l_lo[k] - q_pid
            hi_k = l_hi[k] + q_pid
            if lo_k > hi_k:
                lo_k = hi_k = 0.5 * (lo_k + hi_k)
            cal_lo[k] = max(float(np.expm1(lo_k)), 0.0)
            cal_hi[k] = max(float(np.expm1(hi_k)), 0.0)
        else:
            # Cold-start: preserve three-layer model interval while feedback initializes
            cal_lo[k] = max(float(lo_arr[k]), 0.0)
            cal_hi[k] = max(float(hi_arr[k]), cal_lo[k])

    return cal_lo, cal_hi
