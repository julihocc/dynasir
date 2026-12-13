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
import warnings
from typing import Any, Dict, Optional, Sequence, Union

import numpy as np
import pandas as pd

from ...data.frequency_handlers import base_frequency_code, make_forecast_index
from .dynamics import backward_increments, simulate_sird_guarded
from .latent import (
    LatentProcess,
    covariance_uses_psd_fallback,
    fit_latent_process,
    forecast_latent_point,
    simulate_latent_paths,
)
from .reconstruction import reconstruct_latent_rates
from .transforms import latent_to_rates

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
    row0: pd.Series, alpha: np.ndarray, beta: np.ndarray, gamma: np.ndarray
) -> Dict[str, np.ndarray]:
    """Integrate rate paths of shape (M, H) from the origin state."""
    n_paths, steps = alpha.shape
    out = {
        key: np.empty((n_paths, steps), dtype=float)
        for key in ("S", "I", "R", "D", "C", "new_cases", "new_deaths")
    }
    s0, i0, r0, d0, n0, c0 = (float(row0[k]) for k in ("S", "I", "R", "D", "N", "C"))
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
    ) -> None:
        if not isinstance(raw_data, pd.DataFrame):
            raise TypeError("raw_data must be a pandas DataFrame")
        data = raw_data
        if stop is not None:
            data = raw_data.loc[raw_data.index <= pd.Timestamp(stop)]
        self.raw_data = data.copy()
        self.window = _whole_number(window, "window")
        self.frequency = frequency
        self.recovery_lag = _whole_number(recovery_lag, "recovery_lag")
        self.max_lag = _whole_number(max_lag, "max_lag")
        self.stage1: Optional[pd.DataFrame] = None
        self.fit_frame: Optional[pd.DataFrame] = None
        self.process: Optional[LatentProcess] = None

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
            self.raw_data, self.window, self.frequency, self.recovery_lag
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

    def forecast(self, steps: int) -> pd.DataFrame:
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
        traj = _integrate(row0, a[None, :], b[None, :], g[None, :])
        frame = {"alpha": a, "beta": b, "gamma": g}
        for key in ("S", "I", "R", "D", "C", "new_cases", "new_deaths"):
            frame[key] = traj[key][0]
        return pd.DataFrame(frame, index=self.forecast_index(steps))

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

    def simulate(
        self,
        steps: int,
        n_paths: int = 1000,
        seed: SeedLike = None,
        rng: Optional[np.random.Generator] = None,
    ) -> PredictivePaths:
        """VAR Monte Carlo predictive sample over ``H`` steps.

        Each of the ``M = n_paths`` paths draws one Gaussian innovation per
        step from the estimated innovation covariance, maps the latent path to
        admissible rates and integrates it through the guarded recursion.
        Before sampling, the zero-noise path is checked against
        :meth:`forecast`; a relative difference above ``MC_PARITY_REL_TOL``
        raises ``RuntimeError``, so the sample cannot come from a different
        model than the point forecast.

        Args:
            steps: Horizon ``H``.
            n_paths: Number of Monte Carlo paths ``M``.
            seed: Seed for ``numpy.random.default_rng`` (ignored when ``rng``
                is given).
            rng: Random generator to use.
        """
        self._require_fit()
        steps = _whole_number(steps, "steps")
        n_paths = _whole_number(n_paths, "n_paths")
        generator = rng if rng is not None else np.random.default_rng(seed)
        row0 = self.stage1.loc[self.origin]

        point = self.forecast(steps)
        z0 = simulate_latent_paths(self.process, steps, 1, rng=None)
        a0, b0, g0 = self._rates_from_latent(z0)
        traj0 = _integrate(row0, a0, b0, g0)
        for name in ("new_cases", "new_deaths"):
            ref = point[name].to_numpy(dtype=float)
            sim = traj0[name][0]
            rel = float(np.max(np.abs(sim - ref) / np.maximum(np.abs(ref), 1.0)))
            if rel > MC_PARITY_REL_TOL:
                raise RuntimeError(
                    "Zero-noise Monte Carlo path differs from the point forecast "
                    f"({name}): maximum relative difference {rel:.3e}"
                )

        z = simulate_latent_paths(self.process, steps, int(n_paths), generator)
        a, b, g = self._rates_from_latent(z)
        traj = _integrate(row0, a, b, g)
        return PredictivePaths(
            index=self.forecast_index(steps),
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
