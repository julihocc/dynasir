"""Hierarchical multilevel Stage 2 Vector Autoregression for national panels (v1.2.0).

Implements empirical-Bayes partial pooling of stick-breaking rate dynamics
across countries, separating shared cross-country fixed effects from
ridge-shrunk national random effects and supporting bottom-up global summation.
"""

from __future__ import annotations

import dataclasses
from typing import Dict, Mapping, Optional, Tuple, Union

import numpy as np
import pandas as pd

from .constrained.dynamics import backward_increments, simulate_sird_guarded
from .constrained.latent import (
    MIN_LATENT_COL_STD,
    LatentProcess,
    Stage2Config,
    compute_equilibrium_anchor,
    enforce_spectral_radius,
    estimate_shock_scales,
    simulate_latent_paths,
)
from .constrained.observation import Stage1Config
from .constrained.reconstruction import LATENT_COLUMNS, reconstruct_latent_rates
from .constrained.transforms import latent_to_rates
from ..data.frequency_handlers import make_forecast_index


@dataclasses.dataclass(frozen=True)
class HierarchicalEntityState:
    """Fitted Stage 1 and hierarchical Stage 2 state for one panel entity."""

    name: str
    stage1: pd.DataFrame
    fit_frame: pd.DataFrame
    process: LatentProcess


