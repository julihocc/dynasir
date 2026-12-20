"""Causal Stage 1: compartments and latent rate transforms from cumulative counts.

Input data are cumulative confirmed cases ``C``, cumulative deaths ``D`` and
the population ``N`` on a ``DatetimeIndex``. After smoothing with
:func:`dynasir.data.preprocessing.preprocess_data`, the compartments are
reconstructed with a recovery lag ``L`` (in periods):

    R_+(t) = max(C(t - L) - D(t), 0)
    I_raw(t) = C(t) - R_+(t) - D(t)
    I(t) = I_raw(t) if I_raw(t) > 1e-9 * max(|C(t)|, 1), else 0
    R(t) = max(C(t) - D(t), 0) where I(t) = 0, else R_+(t)
    S(t) = N(t) - C(t)

The zero tolerance removes float64 cancellation residue ("dust") where no
case is active. With forward differences ``dX(t) = X(t + 1) - X(t)`` the raw
rates of row ``t`` (the step from ``t`` to ``t + 1``) are

    alpha(t) = (S(t) + I(t)) dC(t) / (S(t) I(t))
    beta(t)  = dR(t) / I(t)
    gamma(t) = dD(t) / I(t)

A rate is unobserved (``NaN``) where its denominator is not positive. On a
cohort-exit row (``I(t) > 0`` and ``I(t + 1) = 0``) the reconstruction gives
``beta(t) + gamma(t) = 1 + dC(t) / I(t) >= 1`` by construction, so the
removal rates of those rows are unobserved too. ``omega`` is observed only
where ``beta(t) > 1e-9``.

The latent frame has the columns ``log_alpha``, ``rho`` (``logit`` of
``beta + gamma``) and ``omega`` (``logit`` of ``gamma / (beta + gamma)``).
The fit frame drops the recovery warm-up, which is the first ``L`` rows of the
smoothed series (there ``C(t - L)`` is not observed and the reconstruction
would set ``R = 0``), and the last row (its step leaves the training window).
It carries a value forward over at most ``L`` missing rows and drops the rows
that remain incomplete. Smoothing with a window ``w > 1`` removes the first
``w`` raw periods, so the warm-up is counted on the smoothed rows, not on the
raw ones; this matters when the data start in the middle of an epidemic.
"""

from __future__ import annotations

from typing import Optional, Tuple

import numpy as np
import pandas as pd

from ...data.frequency_handlers import base_frequency_code
from ...data.preprocessing import preprocess_data
from .observation import (
    Stage1Config,
    causal_delay_convolve,
    causal_hampel_filter,
    causal_weekday_factors,
)
from .transforms import EPS, bounded_logit

# Relative tolerance below which the reconstructed active stock is zero.
I_ZERO_REL_TOL = 1e-9
# Recovery rate above which the death share omega is observed.
BETA_OBS_TOL = 1e-9
# Names of the latent rate transforms, in forecasting order.
LATENT_COLUMNS = ("log_alpha", "rho", "omega")

_REQUIRED_COLUMNS = ("C", "D", "N")


def _check_inputs(raw_data: pd.DataFrame, recovery_lag: int) -> None:
    if not isinstance(raw_data, pd.DataFrame):
        raise TypeError("raw_data must be a pandas DataFrame")
    missing = [c for c in _REQUIRED_COLUMNS if c not in raw_data.columns]
    if missing:
        raise ValueError(
            f"raw_data must contain cumulative columns C, D and N; missing {missing}"
        )
    if not isinstance(raw_data.index, pd.DatetimeIndex):
        raise TypeError("raw_data must have a DatetimeIndex")
    if raw_data.index.has_duplicates or not raw_data.index.is_monotonic_increasing:
        raise ValueError("raw_data must have strictly increasing dates")
    if int(recovery_lag) != recovery_lag or int(recovery_lag) < 1:
        raise ValueError(
            "recovery_lag must be a positive whole number of periods, "
            f"got {recovery_lag}"
        )
    if len(raw_data) <= int(recovery_lag) + 1:
        raise ValueError(
            f"raw_data has {len(raw_data)} rows; at least recovery_lag + 2 = "
            f"{int(recovery_lag) + 2} are needed"
        )


