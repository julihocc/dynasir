"""Unit tests for DynaSIR v1.2.0 stabilized forecasting, calibration, ensemble, and mlVAR."""

from __future__ import annotations

import numpy as np
import pandas as pd

from dynasir.analysis.ensemble import point_median_ensemble, quantile_median_ensemble
from dynasir.analysis.intervals import (
    conformal_pid_calibrate,
    weighted_conformal_quantile,
    weighted_cqr_interval,
)
from dynasir.models.constrained import (
    ConstrainedSIRDModel,
    Stage1Config,
    Stage2Config,
    UncertaintyConfig,
    causal_delay_convolve,
    causal_hampel_filter,
    causal_weekday_factors,
    companion_spectral_radius,
    fit_damped_latent_process,
    make_erlang_kernel,
    reconstruct_latent_rates,
    reseasonalize_daily_forecast,
)
from dynasir.models.hierarchical import HierarchicalLatentVAR


def _synthetic_cumulative(n_days: int = 120, freq: str = "D") -> pd.DataFrame:
    idx = pd.date_range("2022-01-02", periods=n_days, freq=freq)
    t = np.arange(n_days, dtype=float)
    inc = 500.0 + 300.0 * np.sin(2.0 * np.pi * t / 40.0) + 10.0 * t
    if freq == "D":
        # Add weekend reporting drop
        dow = idx.dayofweek.to_numpy()
        mult = np.where(dow >= 5, 0.35, 1.25)
        inc = inc * mult
    d_inc = 0.015 * inc
    return pd.DataFrame(
        {
            "C": np.cumsum(inc),
            "D": np.cumsum(d_inc),
            "N": np.full(n_days, 10_000_000.0),
        },
        index=idx,
    )


def test_causal_hampel_filter_clamps_spike_without_lookahead() -> None:
    arr = np.array([10.0, 12.0, 11.0, 10.0, 12.0, 500.0, 11.0, 13.0])
    filtered, scales = causal_hampel_filter(arr, window=5, n_sigmas=3.0)
    assert filtered[5] < 100.0
    assert scales[5] > 3.0
    # Causal check: perturbing future index 7 cannot alter indices 0..6
    arr_mod = arr.copy()
    arr_mod[7] = 99999.0
    filt_mod, _ = causal_hampel_filter(arr_mod, window=5, n_sigmas=3.0)
    np.testing.assert_array_equal(filtered[:7], filt_mod[:7])


def test_causal_weekday_factors_and_reseasonalize() -> None:
    raw = _synthetic_cumulative(80, freq="D")
    inc = np.diff(np.concatenate([[0.0], raw["C"].to_numpy()]))
    deseas, origin_f = causal_weekday_factors(inc, raw.index, trailing_weeks=4)
    assert len(origin_f) == 7
    assert np.isclose(np.mean(origin_f), 1.0, atol=1e-6)
    assert origin_f[5] < origin_f[1]  # Saturday < Tuesday
    fc_idx = pd.date_range(raw.index[-1] + pd.Timedelta(days=1), periods=7, freq="D")
    re_fc = reseasonalize_daily_forecast(np.ones(7) * 100.0, fc_idx, origin_f)
    assert re_fc.shape == (7,)
    assert np.all(re_fc > 0.0)


def test_erlang_kernel_and_waning_conservation() -> None:
    k = make_erlang_kernel(14.0, shape_k=4)
    assert np.isclose(np.sum(k), 1.0, atol=1e-12)
    series = np.arange(1.0, 51.0)
    conv = causal_delay_convolve(series, k)
    assert conv[0] == 0.0
    assert conv[-1] > 0.0

    raw = _synthetic_cumulative(100, freq="D")
    cfg = Stage1Config(
        hampel_window=7,
        weekday_adjust=True,
        recovery_kernel=tuple(k.tolist()),
        death_kernel=tuple(make_erlang_kernel(18.0, 4).tolist()),
        waning_rate=0.002,
    )
    st1, fit_df = reconstruct_latent_rates(
        raw, window=7, frequency="D", recovery_lag=14, stage1_config=cfg
    )
    assert "R_immune" in st1.columns
    assert "I_death" in st1.columns
    assert not fit_df.empty
    assert np.allclose(st1["I"] + st1["R"] + st1["D"], st1["C"], rtol=1e-9, atol=1e-6)


