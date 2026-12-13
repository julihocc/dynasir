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
    covariance_factor,
    covariance_uses_psd_fallback,
    fit_latent_process,
    forecast_latent_point,
    simulate_latent_paths,
)
from .model import MC_PARITY_REL_TOL, ConstrainedSIRDModel, PredictivePaths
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
    "backward_increments",
    "bounded_inv_logit",
    "bounded_logit",
    "covariance_factor",
    "covariance_uses_psd_fallback",
    "fit_latent_process",
    "forecast_latent_point",
    "latent_to_rates",
    "reconstruct_latent_rates",
    "simulate_latent_paths",
    "simulate_sird_guarded",
    "stick_breaking_forward",
    "stick_breaking_inverse",
]
