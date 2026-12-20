"""Constrained dynamic SIRD forecaster with Monte Carlo predictive paths.

``ConstrainedSIRDModel`` is the forecasting configuration evaluated in the
DynaSIR manuscript (rolling-origin benchmark, VAR Monte Carlo intervals). It
differs from :class:`dynasir.Model` in four ways:

1. Removal rates use the stick-breaking map, so every forecast satisfies
   ``beta(t) > 0``, ``gamma(t) > 0`` and ``beta(t) + gamma(t) < 1``; the
   infection rate is forecast as ``log(alpha)``.
2. Stage 1 is guarded: no reconstruction residue, unobserved rates are left
   missing instead of clipped, and a degenerate origin (``I(t_0) = 0``) is
   rejected.
3. The forward recursion is guarded (non-negative compartments, conserved
   population) and mixes over the active pool ``S + I``.
4. Predictive uncertainty comes from simulating the latent process with
   Gaussian innovations (VAR Monte Carlo), not from combining the lower,
   point and upper confidence levels of each rate.

The input is a frame of cumulative cases ``C``, cumulative deaths ``D`` and
population ``N``; every row up to the origin is used, so the model never sees
data after the origin.
"""

from __future__ import annotations

import dataclasses
import logging
import warnings
from typing import Any, Dict, Optional, Sequence, Tuple, Union

import numpy as np
import pandas as pd

from ...analysis.probabilistic import summarize_probabilistic_paths
from ...data.frequency_handlers import base_frequency_code, make_forecast_index
from .dynamics import backward_increments, simulate_sird_guarded
from .latent import (
    LatentProcess,
    Stage2Config,
    covariance_uses_psd_fallback,
    fit_damped_latent_process,
    fit_latent_process,
    forecast_latent_point,
    simulate_latent_paths,
)
from .observation import Stage1Config, make_erlang_kernel, reseasonalize_daily_forecast
from .reconstruction import reconstruct_latent_rates
from .transforms import latent_to_rates

_LOGGER = logging.getLogger(__name__)

# Largest relative difference allowed between the zero-noise Monte Carlo path
# and the point forecast.
MC_PARITY_REL_TOL = 1e-8

DEFAULT_QUANTILE_LEVELS = (0.025, 0.1, 0.25, 0.5, 0.75, 0.9, 0.975)

SeedLike = Union[None, int, Sequence[int], np.random.SeedSequence]


def _whole_number(value: Any, name: str, minimum: int = 1) -> int:
    """Return ``value`` as an int if it is a whole number ``>= minimum``."""
    if isinstance(value, (bool, np.bool_)):
        raise TypeError(f"{name} must be a whole number, got {value!r}")
    try:
        as_float = float(value)
    except (TypeError, ValueError):
        raise TypeError(f"{name} must be a whole number, got {value!r}") from None
    if not np.isfinite(as_float) or int(as_float) != as_float:
        raise ValueError(f"{name} must be a whole number, got {value!r}")
    if int(as_float) < minimum:
        raise ValueError(f"{name} must be at least {minimum}, got {value!r}")
    return int(as_float)


def _integrate(
    row0: pd.Series,
    alpha: np.ndarray,
    beta: np.ndarray,
    gamma: np.ndarray,
    waning_rate: float = 0.0,
    death_kernel: Optional[Sequence[float]] = None,
    recent_new_cases: Optional[Sequence[float]] = None,
    death_kernel_scale: float = 1.0,
) -> Dict[str, np.ndarray]:
    """Integrate rate paths of shape (M, H) from the origin state."""
    n_paths, steps = alpha.shape
    out = {
        key: np.empty((n_paths, steps), dtype=float)
        for key in ("S", "I", "R", "D", "C", "new_cases", "new_deaths")
    }
    s0, i0, r0, d0, n0, c0 = (float(row0[k]) for k in ("S", "I", "R", "D", "N", "C"))
    r_imm0 = float(row0["R_immune"]) if "R_immune" in row0.index else r0
    for j in range(n_paths):
        s_pt, i_pt, r_pt, d_pt = simulate_sird_guarded(
            s0,
            i0,
            r0,
            d0,
            n0,
            alpha[j],
            beta[j],
            gamma[j],
            mixing_mode="active_pool",
            guard_nonneg=True,
            waning_rate=waning_rate,
            r_immune0=r_imm0,
            death_kernel=death_kernel,
            recent_new_cases=recent_new_cases,
            death_kernel_scale=death_kernel_scale,
        )
        c_pt = i_pt + r_pt + d_pt
        out["S"][j] = s_pt
        out["I"][j] = i_pt
        out["R"][j] = r_pt
        out["D"][j] = d_pt
        out["C"][j] = c_pt
        out["new_cases"][j] = backward_increments(c_pt, c0)
        out["new_deaths"][j] = backward_increments(d_pt, d0)
    return out


