"""Stage 2: the latent rate process, its point forecast and Monte Carlo paths.

The latent vector ``y(t) = (log alpha(t), logit rho(t), logit omega(t))`` is
modelled as

    y(t) = c + A_1 y(t - 1) + ... + A_p y(t - p) + u(t),   u(t) ~ N(0, Sigma_u)

A column whose sample standard deviation over the fit frame is below
``MIN_LATENT_COL_STD`` (or not finite) is held at its last value, because
near-constant columns make ``Sigma_u`` near singular. The remaining columns
are modelled by

- a VAR when two or more columns vary (``"full_var"`` when every column
  varies, ``"partial_var"`` otherwise), with the lag order chosen by AIC up to
  ``min(max_lag, max(1, (n - 3) // k))`` for ``n`` rows and ``k`` varying
  columns;
- an autoregression of that fixed order when one column varies
  (``"autoreg"``);
- the constant last values when no column varies (``"constant"``).

The point forecast is the forecast of the fitted model. Monte Carlo paths
draw one Gaussian innovation per step and path from ``N(0, Sigma_u)`` and
apply the recursion; with no innovation the recursion reproduces the point
forecast. Parameter-estimation uncertainty is not sampled.
"""

from __future__ import annotations

import dataclasses
from typing import Any, Dict, Optional, Tuple

import numpy as np
import pandas as pd
from statsmodels.tsa.ar_model import AutoReg

from ..forecasting.var import VARForecaster
from .observation import causal_hampel_filter
from .transforms import bounded_inv_logit

# Minimum sample standard deviation of a latent column that is modelled.
MIN_LATENT_COL_STD = 1e-6

VAR_PATHS = ("full_var", "partial_var", "autoreg", "constant", "damped_bvar")


@dataclasses.dataclass(frozen=True)
class Stage2Config:
    """Configuration for Stage 2 rate dynamics (default ``ols_aic`` matches v1.1.0)."""

    mode: str = "ols_aic"
    own_lag_mean: float = 0.65
    minnesota_lambda1: float = 0.25
    minnesota_lambda2: float = 0.50
    minnesota_decay: float = 1.50
    max_spectral_radius: float = 0.92
    shock_threshold: Optional[float] = 3.0
    anchor_window: int = 8
    exog_l2_penalty: float = 2.0
    exog_ar1_damping: float = 0.70


@dataclasses.dataclass(frozen=True)
class LatentProcess:
    """Fitted Stage 2 process of the latent rate transforms.

    ``y(t) = intercept + sum_i coefs[i - 1] y(t - i) + exog_term + u(t)`` with
    ``u(t) ~ N(0, sigma_u)`` on ``varying_cols``; every other column is held at
    ``const_values``. ``history`` holds the last ``k_ar`` observations of the
    varying columns (oldest first). ``lag_bound`` is the largest lag order the
    selection could choose.
    """

    cols: Tuple[str, ...]
    varying_cols: Tuple[str, ...]
    const_values: Dict[str, float]
    intercept: np.ndarray
    coefs: np.ndarray
    sigma_u: np.ndarray
    history: np.ndarray
    var_path: str
    lag_bound: int
    _fitted: Any = dataclasses.field(default=None, repr=False, compare=False)
    z_anchor: Optional[np.ndarray] = None
    shock_scales: Optional[np.ndarray] = None
    std_residuals: Optional[np.ndarray] = None
    exog_coefs: Optional[np.ndarray] = None
    exog_ar1: float = 0.0
    exog_last: float = 0.0
    exog_mean: float = 0.0
    exog_std: float = 1.0

    @property
    def k_ar(self) -> int:
        """Selected lag order ``p``."""
        return int(self.coefs.shape[0])