def reconstruct_latent_rates(
    raw_data: pd.DataFrame,
    window: int,
    frequency: str,
    recovery_lag: int,
    stage1_config: Optional[Stage1Config] = None,
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Reconstruct compartments and the latent rate frame used for fitting.

    Input: raw cumulative data ``C, D, N`` observed up to the forecast origin
    (every row is used, so truncate the data first), the smoothing window, the
    pandas frequency (for example ``"D"`` or ``"W-SUN"``) and the recovery lag
    ``L`` in periods. Optional ``stage1_config`` enables causal Hampel spike
    filtering, weekday seasonal adjustment, distributed recovery and death
    delay kernels, and fixed-prior waning immunity. Output: ``(stage1, fit_frame)``.
    """
    _check_inputs(raw_data, recovery_lag)
    lag = int(recovery_lag)

    work_raw = raw_data[list(_REQUIRED_COLUMNS)].copy()
    origin_weekday_C: Optional[np.ndarray] = None
    origin_weekday_D: Optional[np.ndarray] = None
    if stage1_config is not None and (
        stage1_config.hampel_window is not None or stage1_config.weekday_adjust
    ):
        for col in ("C", "D"):
            vals = work_raw[col].to_numpy(dtype=float)
            inc = np.empty_like(vals)
            inc[0] = max(vals[0], 0.0)
            inc[1:] = np.diff(vals)
            if stage1_config.hampel_window is not None:
                inc, _ = causal_hampel_filter(
                    inc,
                    window=int(stage1_config.hampel_window),
                    n_sigmas=float(stage1_config.hampel_n_sigmas),
                )
            if stage1_config.weekday_adjust and base_frequency_code(frequency) == "D":
                inc, factors = causal_weekday_factors(
                    inc,
                    work_raw.index,
                    trailing_weeks=int(stage1_config.weekday_trailing_weeks),
                )
                if col == "C":
                    origin_weekday_C = factors
                else:
                    origin_weekday_D = factors
            work_raw[col] = np.cumsum(inc)

    df = preprocess_data(
        work_raw, window=window, frequency=frequency
    ).copy()
    if len(df) <= lag + 1:
        raise ValueError(
            f"The smoothed series has {len(df)} rows; at least recovery_lag + 2 = "
            f"{lag + 2} are needed"
        )
    if stage1_config is not None and stage1_config.recovery_kernel is not None:
        rec_kernel = np.asarray(stage1_config.recovery_kernel, dtype=float)
        c_lag = pd.Series(
            causal_delay_convolve(df["C"].to_numpy(dtype=float), rec_kernel),
            index=df.index,
        )
    else:
        c_lag = df["C"].shift(lag).fillna(0.0)

    r_hat = (c_lag - df["D"]).clip(lower=0.0)
    i_raw = df["C"] - r_hat - df["D"]
    zero_tol = I_ZERO_REL_TOL * df["C"].abs().clip(lower=1.0)
    i_hat = i_raw.where(i_raw > zero_tol, 0.0)
    r_hat = pd.Series(
        np.where(i_hat == 0.0, np.maximum(df["C"] - df["D"], 0.0), r_hat),
        index=df.index,
    )
    df["R"] = r_hat
    df["I"] = i_hat
    if stage1_config is not None and float(stage1_config.waning_rate) > 0.0:
        w_rate = max(0.0, min(1.0, float(stage1_config.waning_rate)))
        dr_back = np.diff(np.concatenate([[0.0], r_hat.to_numpy(dtype=float)]))
        r_imm = np.zeros(len(df), dtype=float)
        r_imm[0] = float(r_hat.iloc[0])
        for t_idx in range(len(df) - 1):
            r_imm[t_idx + 1] = max(
                (1.0 - w_rate) * r_imm[t_idx] + max(dr_back[t_idx + 1], 0.0), 0.0
            )
        df["R_immune"] = pd.Series(r_imm, index=df.index)
        df["S"] = (
            df["N"] - df["I"] - df["R_immune"] - df["D"]
        ).clip(lower=1.0)
    else:
        df["S"] = df["N"] - df["C"]

    for col in ("C", "S", "I", "R", "D"):
        df[f"d{col}"] = -df[col].diff(periods=-1)

    if stage1_config is not None and stage1_config.death_kernel is not None:
        dk = np.asarray(stage1_config.death_kernel, dtype=float)
        c_arr = df["C"].to_numpy(dtype=float)
        dc_back = np.empty_like(c_arr)
        dc_back[0] = max(c_arr[0], 0.0)
        dc_back[1:] = np.maximum(np.diff(c_arr), 0.0)
        i_death_arr = causal_delay_convolve(dc_back, dk)
        df["I_death"] = pd.Series(i_death_arr, index=df.index)
        buf_hist = dc_back[-len(dk) :]
        if len(buf_hist) < len(dk):
            buf_hist = np.concatenate([np.zeros(len(dk) - len(buf_hist)), buf_hist])
        i_death_origin = float(np.dot(dk, buf_hist[::-1]))
        i_origin = float(df["I"].iloc[-1])
        tol_origin = float(zero_tol.iloc[-1])
        df.attrs["death_kernel_scale"] = (
            float(i_origin / i_death_origin)
            if (i_origin > 0.0 and i_death_origin > tol_origin)
            else 1.0
        )

    denom = df["S"] + df["I"]
    valid_i = (df["I"] > 0.0) & (df["S"] > 0.0) & (denom > 0.0)
    exit_row = (df["I"] > 0.0) & (df["I"].shift(-1) == 0.0)
    valid_rem = (df["I"] > 0.0) & ~exit_row
    with np.errstate(divide="ignore", invalid="ignore"):
        a_clean = ((denom * df["dC"]) / (df["S"] * df["I"])).where(valid_i)
        b_clean = (df["dR"] / df["I"]).where(valid_rem)
        g_clean = (df["dD"] / df["I"]).where(valid_rem)
    a_clean = a_clean.replace([np.inf, -np.inf], np.nan)
    b_clean = b_clean.replace([np.inf, -np.inf], np.nan)
    g_clean = g_clean.replace([np.inf, -np.inf], np.nan)

    b_pos = b_clean.clip(lower=0.0)
    g_pos = g_clean.clip(lower=0.0)
    rho_raw = (b_pos + g_pos).where(valid_rem)
    obs_omega_mask = valid_rem & (b_clean > BETA_OBS_TOL) & ((b_pos + g_pos) > 0.0)
    with np.errstate(divide="ignore", invalid="ignore"):
        omega_raw = (g_pos / (b_pos + g_pos)).where(obs_omega_mask)

    latent = pd.DataFrame(
        {
            "log_alpha": np.log(np.clip(a_clean, EPS, None)),
            "rho": bounded_logit(rho_raw),
            "omega": bounded_logit(omega_raw),
        },
        index=df.index,
    )
    for col in LATENT_COLUMNS:
        df[col] = latent[col]
    # Rows 0, ..., L - 1 of the smoothed series have no C(t - L).
    warmup_end = df.index[lag - 1]
    fit_frame = (
        latent.loc[latent.index > warmup_end].iloc[:-1].ffill(limit=lag).dropna()
    )
    if origin_weekday_C is not None:
        df.attrs["origin_weekday_C"] = origin_weekday_C
    if origin_weekday_D is not None:
        df.attrs["origin_weekday_D"] = origin_weekday_D
    return df, fit_frame