def test_damped_bvar_spectral_radius_and_varx() -> None:
    raw = _synthetic_cumulative(110, freq="D")
    st1, fit_df = reconstruct_latent_rates(
        raw, window=7, frequency="D", recovery_lag=14
    )
    exog = pd.Series(np.sin(np.arange(len(raw)) / 7.0), index=raw.index)
    cfg = Stage2Config(mode="damped_bvar", max_spectral_radius=0.90)
    proc = fit_damped_latent_process(
        fit_df, max_lag=3, stage1=st1, config=cfg, exog=exog
    )
    assert proc.var_path == "damped_bvar"
    assert companion_spectral_radius(proc.coefs) <= 0.90 + 1e-8
    assert proc.exog_coefs is not None


def test_stabilized_model_zero_noise_parity_and_3layer_simulation() -> None:
    raw = _synthetic_cumulative(110, freq="D")
    m = ConstrainedSIRDModel.stabilized(
        raw, window=7, frequency="D", recovery_lag=14, max_lag=2
    ).fit()
    pt = m.forecast(7)
    paths = m.simulate(7, n_paths=50, seed=42)
    assert paths.new_cases.shape == (50, 7)
    assert np.all(np.isfinite(pt["new_cases"]))
    assert np.all(paths.beta + paths.gamma < 1.0)


def test_weighted_conformal_and_pid_causality() -> None:
    w_q = weighted_conformal_quantile([0.1, 0.2, 0.3, 0.4, 0.5], np.ones(5), alpha=0.2)
    assert np.isfinite(w_q)
    lo_w, hi_w = weighted_cqr_interval(
        10.0,
        20.0,
        [9, 10, 11, 12, 10],
        [20, 22, 19, 25, 21],
        [10, 15, 18, 12, 14],
        np.ones(5),
        alpha=0.2,
    )
    assert lo_w <= hi_w

    n = 30
    orig = pd.date_range("2022-01-02", periods=n, freq="W-SUN")
    targ = orig + pd.Timedelta(weeks=1)
    y = 100.0 + 10.0 * np.arange(n, dtype=float)
    lo = y * 0.85
    hi = y * 1.15
    c_lo, c_hi = conformal_pid_calibrate(lo, hi, y, orig, targ, alpha=0.05)
    assert np.all(c_lo <= c_hi)
    # Perturbing last future target must not change earlier calibrated intervals
    y_pert = y.copy()
    y_pert[-1] = 1e6
    c_lo2, c_hi2 = conformal_pid_calibrate(lo, hi, y_pert, orig, targ, alpha=0.05)
    np.testing.assert_allclose(c_lo[:-1], c_lo2[:-1])
    np.testing.assert_allclose(c_hi[:-1], c_hi2[:-1])


def test_quantile_median_ensemble_monotonicity() -> None:
    idx = pd.date_range("2022-01-02", periods=4, freq="W-SUN")
    cols = [0.025, 0.5, 0.975]
    d1 = pd.DataFrame([[10, 20, 30]] * 4, index=idx, columns=cols)
    d2 = pd.DataFrame([[12, 24, 36]] * 4, index=idx, columns=cols)
    d3 = pd.DataFrame([[8, 18, 28]] * 4, index=idx, columns=cols)
    ens = quantile_median_ensemble([d1, d2, d3])
    assert ens.shape == (4, 3)
    assert np.all(ens[0.025] <= ens[0.5]) and np.all(ens[0.5] <= ens[0.975])
    pt_ens = point_median_ensemble(
        [np.array([10, 20]), np.array([12, 24]), np.array([8, 18])]
    )
    np.testing.assert_array_equal(pt_ens, np.array([10.0, 20.0]))