def fit_latent_process(fit_frame: pd.DataFrame, max_lag: int) -> LatentProcess:
    """Fit the Stage 2 process to the latent fit frame.

    Input: the fit frame of
    :func:`~dynasir.models.constrained.reconstruction.reconstruct_latent_rates`
    and the lag bound ``max_lag``. Output: a :class:`LatentProcess` with the
    coefficients, the innovation covariance and the last observations needed
    for forecasting and simulation.
    """
    if fit_frame.empty:
        raise ValueError("The latent fit frame is empty; no rate is observed.")
    if not np.isfinite(fit_frame.to_numpy(dtype=float)).all():
        raise ValueError("The latent fit frame must contain only finite values")
    if int(max_lag) < 1:
        raise ValueError(f"max_lag must be at least 1, got {max_lag}")

    cols = tuple(fit_frame.columns)
    col_std = fit_frame.std(ddof=1)
    varying = tuple(
        c for c in cols if np.isfinite(col_std[c]) and col_std[c] >= MIN_LATENT_COL_STD
    )
    const_values = {c: float(fit_frame[c].iloc[-1]) for c in cols if c not in varying}
    n_rows, k = len(fit_frame), len(varying)
    lag_bound = min(int(max_lag), max(1, (n_rows - 3) // max(1, k)))
    if k >= 1:
        # A lag-p model with intercept keeps n - p rows for k p + 1 coefficients
        # per equation; a nonsingular innovation covariance needs at least k
        # residual degrees of freedom, so p <= (n - k - 1) / (k + 1).
        feasible = (n_rows - k - 1) // (k + 1)
        if feasible < 1:
            raise ValueError(
                f"The latent fit frame has {n_rows} rows for {k} varying "
                f"column(s); at least {2 * k + 2} are needed to fit lag 1"
            )
        lag_bound = min(lag_bound, feasible)

    fitted: Any = None
    if len(varying) >= 2:
        vf = VARForecaster(
            fit_frame[list(varying)] if len(varying) < len(cols) else fit_frame
        )
        vf.create_model()
        vf.fit(max_lag=lag_bound, ic="aic")
        res = vf.fitted_model
        k_ar = int(res.k_ar)
        coefs = np.asarray(res.coefs, dtype=float).reshape(
            k_ar, len(varying), len(varying)
        )
        intercept = np.asarray(res.intercept, dtype=float).reshape(-1)
        sigma_u = np.asarray(res.sigma_u, dtype=float)
        values = fit_frame[list(varying)].to_numpy(dtype=float)
        history = (
            values[len(values) - k_ar :] if k_ar > 0 else np.empty((0, len(varying)))
        )
        var_path = "full_var" if len(varying) == len(cols) else "partial_var"
        fitted = vf
    elif len(varying) == 1:
        series = fit_frame[varying[0]].to_numpy(dtype=float)
        ar_fit = AutoReg(series, lags=int(lag_bound)).fit()
        params = np.asarray(ar_fit.params, dtype=float)
        k_ar = int(lag_bound)
        intercept = params[:1]
        coefs = params[1:].reshape(k_ar, 1, 1)
        sigma_u = np.array([[float(ar_fit.sigma2)]])
        history = series[len(series) - k_ar :].reshape(k_ar, 1)
        var_path = "autoreg"
        fitted = (ar_fit, len(series))
    else:
        intercept = np.empty(0)
        coefs = np.empty((0, 0, 0))
        sigma_u = np.empty((0, 0))
        history = np.empty((0, 0))
        var_path = "constant"

    return LatentProcess(
        cols=cols,
        varying_cols=varying,
        const_values=const_values,
        intercept=intercept,
        coefs=coefs,
        sigma_u=sigma_u,
        history=history,
        var_path=var_path,
        lag_bound=int(lag_bound),
        _fitted=fitted,
    )


def forecast_latent_point(proc: LatentProcess, steps: int) -> np.ndarray:
    """Point forecast of the latent process from its fitted model.

    Input: a process from :func:`fit_latent_process` and the horizon ``H``.
    Output: an array of shape ``(H, len(proc.cols))`` in the column order of
    ``proc.cols``. VAR paths use the VAR forecast, the autoregression path its
    prediction, and the constant path the last values.
    """
    steps = int(steps)
    out = np.empty((steps, len(proc.cols)), dtype=float)
    col_pos = {c: i for i, c in enumerate(proc.cols)}
    for c, val in proc.const_values.items():
        out[:, col_pos[c]] = val
    var_pos = [col_pos[c] for c in proc.varying_cols]
    if proc.var_path in ("full_var", "partial_var"):
        _, pt_arr, _ = proc._fitted.forecast_interval(steps=steps, alpha=0.05)
        out[:, var_pos] = np.asarray(pt_arr, dtype=float)
    elif proc.var_path == "autoreg":
        ar_fit, n_obs = proc._fitted
        pred = np.asarray(
            ar_fit.predict(start=n_obs, end=n_obs + steps - 1), dtype=float
        )
        out[:, var_pos[0]] = pred
    elif proc.var_path == "damped_bvar":
        sim0 = simulate_latent_paths(proc, steps=steps, n_paths=1, rng=None)[0]
        out[:, var_pos] = sim0[:, var_pos]
    return out


def covariance_uses_psd_fallback(sigma_u: np.ndarray) -> bool:
    """Whether the innovation covariance is not strictly positive definite.

    Output: ``True`` when the Cholesky factorisation fails, so the Monte Carlo
    draws use the clamped eigendecomposition of :func:`covariance_factor`.
    An empty matrix (no varying column) gives ``False``.
    """
    arr = np.asarray(sigma_u, dtype=float)
    if arr.size == 0:
        return False
    try:
        np.linalg.cholesky(arr)
    except np.linalg.LinAlgError:
        return True
    return False


def covariance_factor(sigma_u: np.ndarray) -> np.ndarray:
    """Matrix ``L`` with ``L @ L.T == sigma_u`` for Gaussian draws.

    Uses the Cholesky factor when ``sigma_u`` is strictly positive definite and
    a symmetric eigendecomposition with negative eigenvalues clamped to zero
    when near-collinear rate columns make it only positive semidefinite.
    Raises ``ValueError`` when an eigenvalue is clearly negative.
    """
    arr = np.asarray(sigma_u, dtype=float)
    if not np.isfinite(arr).all():
        raise ValueError("Innovation covariance must contain only finite values")
    try:
        return np.linalg.cholesky(arr)
    except np.linalg.LinAlgError:
        sym = 0.5 * (arr + arr.T)
        eigvals, eigvecs = np.linalg.eigh(sym)
        scale = max(float(np.max(np.abs(eigvals))), 1.0)
        if float(np.min(eigvals)) < -1e-8 * scale:
            raise ValueError(
                f"Innovation covariance is not positive semidefinite: {eigvals}"
            )
        return eigvecs * np.sqrt(np.maximum(eigvals, 0.0))[None, :]


def simulate_latent_paths(
    proc: LatentProcess,
    steps: int,
    n_paths: int,
    rng: Optional[np.random.Generator],
) -> np.ndarray:
    """Simulate the latent process forward, one innovation per step and path.

    Input: a fitted process, the horizon ``H``, the number of paths ``M`` and a
    random generator (``None`` gives the zero-noise path, which is the point
    forecast of the recursion). Output: an array of shape ``(M, H, d)`` in the
    column order of ``proc.cols``.
    """
    k = len(proc.varying_cols)
    out = np.empty((int(n_paths), int(steps), len(proc.cols)), dtype=float)
    col_pos = {c: i for i, c in enumerate(proc.cols)}
    for c, val in proc.const_values.items():
        out[:, :, col_pos[c]] = val
    if k == 0:
        return out

    p = proc.k_ar
    if rng is None:
        chol = np.zeros((k, k))
    else:
        chol = covariance_factor(proc.sigma_u)
    hist = np.repeat(proc.history[None, :, :], n_paths, axis=0)  # (M, p, k)
    var_pos = [col_pos[c] for c in proc.varying_cols]
    exog_val = float(proc.exog_last)
    for h in range(int(steps)):
        mean = np.repeat(proc.intercept[None, :], n_paths, axis=0)
        for lag in range(1, p + 1):
            mean = mean + hist[:, p - lag, :] @ proc.coefs[lag - 1].T
        if proc.exog_coefs is not None:
            mean = mean + (proc.exog_coefs * exog_val)[None, :]
            exog_val = float(proc.exog_ar1) * exog_val
        if rng is None:
            y_new = mean
        else:
            y_new = mean + rng.standard_normal((n_paths, k)) @ chol.T
        out[:, h, var_pos] = y_new
        if p > 0:
            hist = np.concatenate([hist[:, 1:, :], y_new[:, None, :]], axis=1)
    return out


def companion_spectral_radius(coefs: np.ndarray) -> float:
    """Maximum eigenvalue modulus of the companion matrix for lag blocks ``(p, k, k)``."""
    arr = np.asarray(coefs, dtype=float)
    if arr.size == 0:
        return 0.0
    p, k, _ = arr.shape
    if p == 0 or k == 0:
        return 0.0
    comp = np.zeros((k * p, k * p), dtype=float)
    for i in range(p):
        comp[:k, i * k : (i + 1) * k] = arr[i]
    if p > 1:
        comp[k:, : k * (p - 1)] = np.eye(k * (p - 1), dtype=float)
    eigs = np.linalg.eigvals(comp)
    return float(np.max(np.abs(eigs))) if eigs.size else 0.0


def enforce_spectral_radius(coefs: np.ndarray, max_radius: float = 0.92) -> np.ndarray:
    """Damp lag blocks geometrically if companion spectral radius exceeds ``max_radius``."""
    arr = np.asarray(coefs, dtype=float).copy()
    if arr.size == 0:
        return arr
    radius = companion_spectral_radius(arr)
    if radius > max_radius and radius > 0.0:
        scale = float(max_radius) / float(radius)
        for i in range(arr.shape[0]):
            arr[i] *= scale ** (i + 1)
    return arr


def compute_equilibrium_anchor(
    fit_frame: pd.DataFrame,
    stage1: Optional[pd.DataFrame] = None,
    anchor_window: int = 8,
) -> Dict[str, float]:
    """Compute the equilibrium target vector ``z_bar`` anchored at ``R_eff(t_0) = 1``."""
    tail = fit_frame.iloc[-max(1, int(anchor_window)) :]
    z_rho = float(np.median(tail["rho"].to_numpy(dtype=float)))
    z_omega = float(np.median(tail["omega"].to_numpy(dtype=float)))
    rho_bar = float(bounded_inv_logit(z_rho))
    if stage1 is not None and not stage1.empty:
        row0 = stage1.iloc[-1]
        s0 = max(float(row0["S"]), 1.0)
        i0 = max(float(row0["I"]), 0.0)
        pool_ratio = (s0 + i0) / s0
    else:
        pool_ratio = 1.0
    z_alpha = float(np.log(max(rho_bar, 1e-10) * pool_ratio))
    return {"log_alpha": z_alpha, "rho": z_rho, "omega": z_omega}


def estimate_shock_scales(
    values: np.ndarray, threshold: Optional[float] = 3.0
) -> np.ndarray:
    """Causal Lenza-Primiceri shock-volatility scale ``s_t >= 1`` per row."""
    arr = np.asarray(values, dtype=float)
    n_obs = arr.shape[0]
    scales = np.ones(n_obs, dtype=float)
    if threshold is None or n_obs < 4:
        return scales
    diffs = np.diff(arr, axis=0)
    for t in range(3, n_obs):
        hist_d = diffs[:t]
        med = np.median(hist_d, axis=0)
        mad = np.median(np.abs(hist_d - med), axis=0)
        robust_sd = np.maximum(1.4826 * mad, 0.05)
        z_jump = np.max(np.abs(diffs[t - 1] - med) / robust_sd)
        if z_jump > float(threshold):
            scales[t] = float(z_jump / float(threshold))
    return scales


def fit_damped_latent_process(
    fit_frame: pd.DataFrame,
    max_lag: int,
    stage1: Optional[pd.DataFrame] = None,
    config: Optional[Stage2Config] = None,
    exog: Optional[pd.Series] = None,
) -> LatentProcess:
    """Fit an equilibrium-anchored, Minnesota-damped BVAR with Lenza-Primiceri scaling."""
    if fit_frame.empty:
        raise ValueError("The latent fit frame is empty; no rate is observed.")
    if not np.isfinite(fit_frame.to_numpy(dtype=float)).all():
        raise ValueError("The latent fit frame must contain only finite values")
    if int(max_lag) < 1:
        raise ValueError(f"max_lag must be at least 1, got {max_lag}")

    cfg = config if config is not None else Stage2Config(mode="damped_bvar")
    cols = tuple(fit_frame.columns)
    if cfg.mode == "constant":
        const_values = {c: float(fit_frame[c].iloc[-1]) for c in cols}
        return LatentProcess(
            cols=cols,
            varying_cols=(),
            const_values=const_values,
            intercept=np.empty(0),
            coefs=np.empty((0, 0, 0)),
            sigma_u=np.empty((0, 0)),
            history=np.empty((0, 0)),
            var_path="constant",
            lag_bound=0,
        )
    col_std = fit_frame.std(ddof=1)
    varying = tuple(
        c for c in cols if np.isfinite(col_std[c]) and col_std[c] >= MIN_LATENT_COL_STD
    )
    anchor_map = compute_equilibrium_anchor(
        fit_frame, stage1=stage1, anchor_window=cfg.anchor_window
    )
    const_values = {c: float(fit_frame[c].iloc[-1]) for c in cols if c not in varying}
    n_rows, k = len(fit_frame), len(varying)
    if k == 0:
        return LatentProcess(
            cols=cols,
            varying_cols=varying,
            const_values=const_values,
            intercept=np.empty(0),
            coefs=np.empty((0, 0, 0)),
            sigma_u=np.empty((0, 0)),
            history=np.empty((0, 0)),
            var_path="constant",
            lag_bound=1,
            z_anchor=np.array([anchor_map[c] for c in cols], dtype=float),
        )

    lag_bound = min(int(max_lag), max(1, (n_rows - 3) // max(1, k)))
    feasible = max(1, (n_rows - k - 1) // (k + 1))
    lag_bound = min(lag_bound, feasible)
    p = max(1, lag_bound)

    values = fit_frame[list(varying)].to_numpy(dtype=float)
    z_bar = np.array([anchor_map[c] for c in varying], dtype=float)
    centered = values - z_bar[None, :]
    shock_scales = estimate_shock_scales(values, threshold=cfg.shock_threshold)

    # Optional causal exogenous series (aligned strictly <= fit_frame.index[-1])
    use_exog = False
    exog_std_series = np.zeros(n_rows, dtype=float)
    exog_mean = 0.0
    exog_std = 1.0
    exog_ar1 = 0.0
    exog_last = 0.0
    if exog is not None and not exog.empty:
        aligned = (
            exog.reindex(fit_frame.index).ffill().fillna(0.0).to_numpy(dtype=float)
        )
        if np.std(aligned) >= 1e-8:
            clamped, _ = causal_hampel_filter(
                aligned, window=min(7, max(3, n_rows // 10))
            )
            exog_mean = float(np.mean(clamped))
            exog_std = max(float(np.std(clamped, ddof=1)), 1e-6)
            exog_std_series = (clamped - exog_mean) / exog_std
            exog_last = float(exog_std_series[-1])
            if n_rows >= 4:
                x0 = exog_std_series[:-1]
                x1 = exog_std_series[1:]
                denom_x = float(np.dot(x0, x0)) + 1.0
                exog_ar1 = float(
                    np.clip(np.dot(x0, x1) / denom_x, 0.0, cfg.exog_ar1_damping)
                )
            use_exog = True

    n_eff = n_rows - p
    if n_eff < 2:
        p = 1
        n_eff = n_rows - 1
    y_mat = centered[p:]
    w_row = 1.0 / (shock_scales[p:] ** 2)
    x_blocks = [centered[p - i : n_rows - i] for i in range(1, p + 1)]
    if use_exog:
        x_blocks.append(exog_std_series[p - 1 : n_rows - 1, None])
    x_mat = np.hstack(x_blocks)

    # Equation-wise residual scale estimates for Minnesota cross-variable scaling
    sigma_eq = np.maximum(np.std(np.diff(centered, axis=0), axis=0, ddof=1), 1e-3)
    coefs = np.zeros((p, k, k), dtype=float)
    exog_coefs = np.zeros(k, dtype=float) if use_exog else None
    wx = x_mat * w_row[:, None]
    xtwx = wx.T @ x_mat

    alpha_idx = varying.index("log_alpha") if "log_alpha" in varying else -1
    for eq in range(k):
        n_feat = x_mat.shape[1]
        prior_mean = np.zeros(n_feat, dtype=float)
        prior_prec = np.zeros(n_feat, dtype=float)
        for lag_i in range(1, p + 1):
            offset = (lag_i - 1) * k
            decay = float(lag_i) ** float(cfg.minnesota_decay)
            for j in range(k):
                idx = offset + j
                if j == eq:
                    if lag_i == 1:
                        prior_mean[idx] = float(cfg.own_lag_mean)
                    sd_prior = float(cfg.minnesota_lambda1) / decay
                else:
                    sd_prior = (
                        float(cfg.minnesota_lambda1)
                        * float(cfg.minnesota_lambda2)
                        * float(sigma_eq[eq])
                        / (decay * float(sigma_eq[j]))
                    )
                prior_prec[idx] = 1.0 / max(sd_prior**2, 1e-10)
        if use_exog:
            # Exogenous covariate enters primarily the transmission equation
            prior_prec[-1] = float(cfg.exog_l2_penalty) if eq == alpha_idx else 1e6
        lhs = xtwx + np.diag(prior_prec)
        rhs = wx.T @ y_mat[:, eq] + prior_prec * prior_mean
        sol = np.linalg.solve(lhs, rhs)
        for lag_i in range(1, p + 1):
            coefs[lag_i - 1, eq, :] = sol[(lag_i - 1) * k : lag_i * k]
        if use_exog and exog_coefs is not None:
            exog_coefs[eq] = float(sol[-1]) if eq == alpha_idx else 0.0

    coefs = enforce_spectral_radius(coefs, max_radius=float(cfg.max_spectral_radius))
    sum_coefs = np.sum(coefs, axis=0)
    intercept = (np.eye(k) - sum_coefs) @ z_bar

    pred_centered = np.zeros_like(y_mat)
    for lag_i in range(1, p + 1):
        pred_centered += centered[p - lag_i : n_rows - lag_i] @ coefs[lag_i - 1].T
    if use_exog and exog_coefs is not None:
        pred_centered += exog_std_series[p - 1 : n_rows - 1, None] * exog_coefs[None, :]
    resid = y_mat - pred_centered
    std_resid = resid / shock_scales[p:, None]
    sigma_u = (std_resid.T @ std_resid) / max(n_eff - 1, 1)
    history = values[n_rows - p :]

    return LatentProcess(
        cols=cols,
        varying_cols=varying,
        const_values=const_values,
        intercept=intercept,
        coefs=coefs,
        sigma_u=sigma_u,
        history=history,
        var_path="damped_bvar",
        lag_bound=int(p),
        z_anchor=np.array([anchor_map[c] for c in cols], dtype=float),
        shock_scales=shock_scales,
        std_residuals=std_resid,
        exog_coefs=exog_coefs,
        exog_ar1=exog_ar1,
        exog_last=exog_last,
        exog_mean=exog_mean,
        exog_std=exog_std,
    )