class HierarchicalLatentVAR:
    """Multilevel mixed-effect Stage 2 VAR across aligned panel entities.

    At forecast origin ``stop``, each entity ``c`` undergoes causal Stage 1
    reconstruction up to ``stop``. Centered latent deviations are pooled across
    all entities to estimate shared damped transition matrices ``A_i`` (fixed
    effects), and entity-specific deviations ``B_{c,i}`` are shrunk toward
    zero by ridge penalty ``random_effect_l2``.
    """

    def __init__(
        self,
        panel_raw: Mapping[str, pd.DataFrame],
        window: int = 1,
        frequency: str = "W-SUN",
        recovery_lag: int = 2,
        max_lag: int = 3,
        stop: Optional[Union[str, pd.Timestamp]] = None,
        stage1_config: Optional[Stage1Config] = None,
        stage2_config: Optional[Stage2Config] = None,
        random_effect_l2: float = 15.0,
    ) -> None:
        if not panel_raw:
            raise ValueError("panel_raw must contain at least one entity")
        self.panel_raw = {k: v.copy() for k, v in panel_raw.items()}
        self.window = int(window)
        self.frequency = frequency
        self.recovery_lag = int(recovery_lag)
        self.max_lag = int(max_lag)
        self.stop = pd.Timestamp(stop) if stop is not None else None
        self.stage1_config = stage1_config
        self.stage2_config = (
            stage2_config
            if stage2_config is not None
            else Stage2Config(mode="damped_bvar")
        )
        self.random_effect_l2 = float(random_effect_l2)
        self.entities: Dict[str, HierarchicalEntityState] = {}
        self.fixed_coefs: Optional[np.ndarray] = None
        self.varying_cols: Tuple[str, ...] = ()

    def fit(self) -> "HierarchicalLatentVAR":
        """Reconstruct Stage 1 per entity and fit pooled plus random-effect VAR."""
        stage1_map: Dict[str, pd.DataFrame] = {}
        fit_map: Dict[str, pd.DataFrame] = {}
        anchors: Dict[str, Dict[str, float]] = {}

        for name, raw_df in self.panel_raw.items():
            sub = (
                raw_df.loc[raw_df.index <= self.stop]
                if self.stop is not None
                else raw_df
            )
            st1, fit_df = reconstruct_latent_rates(
                sub,
                self.window,
                self.frequency,
                self.recovery_lag,
                stage1_config=self.stage1_config,
            )
            if fit_df.empty:
                continue
            stage1_map[name] = st1
            fit_map[name] = fit_df
            anchors[name] = compute_equilibrium_anchor(
                fit_df, stage1=st1, anchor_window=self.stage2_config.anchor_window
            )

        if not fit_map:
            raise ValueError("No entity has a non-empty latent fit frame")

        cols = tuple(LATENT_COLUMNS)
        # Varying columns across the pooled panel
        pooled_frame = pd.concat(list(fit_map.values()), axis=0)
        col_std = pooled_frame.std(ddof=1)
        varying = tuple(
            c
            for c in cols
            if np.isfinite(col_std[c]) and col_std[c] >= MIN_LATENT_COL_STD
        )
        self.varying_cols = varying
        k = len(varying)
        min_rows = min(len(df) for df in fit_map.values())
        p = max(1, min(self.max_lag, max(1, (min_rows - 3) // max(1, k))))

        if k == 0:
            self.fixed_coefs = np.empty((0, 0, 0))
            for name, fit_df in fit_map.items():
                const_vals = {c: float(fit_df[c].iloc[-1]) for c in cols}
                proc = LatentProcess(
                    cols=cols,
                    varying_cols=(),
                    const_values=const_vals,
                    intercept=np.empty(0),
                    coefs=np.empty((0, 0, 0)),
                    sigma_u=np.empty((0, 0)),
                    history=np.empty((0, 0)),
                    var_path="constant",
                    lag_bound=1,
                )
                self.entities[name] = HierarchicalEntityState(
                    name=name, stage1=stage1_map[name], fit_frame=fit_df, process=proc
                )
            return self

        # Build pooled weighted design matrices
        x_list, y_list, w_list = [], [], []
        entity_xyw: Dict[
            str, Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]
        ] = {}
        for name, fit_df in fit_map.items():
            vals = fit_df[list(varying)].to_numpy(dtype=float)
            z_bar = np.array([anchors[name][c] for c in varying], dtype=float)
            centered = vals - z_bar[None, :]
            scales = estimate_shock_scales(
                vals, threshold=self.stage2_config.shock_threshold
            )
            n_r = len(vals)
            if n_r <= p + 1:
                continue
            y_c = centered[p:]
            w_c = 1.0 / (scales[p:] ** 2)
            x_c = np.hstack([centered[p - i : n_r - i] for i in range(1, p + 1)])
            x_list.append(x_c)
            y_list.append(y_c)
            w_list.append(w_c)
            entity_xyw[name] = (x_c, y_c, w_c, vals, z_bar)

        x_pool = np.vstack(x_list)
        y_pool = np.vstack(y_list)
        w_pool = np.concatenate(w_list)
        wx_pool = x_pool * w_pool[:, None]
        xtwx_pool = wx_pool.T @ x_pool

        cfg = self.stage2_config
        sigma_eq = np.maximum(np.std(np.diff(y_pool, axis=0), axis=0, ddof=1), 1e-3)
        fixed_coefs = np.zeros((p, k, k), dtype=float)
        for eq in range(k):
            prior_mean = np.zeros(p * k, dtype=float)
            prior_prec = np.zeros(p * k, dtype=float)
            for lag_i in range(1, p + 1):
                decay = float(lag_i) ** float(cfg.minnesota_decay)
                for j in range(k):
                    idx = (lag_i - 1) * k + j
                    if j == eq:
                        if lag_i == 1:
                            prior_mean[idx] = float(cfg.own_lag_mean)
                        sd_p = float(cfg.minnesota_lambda1) / decay
                    else:
                        sd_p = (
                            float(cfg.minnesota_lambda1)
                            * float(cfg.minnesota_lambda2)
                            * float(sigma_eq[eq])
                            / (decay * float(sigma_eq[j]))
                        )
                    prior_prec[idx] = 1.0 / max(sd_p**2, 1e-10)
            sol = np.linalg.solve(
                xtwx_pool + np.diag(prior_prec),
                wx_pool.T @ y_pool[:, eq] + prior_prec * prior_mean,
            )
            for lag_i in range(1, p + 1):
                fixed_coefs[lag_i - 1, eq, :] = sol[(lag_i - 1) * k : lag_i * k]

        fixed_coefs = enforce_spectral_radius(
            fixed_coefs, max_radius=float(cfg.max_spectral_radius)
        )
        self.fixed_coefs = fixed_coefs
        fixed_flat = np.hstack([fixed_coefs[i] for i in range(p)])  # (k, p*k)

        # Empirical-Bayes shrunk country random effects
        for name, (x_c, y_c, w_c, vals, z_bar) in entity_xyw.items():
            fit_df = fit_map[name]
            const_vals = {
                c: float(fit_df[c].iloc[-1]) for c in cols if c not in varying
            }
            wx_c = x_c * w_c[:, None]
            lhs_c = wx_c.T @ x_c + self.random_effect_l2 * np.eye(p * k)
            y_pred_fixed = x_c @ fixed_flat.T
            res_fixed = y_c - y_pred_fixed
            delta_b = np.linalg.solve(lhs_c, wx_c.T @ res_fixed)  # (p*k, k)
            coefs_c = fixed_coefs.copy()
            for lag_i in range(1, p + 1):
                coefs_c[lag_i - 1] += delta_b[(lag_i - 1) * k : lag_i * k, :].T
            coefs_c = enforce_spectral_radius(
                coefs_c, max_radius=float(cfg.max_spectral_radius)
            )
            intercept_c = (np.eye(k) - np.sum(coefs_c, axis=0)) @ z_bar

            pred_c = np.zeros_like(y_c)
            for lag_i in range(1, p + 1):
                pred_c += x_c[:, (lag_i - 1) * k : lag_i * k] @ coefs_c[lag_i - 1].T
            resid_c = (y_c - pred_c) * np.sqrt(w_c)[:, None]
            sigma_u_c = (resid_c.T @ resid_c) / max(len(y_c) - 1, 1)

            proc = LatentProcess(
                cols=cols,
                varying_cols=varying,
                const_values=const_vals,
                intercept=intercept_c,
                coefs=coefs_c,
                sigma_u=sigma_u_c,
                history=vals[len(vals) - p :],
                var_path="damped_bvar",
                lag_bound=int(p),
                z_anchor=np.array([anchors[name][c] for c in cols], dtype=float),
                std_residuals=resid_c,
            )
            self.entities[name] = HierarchicalEntityState(
                name=name, stage1=stage1_map[name], fit_frame=fit_df, process=proc
            )
        return self

    def forecast_panel(self, steps: int) -> Dict[str, pd.DataFrame]:
        """Point forecast for every fitted entity in the panel."""
        if not self.entities:
            raise RuntimeError("Call fit() before forecasting")
        out: Dict[str, pd.DataFrame] = {}
        waning = float(self.stage1_config.waning_rate) if self.stage1_config else 0.0
        dk = self.stage1_config.death_kernel if self.stage1_config else None
        for name, ent in self.entities.items():
            z = simulate_latent_paths(ent.process, steps=steps, n_paths=1, rng=None)[0]
            cols = ent.process.cols
            a, b, g = latent_to_rates(
                z[:, cols.index("log_alpha")],
                z[:, cols.index("rho")],
                z[:, cols.index("omega")],
            )
            row0 = ent.stage1.iloc[-1]
            recent_cases = None
            if dk is not None:
                c_arr = ent.stage1["C"].to_numpy(dtype=float)
                dc_back = np.empty_like(c_arr)
                dc_back[0] = max(c_arr[0], 0.0)
                dc_back[1:] = np.maximum(np.diff(c_arr), 0.0)
                recent_cases = dc_back[-len(dk) :]
            r_imm0 = (
                float(row0["R_immune"])
                if "R_immune" in row0.index
                else float(row0["R"])
            )
            s_pt, i_pt, r_pt, d_pt = simulate_sird_guarded(
                float(row0["S"]),
                float(row0["I"]),
                float(row0["R"]),
                float(row0["D"]),
                float(row0["N"]),
                a,
                b,
                g,
                mixing_mode="active_pool",
                guard_nonneg=True,
                waning_rate=waning,
                r_immune0=r_imm0,
                death_kernel=dk,
                recent_new_cases=recent_cases,
                death_kernel_scale=float(
                    ent.stage1.attrs.get("death_kernel_scale", 1.0)
                ),
            )
            c_pt = i_pt + r_pt + d_pt
            idx = make_forecast_index(
                ent.stage1.index, steps=steps, frequency=self.frequency
            )
            out[name] = pd.DataFrame(
                {
                    "alpha": a,
                    "beta": b,
                    "gamma": g,
                    "S": s_pt,
                    "I": i_pt,
                    "R": r_pt,
                    "D": d_pt,
                    "C": c_pt,
                    "new_cases": backward_increments(c_pt, float(row0["C"])),
                    "new_deaths": backward_increments(d_pt, float(row0["D"])),
                },
                index=idx,
            )
        return out

    def forecast_bottom_up_global(
        self, steps: int, include_entities: Optional[Tuple[str, ...]] = None
    ) -> pd.DataFrame:
        """Sum entity-level incident forecasts into a bottom-up global trajectory."""
        panel_fc = self.forecast_panel(steps)
        keys = (
            list(include_entities)
            if include_entities is not None
            else list(panel_fc.keys())
        )
        first = panel_fc[keys[0]]
        agg = pd.DataFrame(
            0.0,
            index=first.index,
            columns=["S", "I", "R", "D", "C", "new_cases", "new_deaths"],
        )
        for k in keys:
            for col in agg.columns:
                agg[col] = agg[col] + panel_fc[k][col].to_numpy(dtype=float)
        return agg
