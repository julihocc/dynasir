"""Constrained dynamic SIRD forecasting with VAR Monte Carlo paths (v1.1.0).

This subpackage holds the forecasting configuration validated in the DynaSIR
manuscript and prototyped in ``julihocc/dynasir-companion-code``:

- ``transforms``: bounded logit and the stick-breaking map, which keeps
  ``beta(t) + gamma(t) < 1`` for every forecast;
- ``reconstruction``: causal Stage 1 (guarded compartments and latent rates);
- ``latent``: Stage 2 latent process, point forecast and Monte Carlo paths;
- ``dynamics``: guarded forward SIRD recursion;
- ``model``: :class:`ConstrainedSIRDModel`, which ties them together.

It is additive: :class:`dynasir.Model` keeps its 1.0.0 behaviour.
"""

from .dynamics import backward_increments, simulate_sird_guarded
from .latent import (
    MIN_LATENT_COL_STD,
    LatentProcess,
    Stage2Config,
    companion_spectral_radius,
    compute_equilibrium_anchor,
    covariance_factor,
    covariance_uses_psd_fallback,
    enforce_spectral_radius,
    estimate_shock_scales,
    fit_damped_latent_process,
    fit_latent_process,
    forecast_latent_point,
    simulate_latent_paths,
)
from .model import (
    MC_PARITY_REL_TOL,
    ConstrainedSIRDModel,
    PredictivePaths,
    UncertaintyConfig,
)
from .observation import (
    Stage1Config,
    causal_delay_convolve,
    causal_hampel_filter,
    causal_weekday_factors,
    make_erlang_kernel,
    reseasonalize_daily_forecast,
)
from .reconstruction import (
    BETA_OBS_TOL,
    I_ZERO_REL_TOL,
    LATENT_COLUMNS,
    reconstruct_latent_rates,
)
from .transforms import (
    EPS,
    bounded_inv_logit,
    bounded_logit,
    latent_to_rates,
    stick_breaking_forward,
    stick_breaking_inverse,
)

__all__ = [
    "BETA_OBS_TOL",
    "EPS",
    "I_ZERO_REL_TOL",
    "LATENT_COLUMNS",
    "MC_PARITY_REL_TOL",
    "MIN_LATENT_COL_STD",
    "ConstrainedSIRDModel",
    "LatentProcess",
    "PredictivePaths",
    "Stage1Config",
    "Stage2Config",
    "UncertaintyConfig",
    "backward_increments",
    "bounded_inv_logit",
    "bounded_logit",
    "causal_delay_convolve",
    "causal_hampel_filter",
    "causal_weekday_factors",
    "companion_spectral_radius",
    "compute_equilibrium_anchor",
    "covariance_factor",
    "covariance_uses_psd_fallback",
    "enforce_spectral_radius",
    "estimate_shock_scales",
    "fit_damped_latent_process",
    "fit_latent_process",
    "forecast_latent_point",
    "latent_to_rates",
    "make_erlang_kernel",
    "reconstruct_latent_rates",
    "reseasonalize_daily_forecast",
    "simulate_latent_paths",
    "simulate_sird_guarded",
    "stick_breaking_forward",
    "stick_breaking_inverse",
]
