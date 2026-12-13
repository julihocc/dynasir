"""Bounded transforms and the stick-breaking map for constrained removal rates.

The removal rates of the discrete SIRD recursion are the recovery rate
``beta(t) = dR(t) / I(t)`` and the death rate ``gamma(t) = dD(t) / I(t)``.
Both are fractions of the active infections that leave ``I`` in one step, so a
forecast must satisfy ``beta(t) > 0``, ``gamma(t) > 0`` and
``beta(t) + gamma(t) < 1``. Forecasting ``logit(beta)`` and ``logit(gamma)``
independently (as ``Model`` does) bounds each rate but not their sum.

The stick-breaking map writes the removal rates as

    rho(t)   = beta(t) + gamma(t)        (total removal fraction)
    omega(t) = gamma(t) / rho(t)         (death share of the removals)

and forecasts ``logit(rho)`` and ``logit(omega)``. Any pair of real numbers
maps back to ``beta = rho (1 - omega)`` and ``gamma = rho omega`` with
``beta + gamma = rho < 1``.
"""

from __future__ import annotations

from typing import Tuple, Union

import numpy as np
import pandas as pd

ArrayLike = Union[np.ndarray, pd.Series, float]

# Rates are clipped to [EPS, 1 - EPS] before the logit transform.
EPS = 1e-10

# Bounds of log(alpha) before exponentiation in the inverse map.
LOG_ALPHA_MIN = -50.0
LOG_ALPHA_MAX = 20.0


def bounded_logit(x: ArrayLike, eps: float = EPS) -> Union[np.ndarray, float]:
    """Logit of ``x`` clipped to ``[eps, 1 - eps]``.

    Input: a scalar or array of values in any range (``NaN`` allowed).
    Output: ``log(x_c / (1 - x_c))`` with ``x_c = clip(x, eps, 1 - eps)``.
    Non-finite inputs give ``NaN``.
    """
    is_scalar = np.isscalar(x)
    arr = np.asarray(x, dtype=float)
    clipped = np.where(np.isfinite(arr), np.clip(arr, eps, 1.0 - eps), np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        out = np.log(clipped / (1.0 - clipped))
    return float(out) if is_scalar else out


def bounded_inv_logit(z: ArrayLike, eps: float = EPS) -> Union[np.ndarray, float]:
    """Logistic function of ``z`` clipped to ``[eps, 1 - eps]`` in float64.

    Input: a scalar or array of real values (``NaN`` allowed). Output:
    ``1 / (1 + exp(-z))`` clipped to ``[eps, 1 - eps]``, so the result is
    strictly inside ``(0, 1)``. Non-finite inputs give ``NaN``.
    """
    is_scalar = np.isscalar(z)
    arr = np.asarray(z, dtype=float)
    z_safe = np.clip(arr, -500.0, 500.0)
    val = 1.0 / (1.0 + np.exp(-z_safe))
    out = np.where(np.isfinite(arr), np.clip(val, eps, 1.0 - eps), np.nan)
    return float(out) if is_scalar else out


def stick_breaking_forward(
    beta: ArrayLike, gamma: ArrayLike, eps: float = EPS
) -> Tuple[Union[np.ndarray, float], Union[np.ndarray, float]]:
    """Map removal rates ``(beta, gamma)`` to ``(logit(rho), logit(omega))``.

    Input: recovery and death rates (scalars or arrays of the same shape).
    Output: ``z_rho = logit(beta + gamma)`` and
    ``z_omega = logit(gamma / (beta + gamma))``, both clipped as in
    :func:`bounded_logit`. Entries with a negative rate, a non-finite rate or
    a non-positive sum give ``NaN``.
    """
    scalar = np.isscalar(beta) and np.isscalar(gamma)
    b = np.asarray(beta, dtype=float)
    g = np.asarray(gamma, dtype=float)
    rho = b + g
    valid = (
        np.isfinite(rho)
        & (rho > 0.0)
        & np.isfinite(b)
        & np.isfinite(g)
        & (b >= 0.0)
        & (g >= 0.0)
    )
    with np.errstate(divide="ignore", invalid="ignore"):
        omega = np.where(valid, g / rho, np.nan)
    z_rho = bounded_logit(np.where(valid, rho, np.nan), eps=eps)
    z_omega = bounded_logit(omega, eps=eps)
    if scalar:
        return float(z_rho), float(z_omega)
    return z_rho, z_omega


def stick_breaking_inverse(
    z_rho: ArrayLike, z_omega: ArrayLike, eps: float = EPS
) -> Tuple[Union[np.ndarray, float], Union[np.ndarray, float]]:
    """Map ``(z_rho, z_omega)`` back to removal rates ``(beta, gamma)``.

    Input: real numbers (scalars or arrays of the same shape). Output:
    ``beta = rho (1 - omega)`` and ``gamma = rho omega`` with
    ``rho = inv_logit(z_rho)`` and ``omega = inv_logit(z_omega)``. Both rates
    are positive and ``beta + gamma = rho <= 1 - eps`` up to one float64 unit
    in the last place, so the sum is always below 1.
    """
    scalar = np.isscalar(z_rho) and np.isscalar(z_omega)
    rho = bounded_inv_logit(z_rho, eps=eps)
    omega = bounded_inv_logit(z_omega, eps=eps)
    beta = rho * (1.0 - omega)
    gamma = rho * omega
    if scalar:
        return float(beta), float(gamma)
    return np.asarray(beta, dtype=float), np.asarray(gamma, dtype=float)


def latent_to_rates(
    log_alpha: ArrayLike, z_rho: ArrayLike, z_omega: ArrayLike
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Map the latent rate transforms to ``(alpha, beta, gamma)``.

    Input: ``log(alpha)``, ``logit(rho)`` and ``logit(omega)`` of the same
    shape. Output: ``alpha = exp(clip(log_alpha, -50, 20))`` and the removal
    rates of :func:`stick_breaking_inverse`, as float arrays.
    """
    la = np.asarray(log_alpha, dtype=float)
    alpha = np.exp(np.clip(la, LOG_ALPHA_MIN, LOG_ALPHA_MAX))
    beta, gamma = stick_breaking_inverse(
        np.asarray(z_rho, dtype=float), np.asarray(z_omega, dtype=float)
    )
    return (
        np.asarray(alpha, dtype=float),
        np.asarray(beta, dtype=float),
        np.asarray(gamma, dtype=float),
    )