@dataclasses.dataclass(frozen=True)
class UncertaintyConfig:
    """Configuration for three-layer forward uncertainty propagation (v1.2.0)."""

    enabled: bool = False
    delay_rel_sd: float = 0.15
    parameter_bootstrap: bool = True
    n_bootstrap: int = 100
    empirical_residuals: bool = True
    negbin_observation: bool = True
    min_dispersion: float = 4.0


@dataclasses.dataclass(frozen=True)
class PredictivePaths:
    """Monte Carlo predictive sample of a :class:`ConstrainedSIRDModel`.

    Every array has shape ``(M, H)``: ``M`` paths over the ``H`` forecast
    dates in ``index``. ``new_cases`` and ``new_deaths`` are incident counts
    per period; ``active`` is the active-infection stock ``I``; ``alpha``,
    ``beta`` and ``gamma`` are the simulated rates. ``psd_fallback`` records
    whether the innovation covariance needed the eigendecomposition factor.
    """

    index: pd.DatetimeIndex
    new_cases: np.ndarray
    new_deaths: np.ndarray
    active: np.ndarray
    alpha: np.ndarray
    beta: np.ndarray
    gamma: np.ndarray
    psd_fallback: bool

    @property
    def n_paths(self) -> int:
        return int(self.new_cases.shape[0])

    def quantiles(
        self,
        outcome: str = "new_cases",
        levels: Sequence[float] = DEFAULT_QUANTILE_LEVELS,
    ) -> pd.DataFrame:
        """Empirical quantiles of one outcome at every forecast date.

        Input: the outcome (``"new_cases"``, ``"new_deaths"``, ``"active"``,
        ``"alpha"``, ``"beta"`` or ``"gamma"``) and the quantile levels.
        Output: a frame indexed by forecast date with one column per level.
        """
        if outcome not in (
            "new_cases",
            "new_deaths",
            "active",
            "alpha",
            "beta",
            "gamma",
        ):
            raise ValueError(f"Unknown outcome: {outcome}")
        level_list = [float(lv) for lv in levels]
        if not level_list:
            raise ValueError("levels must contain at least one quantile level")
        values = np.quantile(getattr(self, outcome), level_list, axis=0)
        return pd.DataFrame(
            {lv: row for lv, row in zip(level_list, values)}, index=self.index
        )

    def outbreak_summary(
        self,
        threshold: float = 200.0,
        outcome: str = "new_cases",
        r0_threshold: float = 1.0,
        sustained_periods: int = 1,
        output_metrics: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        """Summarize outbreak probability, size quantiles, and elimination timing."""
        if outcome not in ("new_cases", "new_deaths", "active"):
            raise ValueError(
                f"outcome must be 'new_cases', 'new_deaths', or 'active', got {outcome!r}"
            )
        r0_paths = self.alpha / np.maximum(self.beta + self.gamma, 1e-12)
        return summarize_probabilistic_paths(
            paths=getattr(self, outcome),
            index=self.index,
            r0_paths=r0_paths,
            output_metrics=output_metrics,
            outbreak_threshold=threshold,
            r0_threshold=r0_threshold,
            sustained_periods=sustained_periods,
        )


class ConstrainedSIRDModel:
    """Constrained dynamic SIRD forecaster (stick-breaking removal rates).

    Args:
        raw_data: Cumulative ``C``, ``D`` and ``N`` on a ``DatetimeIndex``.
        window: Smoothing window passed to ``preprocess_data`` (1 means no
            smoothing).
        frequency: Pandas frequency of the data, for example ``"D"`` or
            ``"W-SUN"``.
        recovery_lag: Recovery lag ``L`` in periods (a positive whole number),
            for example 14 days or 2 weeks.
        max_lag: Upper bound of the lag order selected by AIC.
        stop: Forecast origin. Rows after it are dropped before anything is
            computed. ``None`` uses the last row.

    Examples:
        >>> model = ConstrainedSIRDModel(raw, window=7, frequency="D", recovery_lag=14)
        >>> model.fit()
        >>> point = model.forecast(steps=14)
        >>> paths = model.simulate(steps=14, n_paths=1000, seed=1)
        >>> bands = paths.quantiles("new_cases", levels=(0.025, 0.5, 0.975))
    """

    def __init__(
        self,
        raw_data: pd.DataFrame,
        window: int = 7,
        frequency: str = "D",
        recovery_lag: int = 14,
        max_lag: int = 3,
        stop: Optional[Union[str, pd.Timestamp]] = None,
        stage1_config: Optional[Stage1Config] = None,
        stage2_config: Optional[Stage2Config] = None,
        uncertainty_config: Optional[UncertaintyConfig] = None,
        exog: Optional[pd.Series] = None,
    ) -> None:
        if not isinstance(raw_data, pd.DataFrame):
            raise TypeError("raw_data must be a pandas DataFrame")
        data = raw_data
        exog_cut = exog
        if stop is not None:
            stop_ts = pd.Timestamp(stop)
            data = raw_data.loc[raw_data.index <= stop_ts]
            if exog is not None:
                exog_cut = exog.loc[exog.index <= stop_ts]
        self.raw_data = data.copy()
        self.window = _whole_number(window, "window")
        self.frequency = frequency
        self.recovery_lag = _whole_number(recovery_lag, "recovery_lag")
        self.max_lag = _whole_number(max_lag, "max_lag")
        self.stage1_config = stage1_config
        self.stage2_config = stage2_config
        self.uncertainty_config = uncertainty_config
        self.exog = exog_cut.copy() if exog_cut is not None else None
        self.stage1: Optional[pd.DataFrame] = None
        self.fit_frame: Optional[pd.DataFrame] = None
        self.process: Optional[LatentProcess] = None

    @classmethod
    def stabilized(
        cls,
        raw_data: pd.DataFrame,
        window: int = 7,
        frequency: str = "D",
        recovery_lag: int = 14,
        max_lag: int = 3,
        stop: Optional[Union[str, pd.Timestamp]] = None,
        exog: Optional[pd.Series] = None,
        hampel_window: int = 7,
        weekday_adjust: bool = True,
        use_erlang_kernels: bool = True,
        waning_rate: float = 0.0,
        uncertainty_enabled: bool = True,
    ) -> "ConstrainedSIRDModel":
        """Construct a Project #46 stabilized ConstrainedSIRDModel (v1.2.0)."""
        is_daily = base_frequency_code(frequency) == "D"
        rec_kernel = (
            tuple(make_erlang_kernel(float(recovery_lag), shape_k=4).tolist())
            if use_erlang_kernels
            else None
        )
        death_mean = 18.0 if is_daily else 2.5
        death_kernel = (
            tuple(make_erlang_kernel(death_mean, shape_k=4).tolist())
            if use_erlang_kernels
            else None
        )
        s1_cfg = Stage1Config(
            hampel_window=hampel_window,
            weekday_adjust=bool(weekday_adjust and is_daily),
            recovery_kernel=rec_kernel,
            death_kernel=death_kernel,
            waning_rate=waning_rate,
        )
        s2_cfg = Stage2Config(mode="damped_bvar")
        u_cfg = UncertaintyConfig(enabled=uncertainty_enabled)
        return cls(
            raw_data=raw_data,
            window=window,
            frequency=frequency,
            recovery_lag=recovery_lag,
            max_lag=max_lag,
            stop=stop,
            stage1_config=s1_cfg,
            stage2_config=s2_cfg,
            uncertainty_config=u_cfg,
            exog=exog,
        )

    # ------------------------------------------------------------------
    # Fitting
    # ------------------------------------------------------------------

    def fit(self) -> "ConstrainedSIRDModel":
        """Reconstruct Stage 1 and fit the latent process.

        Raises ``ValueError`` when the origin is degenerate (no active
        infection at the last row), because the recursion cannot move from
        ``I(t_0) = 0``, and when the origin date does not fall on the anchor
        of ``frequency`` (for example Monday dates with ``"W"``, which pandas
        anchors on Sunday), because the forecast dates would be shifted.
        """
        if (
            base_frequency_code(self.frequency) == "W"
            and str(self.frequency).upper() != "W"
            and self.window > 3
        ):
            warnings.warn(
                f"window={self.window} with frequency={self.frequency!r} smooths "
                f"over {self.window} weeks; preprocess_data caps the window at 3 "
                "only for frequency 'W'. Pass window <= 3 for weekly data.",
                UserWarning,
                stacklevel=2,
            )
        stage1, fit_frame = reconstruct_latent_rates(
            self.raw_data,
            self.window,
            self.frequency,
            self.recovery_lag,
            stage1_config=self.stage1_config,
        )
        t0 = stage1.index[-1]
        offset = pd.tseries.frequencies.to_offset(self.frequency)
        if not offset.is_on_offset(t0):
            raise ValueError(
                f"The origin {t0.date()} does not fall on frequency "
                f"{self.frequency!r}; pass the frequency that matches the dates "
                "(for example 'W-MON' for weekly data dated on Mondays)"
            )
        if not float(stage1.loc[t0, "I"]) > 0.0:
            raise ValueError(
                f"Degenerate forecast origin at {t0}: reconstructed I(t0) = "
                f"{stage1.loc[t0, 'I']}"
            )
        self.stage1 = stage1
        self.fit_frame = fit_frame
        if self.stage2_config is not None and self.stage2_config.mode in (
            "damped_bvar",
            "constant",
        ):
            self.process = fit_damped_latent_process(
                fit_frame,
                self.max_lag,
                stage1=stage1,
                config=self.stage2_config,
                exog=self.exog,
            )
        else:
            self.process = fit_latent_process(fit_frame, self.max_lag)
        return self

    def _require_fit(self) -> None:
        if self.process is None or self.stage1 is None:
            raise RuntimeError("Call fit() before forecasting.")

    @property
    def origin(self) -> pd.Timestamp:
        """Date of the forecast origin ``t_0``."""
        self._require_fit()
        return self.stage1.index[-1]

    @property
    def var_path(self) -> str:
        """Which Stage 2 model was fitted (see ``latent.VAR_PATHS``)."""
        self._require_fit()
        return self.process.var_path

    @property
    def selected_lag(self) -> int:
        """Lag order of the fitted latent model."""
        self._require_fit()
        return self.process.k_ar

    def forecast_index(self, steps: int) -> pd.DatetimeIndex:
        """The ``H`` forecast dates after the origin."""
        self._require_fit()
        steps = _whole_number(steps, "steps")
        return make_forecast_index(
            self.stage1.index, steps=steps, frequency=self.frequency
        )

    # ------------------------------------------------------------------
    # Point forecast
    # ------------------------------------------------------------------

    def _integration_kwargs(self) -> Dict[str, Any]:
        if self.stage1_config is None:
            return {}
        dk = self.stage1_config.death_kernel
        recent_cases = None
        if dk is not None and self.stage1 is not None:
            c_arr = self.stage1["C"].to_numpy(dtype=float)
            dc_back = np.empty_like(c_arr)
            dc_back[0] = max(c_arr[0], 0.0)
            dc_back[1:] = np.maximum(np.diff(c_arr), 0.0)
            recent_cases = dc_back[-len(dk) :]
        return {
            "waning_rate": float(self.stage1_config.waning_rate),
            "death_kernel": dk,
            "recent_new_cases": recent_cases,
            "death_kernel_scale": (
                float(self.stage1.attrs.get("death_kernel_scale", 1.0))
                if self.stage1 is not None
                else 1.0
            ),
        }

    def forecast(self, steps: int, reseasonalize: bool = True) -> pd.DataFrame:
        """Point forecast of the rates and compartments over ``H`` steps.

        Output: a frame indexed by the forecast dates with the rates
        ``alpha, beta, gamma``, the compartments ``S, I, R, D, C`` and the
        incident counts ``new_cases`` and ``new_deaths``.
        """
        self._require_fit()
        steps = _whole_number(steps, "steps")
        z = forecast_latent_point(self.process, steps)
        cols = self.process.cols
        a, b, g = latent_to_rates(
            z[:, cols.index("log_alpha")],
            z[:, cols.index("rho")],
            z[:, cols.index("omega")],
        )
        row0 = self.stage1.loc[self.origin]
        traj = _integrate(
            row0, a[None, :], b[None, :], g[None, :], **self._integration_kwargs()
        )
        idx = self.forecast_index(steps)
        frame = {"alpha": a, "beta": b, "gamma": g}
        for key in ("S", "I", "R", "D", "C", "new_cases", "new_deaths"):
            frame[key] = traj[key][0]
        if reseasonalize:
            fc_c = self.stage1.attrs.get("origin_weekday_C")
            fc_d = self.stage1.attrs.get("origin_weekday_D")
            if fc_c is not None:
                frame["new_cases"] = reseasonalize_daily_forecast(
                    frame["new_cases"], idx, fc_c
                )
            if fc_d is not None:
                frame["new_deaths"] = reseasonalize_daily_forecast(
                    frame["new_deaths"], idx, fc_d
                )
        return pd.DataFrame(frame, index=idx)

    # ------------------------------------------------------------------
    # Monte Carlo
    # ------------------------------------------------------------------

    def _rates_from_latent(self, z: np.ndarray):
        cols = self.process.cols
        n_paths, steps, _ = z.shape
        a, b, g = latent_to_rates(
            z[:, :, cols.index("log_alpha")].reshape(-1),
            z[:, :, cols.index("rho")].reshape(-1),
            z[:, :, cols.index("omega")].reshape(-1),
        )
        shape = (n_paths, steps)
        return a.reshape(shape), b.reshape(shape), g.reshape(shape)

    def _estimate_negbin_dispersion(self, min_disp: float) -> Tuple[float, float]:
        """Causal method-of-moments Negative Binomial dispersion from Stage 1."""
        out = []
        for raw_col, sm_col in (("C", "C"), ("D", "D")):
            raw_vals = self.raw_data[raw_col].to_numpy(dtype=float)
            raw_inc = np.maximum(
                np.diff(np.concatenate([[raw_vals[0]], raw_vals])), 0.0
            )
            sm_vals = self.stage1[sm_col].to_numpy(dtype=float)
            sm_inc = np.maximum(np.diff(np.concatenate([[sm_vals[0]], sm_vals])), 0.0)
            m = min(len(raw_inc), len(sm_inc))
            if m < 8:
                out.append(50.0)
                continue
            r_tail = raw_inc[-m:]
            s_tail = np.maximum(sm_inc[-m:], 1.0)
            excess = np.maximum((r_tail - s_tail) ** 2 - s_tail, 0.0)
            mean_sq = float(np.mean(s_tail**2))
            mean_ex = float(np.mean(excess))
            phi = mean_sq / mean_ex if mean_ex > 1e-6 else 1e4
            out.append(float(np.clip(phi, min_disp, 1e4)))
        return out[0], out[1]

    def simulate(
        self,
        steps: int,
        n_paths: int = 1000,
        seed: SeedLike = None,
        rng: Optional[np.random.Generator] = None,
        reseasonalize: bool = True,
    ) -> PredictivePaths:
        """VAR Monte Carlo predictive sample over ``H`` steps.

        Each of the ``M = n_paths`` paths draws one innovation per step, maps
        the latent path to admissible rates, and integrates it through the
        guarded recursion. When ``uncertainty_config.enabled`` is True, paths
        also sample Stage 1 delay uncertainty, Stage 2 Kilian/residual
        bootstrap uncertainty, empirical non-Gaussian residuals, and Negative
        Binomial count observation noise.
        """
        self._require_fit()
        steps = _whole_number(steps, "steps")
        n_paths = _whole_number(n_paths, "n_paths")
        generator = rng if rng is not None else np.random.default_rng(seed)
        row0 = self.stage1.loc[self.origin]
        int_kwargs = self._integration_kwargs()

        point = self.forecast(steps, reseasonalize=False)
        z0 = simulate_latent_paths(self.process, steps, 1, rng=None)
        a0, b0, g0 = self._rates_from_latent(z0)
        traj0 = _integrate(row0, a0, b0, g0, **int_kwargs)
        for name in ("new_cases", "new_deaths"):
            ref = point[name].to_numpy(dtype=float)
            sim = traj0[name][0]
            rel = float(np.max(np.abs(sim - ref) / np.maximum(np.abs(ref), 1.0)))
            if rel > MC_PARITY_REL_TOL:
                raise RuntimeError(
                    "Zero-noise Monte Carlo path differs from the point forecast "
                    f"({name}): maximum relative difference {rel:.3e}"
                )

        u_cfg = self.uncertainty_config
        if u_cfg is None or not u_cfg.enabled:
            z = simulate_latent_paths(self.process, steps, int(n_paths), generator)
            a, b, g = self._rates_from_latent(z)
            traj = _integrate(row0, a, b, g, **int_kwargs)
        else:
            # Three-layer forward uncertainty (Stage 1 delay + Stage 2 bootstrap/empirical + NB noise)
            proc = self.process
            k = len(proc.varying_cols)
            p = proc.k_ar
            col_pos = {c: i for i, c in enumerate(proc.cols)}
            var_pos = [col_pos[c] for c in proc.varying_cols]
            z = np.empty((int(n_paths), steps, len(proc.cols)), dtype=float)
            for c, val in proc.const_values.items():
                z[:, :, col_pos[c]] = val

            # Layer 2: parameter bootstrap pool + empirical residual resampling
            boot_procs = [proc]
            if (
                u_cfg.parameter_bootstrap
                and k > 0
                and proc.std_residuals is not None
                and len(proc.std_residuals) >= 6
                and self.stage2_config is not None
            ):
                n_boot = min(int(u_cfg.n_bootstrap), int(n_paths))
                res_pool = proc.std_residuals
                fit_vals = self.fit_frame[list(proc.varying_cols)].to_numpy(dtype=float)
                n_fit = len(fit_vals)
                for _ in range(max(0, n_boot - 1)):
                    pseudo = fit_vals.copy()
                    draw_idx = generator.integers(0, len(res_pool), size=n_fit - p)
                    for t_i in range(p, n_fit):
                        mean_i = proc.intercept.copy()
                        for lag_i in range(1, p + 1):
                            mean_i = (
                                mean_i + pseudo[t_i - lag_i] @ proc.coefs[lag_i - 1].T
                            )
                        pseudo[t_i] = mean_i + res_pool[draw_idx[t_i - p]]
                    pseudo_df = self.fit_frame.copy()
                    for j_idx, col_name in enumerate(proc.varying_cols):
                        pseudo_df[col_name] = pseudo[:, j_idx]
                    try:
                        boot_procs.append(
                            fit_damped_latent_process(
                                pseudo_df,
                                self.max_lag,
                                stage1=self.stage1,
                                config=self.stage2_config,
                                exog=self.exog,
                            )
                        )
                    except (ValueError, np.linalg.LinAlgError) as exc:
                        _LOGGER.debug(
                            "Skipping infeasible bootstrap replicate: %s", exc
                        )

            if k > 0:
                res_pool = proc.std_residuals
                use_emp = (
                    u_cfg.empirical_residuals
                    and res_pool is not None
                    and len(res_pool) >= 5
                )
                for j in range(int(n_paths)):
                    bp = boot_procs[j % len(boot_procs)]
                    hist = bp.history.copy()
                    exog_v = float(bp.exog_last)
                    for h in range(steps):
                        mean_h = bp.intercept.copy()
                        for lag_i in range(1, bp.k_ar + 1):
                            mean_h = (
                                mean_h + hist[bp.k_ar - lag_i] @ bp.coefs[lag_i - 1].T
                            )
                        if bp.exog_coefs is not None:
                            mean_h = mean_h + bp.exog_coefs * exog_v
                            exog_v = float(bp.exog_ar1) * exog_v
                        if use_emp:
                            innov = res_pool[int(generator.integers(0, len(res_pool)))]
                        else:
                            innov = (
                                generator.standard_normal(k)
                                @ np.linalg.cholesky(bp.sigma_u + 1e-10 * np.eye(k)).T
                            )
                        y_new = mean_h + innov
                        z[j, h, var_pos] = y_new
                        if bp.k_ar > 0:
                            hist = np.vstack([hist[1:], y_new[None, :]])

            a, b, g = self._rates_from_latent(z)

            # Layer 1: stratified Stage 1 delay-kernel perturbation of origin state
            row0_pool = [(row0, int_kwargs)]
            if u_cfg.delay_rel_sd > 0.0 and len(self.raw_data) > self.recovery_lag + 3:
                q_grid = np.linspace(-1.28, 1.28, 5)
                for z_q in q_grid:
                    if abs(z_q) < 1e-9:
                        continue
                    lag_q = max(
                        1,
                        int(
                            round(self.recovery_lag * (1.0 + u_cfg.delay_rel_sd * z_q))
                        ),
                    )
                    if len(self.raw_data) <= lag_q + 2:
                        continue
                    try:
                        s1_cfg_q = self.stage1_config
                        if (
                            s1_cfg_q is not None
                            and s1_cfg_q.recovery_kernel is not None
                        ):
                            s1_cfg_q = dataclasses.replace(
                                s1_cfg_q,
                                recovery_kernel=tuple(
                                    make_erlang_kernel(float(lag_q), shape_k=4).tolist()
                                ),
                            )
                        st_q, _ = reconstruct_latent_rates(
                            self.raw_data,
                            self.window,
                            self.frequency,
                            lag_q,
                            stage1_config=s1_cfg_q,
                        )
                        r_q = st_q.iloc[-1]
                        if float(r_q["I"]) > 0.0:
                            kw_q = dict(int_kwargs)
                            dk = (
                                self.stage1_config.death_kernel
                                if self.stage1_config is not None
                                else None
                            )
                            if dk is not None:
                                c_q = st_q["C"].to_numpy(dtype=float)
                                dc_q = np.empty_like(c_q)
                                dc_q[0] = max(c_q[0], 0.0)
                                dc_q[1:] = np.maximum(np.diff(c_q), 0.0)
                                kw_q["recent_new_cases"] = dc_q[-len(dk) :]
                                kw_q["death_kernel_scale"] = float(
                                    st_q.attrs.get("death_kernel_scale", 1.0)
                                )
                            row0_pool.append((r_q, kw_q))
                    except (ValueError, np.linalg.LinAlgError) as exc:
                        _LOGGER.debug(
                            "Skipping infeasible bootstrap replicate: %s", exc
                        )

            traj = {
                key: np.empty((int(n_paths), steps), dtype=float)
                for key in ("S", "I", "R", "D", "C", "new_cases", "new_deaths")
            }
            for j in range(int(n_paths)):
                r_j, kw_j = row0_pool[int(generator.integers(0, len(row0_pool)))]
                single = _integrate(
                    r_j, a[j : j + 1], b[j : j + 1], g[j : j + 1], **kw_j
                )
                for key in traj:
                    traj[key][j] = single[key][0]

            # Layer 3: Negative Binomial observation noise
            if u_cfg.negbin_observation:
                phi_c, phi_d = self._estimate_negbin_dispersion(u_cfg.min_dispersion)
                for key, phi in (("new_cases", phi_c), ("new_deaths", phi_d)):
                    mu = np.maximum(traj[key], 0.0)
                    pos = mu > 0.0
                    if pos.any():
                        lam = np.zeros_like(mu)
                        lam[pos] = generator.gamma(phi, mu[pos] / phi)
                        traj[key] = np.where(pos, generator.poisson(lam), 0.0)

        idx = self.forecast_index(steps)
        if reseasonalize:
            fc_c = self.stage1.attrs.get("origin_weekday_C")
            fc_d = self.stage1.attrs.get("origin_weekday_D")
            if fc_c is not None:
                traj["new_cases"] = reseasonalize_daily_forecast(
                    traj["new_cases"], idx, fc_c
                )
            if fc_d is not None:
                traj["new_deaths"] = reseasonalize_daily_forecast(
                    traj["new_deaths"], idx, fc_d
                )

        return PredictivePaths(
            index=idx,
            new_cases=traj["new_cases"],
            new_deaths=traj["new_deaths"],
            active=traj["I"],
            alpha=a,
            beta=b,
            gamma=g,
            psd_fallback=covariance_uses_psd_fallback(self.process.sigma_u),
        )

    def __repr__(self) -> str:
        state = (
            f"origin={self.origin.date()}, var_path={self.var_path}, "
            f"lag={self.selected_lag}"
            if self.process is not None
            else "not fitted"
        )
        return (
            f"ConstrainedSIRDModel(window={self.window}, frequency={self.frequency!r}, "
            f"recovery_lag={self.recovery_lag}, max_lag={self.max_lag}; {state})"
        )