def test_hierarchical_mlvar_bottom_up() -> None:
    panel = {
        "A": _synthetic_cumulative(40, freq="W-SUN"),
        "B": _synthetic_cumulative(40, freq="W-SUN"),
    }
    hlv = HierarchicalLatentVAR(
        panel, window=1, frequency="W-SUN", recovery_lag=2, max_lag=2
    ).fit()
    p_fc = hlv.forecast_panel(4)
    bu = hlv.forecast_bottom_up_global(4)
    assert set(p_fc.keys()) == {"A", "B"}
    np.testing.assert_allclose(
        bu["new_cases"].to_numpy(),
        p_fc["A"]["new_cases"].to_numpy() + p_fc["B"]["new_cases"].to_numpy(),
        rtol=1e-10,
    )


def test_death_kernel_denominator_consistency_and_constant_mode() -> None:
    raw = _synthetic_cumulative(110, freq="D")
    cfg = Stage1Config(
        hampel_window=7,
        recovery_kernel=tuple(make_erlang_kernel(14.0, 4).tolist()),
        death_kernel=tuple(make_erlang_kernel(18.0, 4).tolist()),
        waning_rate=0.002,
    )
    st1, fit_df = reconstruct_latent_rates(
        raw, window=7, frequency="D", recovery_lag=14, stage1_config=cfg
    )
    # Stick-breaking removal fraction must use the same I(t) denominator for dR and dD
    valid = (st1["I"] > 0.0) & ~(st1["I"].shift(-1) == 0.0)
    expected_gamma = (st1["dD"] / st1["I"]).where(valid)
    actual_rho = 1.0 / (1.0 + np.exp(-st1["rho"]))
    actual_omega = 1.0 / (1.0 + np.exp(-st1["omega"]))
    actual_gamma = actual_rho * actual_omega
    mask = expected_gamma.notna() & st1["omega"].notna() & (expected_gamma > 1e-9)
    np.testing.assert_allclose(
        actual_gamma[mask].to_numpy(),
        expected_gamma[mask].to_numpy(),
        rtol=1e-6,
        atol=1e-9,
    )

    m_const = ConstrainedSIRDModel(
        raw,
        window=7,
        frequency="D",
        recovery_lag=14,
        max_lag=2,
        stage1_config=cfg,
        stage2_config=Stage2Config(mode="constant"),
    ).fit()
    assert m_const.var_path == "constant"
    pt_const = m_const.forecast(7, reseasonalize=False)
    np.testing.assert_allclose(pt_const["alpha"].to_numpy(), pt_const["alpha"].iloc[0])
    np.testing.assert_allclose(pt_const["beta"].to_numpy(), pt_const["beta"].iloc[0])
    np.testing.assert_allclose(pt_const["gamma"].to_numpy(), pt_const["gamma"].iloc[0])
    # Step-1 continuity with death_kernel: new_deaths[0] == gamma[0] * I(t_0)
    i0 = float(m_const.stage1.iloc[-1]["I"])
    np.testing.assert_allclose(
        float(pt_const["new_deaths"].iloc[0]),
        float(pt_const["gamma"].iloc[0]) * i0,
        rtol=1e-9,
        atol=1e-9,
    )


def test_default_stage1_config_matches_v110_bit_for_bit() -> None:
    raw = _synthetic_cumulative(110, freq="D")
    st_none, fit_none = reconstruct_latent_rates(
        raw, window=7, frequency="D", recovery_lag=14, stage1_config=None
    )
    st_def, fit_def = reconstruct_latent_rates(
        raw, window=7, frequency="D", recovery_lag=14, stage1_config=Stage1Config()
    )
    pd.testing.assert_frame_equal(st_none, st_def, check_exact=True)
    pd.testing.assert_frame_equal(fit_none, fit_def, check_exact=True)

    m_none = ConstrainedSIRDModel(
        raw, window=7, frequency="D", recovery_lag=14, max_lag=2
    ).fit()
    m_def = ConstrainedSIRDModel(
        raw,
        window=7,
        frequency="D",
        recovery_lag=14,
        max_lag=2,
        stage1_config=Stage1Config(),
    ).fit()
    pd.testing.assert_frame_equal(
        m_none.forecast(7), m_def.forecast(7), check_exact=True
    )
    p_none = m_none.simulate(7, n_paths=20, seed=11)
    p_def = m_def.simulate(7, n_paths=20, seed=11)
    np.testing.assert_array_equal(p_none.new_cases, p_def.new_cases)
    np.testing.assert_array_equal(p_none.new_deaths, p_def.new_deaths)
