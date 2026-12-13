"""Tests for the constrained SIRD forecaster backported for v1.1.0.

The reference implementation is the manuscript companion code
(``julihocc/dynasir-companion-code``, scripts ``rate_constraints_ablation.py``,
``rolling_origin_benchmark.py`` and ``probabilistic_rolling_benchmark.py``).
These tests check the mathematical properties on synthetic data; the
bit-for-bit parity with the companion code is checked there.
"""

import math
import warnings

import numpy as np
import pandas as pd
import pytest

from dynasir import ConstrainedSIRDModel, Model
from dynasir.models.constrained import (
    EPS,
    MC_PARITY_REL_TOL,
    LatentProcess,
    bounded_inv_logit,
    bounded_logit,
    covariance_factor,
    covariance_uses_psd_fallback,
    fit_latent_process,
    forecast_latent_point,
    latent_to_rates,
    reconstruct_latent_rates,
    simulate_latent_paths,
    simulate_sird_guarded,
    stick_breaking_forward,
    stick_breaking_inverse,
)

pytestmark = pytest.mark.filterwarnings("ignore::UserWarning")


def synthetic_epidemic(
    n_periods=260,
    freq="D",
    seed=3,
    base=0.115,
    amp=0.03,
    period=90.0,
    beta=0.1,
    gamma=0.002,
):
    """Cumulative C, D, N of a noisy discrete SIRD epidemic that is still active."""
    rng = np.random.default_rng(seed)
    population = 1e8
    s, i = population - 2000.0, 2000.0
    cases, deaths = [i], [0.0]
    for t in range(n_periods - 1):
        a = base + amp * np.sin(2 * np.pi * t / period)
        new = a * s * i / (s + i)
        s, i = s - new, i + new - (beta + gamma) * i
        cases.append(new * np.exp(rng.normal(0.0, 0.05)))
        deaths.append(gamma * i * np.exp(rng.normal(0.0, 0.05)))
    idx = pd.date_range("2021-01-03", periods=n_periods, freq=freq, name="date")
    return pd.DataFrame(
        {"C": np.cumsum(cases), "D": np.cumsum(deaths), "N": population}, index=idx
    )


def synthetic_weekly():
    return synthetic_epidemic(
        n_periods=120, freq="W-SUN", base=0.8, amp=0.2, period=30, beta=0.7, gamma=0.01
    )


def freeze_series(n_grow=80, n_freeze=40):
    """Cases grow and then stop: the active stock reaches zero."""
    grow = np.cumsum(np.linspace(50.0, 400.0, n_grow))
    cases = np.concatenate([grow, np.full(n_freeze, grow[-1])])
    idx = pd.date_range("2021-01-01", periods=len(cases), freq="D", name="date")
    return pd.DataFrame({"C": cases, "D": 0.01 * cases, "N": 1e6}, index=idx)


@pytest.fixture(scope="module")
def daily_raw():
    return synthetic_epidemic()


@pytest.fixture(scope="module")
def daily_model(daily_raw):
    return ConstrainedSIRDModel(
        daily_raw, window=7, frequency="D", recovery_lag=14, max_lag=3
    ).fit()


# ---------------------------------------------------------------------------
# Transforms
# ---------------------------------------------------------------------------


def test_stick_breaking_strict_bounds_and_roundtrip():
    z_grid = np.linspace(-500.0, 500.0, 41)
    zr, zw = np.meshgrid(z_grid, z_grid)
    beta, gamma = stick_breaking_inverse(zr.ravel(), zw.ravel())
    assert np.all(np.isfinite(beta)) and np.all(np.isfinite(gamma))
    assert np.all(beta > 0.0) and np.all(gamma > 0.0)
    assert np.all((beta + gamma) < 1.0)
    assert float(np.max(beta + gamma)) <= 1.0 - EPS + 1e-15

    b_hi, g_hi = stick_breaking_inverse(100.0, -5.0)
    assert isinstance(b_hi, float) and isinstance(g_hi, float)
    assert b_hi > 0.0 and g_hi > 0.0 and b_hi + g_hi < 1.0

    for b_in, g_in in [(0.05, 0.01), (0.20, 0.005), (0.80, 0.14), (1e-4, 1e-6)]:
        z_r, z_w = stick_breaking_forward(b_in, g_in)
        b_out, g_out = stick_breaking_inverse(z_r, z_w)
        assert abs(b_out - b_in) < 1e-12
        assert abs(g_out - g_in) < 1e-12


def test_stick_breaking_forward_marks_invalid_pairs_missing():
    z_r, z_w = stick_breaking_forward(
        np.array([0.0, np.nan, 0.1]), np.array([0.0, 0.1, 0.0])
    )
    assert np.isnan(z_r[0]) and np.isnan(z_w[0])
    assert np.isnan(z_r[1]) and np.isnan(z_w[1])
    assert np.isfinite(z_r[2])
    assert z_w[2] == pytest.approx(bounded_logit(EPS))


def test_bounded_logit_clips_and_keeps_missing_values():
    out = bounded_logit(np.array([-1.0, 0.0, 0.5, 1.0, 2.0, np.nan, np.inf]))
    assert out[2] == 0.0
    assert out[0] == out[1] == pytest.approx(np.log(EPS / (1 - EPS)))
    assert out[3] == out[4] == pytest.approx(-out[0])
    assert np.isnan(out[5]) and np.isnan(out[6])
    assert (
        bounded_inv_logit(np.array([np.nan]))[0]
        != bounded_inv_logit(np.array([np.nan]))[0]
    )
    assert bounded_inv_logit(1e6) == 1.0 - EPS
    assert bounded_inv_logit(-1e6) == EPS


def test_latent_to_rates_is_always_admissible():
    rng = np.random.default_rng(0)
    z = rng.normal(0.0, 30.0, size=(3, 5000))
    alpha, beta, gamma = latent_to_rates(z[0], z[1], z[2])
    assert np.all(alpha > 0.0) and np.all(np.isfinite(alpha))
    assert np.all(beta > 0.0) and np.all(gamma > 0.0)
    assert np.all(beta + gamma < 1.0)
    assert latent_to_rates(np.array([1000.0]), 0.0, 0.0)[0][0] == pytest.approx(
        np.exp(20.0)
    )


# ---------------------------------------------------------------------------
# Guarded recursion
# ---------------------------------------------------------------------------


def test_guarded_recursion_is_nonnegative_and_conserves_population():
    n0 = 1_000_000.0
    s0, i0, r0, d0 = 200.0, 500.0, 990_000.0, 9_300.0
    alpha = np.array([10.0, 5.0, -0.5, 2.0, 0.1])
    beta = np.array([0.85, 0.90, 0.70, -0.2, 0.50])
    gamma = np.array([0.45, 0.60, 0.50, 0.30, 0.60])
    for mode in ("active_pool", "total_pop"):
        S, I, R, D = simulate_sird_guarded(  # noqa: E741
            s0, i0, r0, d0, n0, alpha, beta, gamma, mixing_mode=mode
        )
        for arr in (S, I, R, D):
            assert np.all(arr >= 0.0)
        assert not np.any(np.signbit(I))
        assert float(np.max(np.abs((S + I + R + D) - n0))) < 1e-8

    S, I, R, D = simulate_sird_guarded(  # noqa: E741
        1_000.0,
        0.0,
        900.0,
        100.0,
        2_000.0,
        np.full(2, 0.5),
        np.full(2, 0.2),
        np.full(2, 0.05),
    )
    assert np.allclose(S, 1_000.0) and np.allclose(I, 0.0)
    assert np.allclose(R, 900.0) and np.allclose(D, 100.0)


def test_unguarded_recursion_matches_the_plain_equations():
    S, I, R, D = simulate_sird_guarded(  # noqa: E741
        900.0, 100.0, 0.0, 0.0, 1000.0, [0.5], [0.1], [0.05], guard_nonneg=False
    )
    new = 0.5 * 900.0 * 100.0 / 1000.0
    assert S[0] == pytest.approx(900.0 - new)
    assert I[0] == pytest.approx(100.0 + new - 15.0)
    assert R[0] == pytest.approx(10.0) and D[0] == pytest.approx(5.0)


def test_guarded_recursion_rejects_an_unknown_mixing_mode():
    with pytest.raises(ValueError, match="mixing_mode"):
        simulate_sird_guarded(1, 1, 0, 0, 2, [0.1], [0.1], [0.1], mixing_mode="other")


# ---------------------------------------------------------------------------
# Stage 1 reconstruction
# ---------------------------------------------------------------------------


def test_stage1_invariants_and_cohort_exit_rows_on_a_freeze():
    stage1, fit_frame = reconstruct_latent_rates(freeze_series(), 1, "D", 14)
    c = stage1["C"]
    assert np.allclose(stage1["I"] + stage1["R"] + stage1["D"], c, atol=1e-6 * c.max())
    assert (stage1["I"] >= 0.0).all() and (stage1["R"] >= 0.0).all()

    exit_mask = (stage1["I"] > 0.0) & (stage1["I"].shift(-1) == 0.0)
    assert int(exit_mask.sum()) >= 1
    # Removal rates on cohort-exit rows are unobserved, never saturated.
    assert stage1.loc[exit_mask, "rho"].isna().all()
    assert stage1.loc[exit_mask, "omega"].isna().all()
    with np.errstate(divide="ignore", invalid="ignore"):
        unmasked = ((stage1["dR"] + stage1["dD"]) / stage1["I"]).where(exit_mask)
    assert (unmasked.dropna() >= 1.0 - 1e-12).all()

    assert list(fit_frame.columns) == ["log_alpha", "rho", "omega"]
    assert fit_frame.notna().all().all()
    assert fit_frame.index.min() > freeze_series().index[13]
    assert fit_frame.index.max() < stage1.index[-1]


@pytest.mark.parametrize(
    "freq, window, lag",
    [("D", 7, 14), ("W-SUN", 3, 2)],
)
def test_warm_up_is_counted_on_the_smoothed_rows(freq, window, lag):
    """Data that start mid-epidemic: no row with an unobserved C(t - L) is fitted."""
    if freq == "D":
        raw = synthetic_epidemic().iloc[100:]
    else:
        raw = synthetic_weekly().iloc[30:]
    stage1, fit_frame = reconstruct_latent_rates(raw, window, freq, lag)
    # Smoothing drops the first `window` raw periods ...
    assert stage1.index[0] > raw.index[0]
    # ... and the warm-up is the first `lag` smoothed rows, where C(t - L) is missing.
    lagged = stage1["C"].shift(lag)
    assert lagged.loc[: stage1.index[lag - 1]].isna().all()
    assert fit_frame.index.min() > stage1.index[lag - 1]
    assert lagged.loc[fit_frame.index].notna().all()
    # Mid-epidemic, the last warm-up row (R = 0, then R jumps) has an outlying
    # logit(rho); it does not reach the fit frame.
    last_warm_up_rho = float(stage1["rho"].iloc[lag - 1])
    assert last_warm_up_rho > float(fit_frame["rho"].max()) + 1.0


def test_stage1_rejects_a_series_too_short_after_smoothing(daily_raw):
    with pytest.raises(ValueError, match="smoothed series"):
        reconstruct_latent_rates(daily_raw.iloc[:20], 7, "D", 14)


def test_stage1_validates_its_inputs(daily_raw):
    with pytest.raises(ValueError, match="missing"):
        reconstruct_latent_rates(daily_raw.drop(columns="N"), 7, "D", 14)
    with pytest.raises(TypeError, match="DatetimeIndex"):
        reconstruct_latent_rates(daily_raw.reset_index(drop=True), 7, "D", 14)
    with pytest.raises(ValueError, match="recovery_lag"):
        reconstruct_latent_rates(daily_raw, 7, "D", 1.5)
    with pytest.raises(ValueError, match="recovery_lag"):
        reconstruct_latent_rates(daily_raw, 7, "D", 0)
    with pytest.raises(ValueError, match="rows"):
        reconstruct_latent_rates(daily_raw.iloc[:10], 7, "D", 14)


# ---------------------------------------------------------------------------
# Latent process
# ---------------------------------------------------------------------------


def _latent_frame(overrides):
    rng = np.random.default_rng(0)
    values = rng.normal(0.0, 0.05, size=(100, 3)) + np.array([[-2.5, -2.5, -4.0]])
    idx = pd.date_range(end="2022-05-22", periods=100, freq="W-SUN")
    frame = pd.DataFrame(values, index=idx, columns=["log_alpha", "rho", "omega"])
    for col, val in overrides.items():
        frame[col] = val
    return frame


@pytest.mark.parametrize(
    "expected_path, overrides, expected_k_ar",
    [
        ("full_var", {}, 0),
        ("partial_var", {"omega": -4.0}, None),
        ("autoreg", {"rho": -2.5, "omega": -4.0}, 2),
        ("constant", {"log_alpha": -2.5, "rho": -2.5, "omega": -4.0}, 0),
    ],
)
def test_latent_branches_and_zero_noise_parity(expected_path, overrides, expected_k_ar):
    proc = fit_latent_process(_latent_frame(overrides), 2)
    assert proc.var_path == expected_path
    if expected_k_ar is not None:
        assert proc.k_ar == expected_k_ar
    assert proc.lag_bound == 2

    point = forecast_latent_point(proc, 4)
    zero_noise = simulate_latent_paths(proc, 4, 1, rng=None)[0]
    assert point.shape == (4, 3)
    assert np.allclose(zero_noise, point, rtol=1e-10, atol=1e-10)

    paths = simulate_latent_paths(proc, 4, 20, rng=np.random.default_rng(9))
    for col, val in overrides.items():
        assert np.all(paths[:, :, proc.cols.index(col)] == val)
    if expected_path == "constant":
        assert np.array_equal(paths, simulate_latent_paths(proc, 4, 20, rng=None))
    else:
        assert float(np.std(paths[:, :, 0])) > 0.0


def test_latent_process_rejects_empty_frames_and_bad_lags():
    with pytest.raises(ValueError, match="empty"):
        fit_latent_process(_latent_frame({}).iloc[:0], 2)
    with pytest.raises(ValueError, match="max_lag"):
        fit_latent_process(_latent_frame({}), 0)


def test_covariance_factor_falls_back_on_rank_deficient_matrices():
    proc = LatentProcess(
        cols=("a", "b"),
        varying_cols=("a", "b"),
        const_values={},
        intercept=np.zeros(2),
        coefs=np.zeros((1, 2, 2)),
        sigma_u=np.array([[0.04, 0.04], [0.04, 0.04]]),
        history=np.zeros((1, 2)),
        var_path="full_var",
        lag_bound=1,
    )
    assert covariance_uses_psd_fallback(proc.sigma_u)
    assert not covariance_uses_psd_fallback(np.eye(2))
    assert not covariance_uses_psd_fallback(np.empty((0, 0)))
    factor = covariance_factor(proc.sigma_u)
    assert np.allclose(factor @ factor.T, proc.sigma_u)
    paths = simulate_latent_paths(proc, 5, 25, np.random.default_rng(7))
    assert paths.shape == (25, 5, 2) and np.isfinite(paths).all()
    assert np.allclose(paths[:, :, 0], paths[:, :, 1])
    with pytest.raises(ValueError, match="not positive semidefinite"):
        covariance_factor(np.array([[1.0, 0.0], [0.0, -0.1]]))


# ---------------------------------------------------------------------------
# ConstrainedSIRDModel
# ---------------------------------------------------------------------------


def test_point_forecast_is_admissible_and_on_the_forecast_dates(daily_model):
    fc = daily_model.forecast(14)
    assert list(fc.columns) == [
        "alpha",
        "beta",
        "gamma",
        "S",
        "I",
        "R",
        "D",
        "C",
        "new_cases",
        "new_deaths",
    ]
    assert len(fc) == 14
    assert fc.index[0] == daily_model.origin + pd.Timedelta(days=1)
    assert (fc["beta"] > 0).all() and (fc["gamma"] > 0).all()
    assert ((fc["beta"] + fc["gamma"]) < 1).all()
    assert (fc[["S", "I", "R", "D"]] >= 0).all().all()
    population = float(daily_model.stage1["N"].iloc[-1])
    assert np.allclose(fc[["S", "I", "R", "D"]].sum(axis=1), population)
    assert daily_model.var_path == "full_var"
    assert 1 <= daily_model.selected_lag <= 3


def test_monte_carlo_paths_are_admissible_and_reproducible(daily_model):
    paths = daily_model.simulate(14, n_paths=200, seed=1)
    assert paths.n_paths == 200
    for arr in (paths.new_cases, paths.new_deaths, paths.active, paths.beta):
        assert arr.shape == (200, 14) and np.isfinite(arr).all()
    assert np.all(paths.beta + paths.gamma < 1.0)
    assert np.all(paths.active >= 0.0)
    assert isinstance(paths.psd_fallback, bool)

    again = daily_model.simulate(14, n_paths=200, rng=np.random.default_rng(1))
    assert np.array_equal(paths.new_cases, again.new_cases)
    other = daily_model.simulate(14, n_paths=200, seed=2)
    assert not np.array_equal(paths.new_cases, other.new_cases)

    q = paths.quantiles("new_cases", levels=(0.025, 0.5, 0.975))
    assert list(q.columns) == [0.025, 0.5, 0.975]
    assert (q[0.025] <= q[0.5]).all() and (q[0.5] <= q[0.975]).all()
    with pytest.raises(ValueError, match="Unknown outcome"):
        paths.quantiles("cases")


def test_monte_carlo_spread_grows_with_the_horizon(daily_model):
    q = daily_model.simulate(14, n_paths=500, seed=4).quantiles(
        "new_cases", levels=(0.025, 0.975)
    )
    width = q[0.975] - q[0.025]
    assert width.iloc[-1] > width.iloc[0] > 0.0


def test_zero_noise_parity_check_guards_the_monte_carlo_sample(
    daily_model, monkeypatch
):
    import dynasir.models.constrained.model as model_module

    def shifted(proc, steps):
        return forecast_latent_point(proc, steps) + 0.1

    monkeypatch.setattr(model_module, "forecast_latent_point", shifted)
    with pytest.raises(RuntimeError, match="Zero-noise"):
        daily_model.simulate(5, n_paths=10, seed=0)
    assert MC_PARITY_REL_TOL == 1e-8


def test_forecast_ignores_data_after_the_origin(daily_raw):
    stop = daily_raw.index[200]
    perturbed = daily_raw.copy()
    perturbed.loc[perturbed.index > stop, ["C", "D"]] *= 3.0
    kwargs = dict(window=7, frequency="D", recovery_lag=14, max_lag=3, stop=stop)
    a = ConstrainedSIRDModel(daily_raw, **kwargs).fit()
    b = ConstrainedSIRDModel(perturbed, **kwargs).fit()
    assert a.origin == stop
    pd.testing.assert_frame_equal(a.forecast(10), b.forecast(10))
    assert np.array_equal(
        a.simulate(10, n_paths=50, seed=3).new_deaths,
        b.simulate(10, n_paths=50, seed=3).new_deaths,
    )


def test_weekly_data_keep_their_native_frequency():
    model = ConstrainedSIRDModel(
        synthetic_weekly(), window=1, frequency="W-SUN", recovery_lag=2, max_lag=2
    ).fit()
    fc = model.forecast(4)
    assert (fc.index.dayofweek == 6).all()
    assert (fc.index[1:] - fc.index[:-1] == pd.Timedelta(days=7)).all()
    assert (fc["new_cases"] > 0).all() and (fc["new_deaths"] > 0).all()
    paths = model.simulate(4, n_paths=100, seed=2)
    assert paths.index.equals(fc.index)


def test_degenerate_origin_is_rejected():
    with pytest.raises(ValueError, match="Degenerate forecast origin"):
        ConstrainedSIRDModel(
            freeze_series(), window=1, frequency="D", recovery_lag=14
        ).fit()


def test_methods_require_a_fit_and_valid_arguments(daily_raw, daily_model):
    model = ConstrainedSIRDModel(daily_raw)
    assert "not fitted" in repr(model)
    with pytest.raises(RuntimeError, match="fit"):
        model.forecast(3)
    with pytest.raises(ValueError, match="n_paths"):
        daily_model.simulate(3, n_paths=0)
    with pytest.raises(TypeError):
        ConstrainedSIRDModel(daily_raw.to_numpy())
    assert "var_path=full_var" in repr(daily_model)


def test_stock_model_is_unchanged_by_the_new_module(daily_raw):
    """``Model`` keeps its 1.0.0 interface; the backport is additive."""
    from dynasir import DataContainer

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        container = DataContainer(daily_raw, window=7)
        model = Model(container, stop=str(daily_raw.index[200].date()))
        model.create_model()
        model.fit_model(max_lag=3)
        model.forecast(steps=7)
        model.run_simulations(n_jobs=1)
        model.generate_result()
    assert "C" in model.results


# ---------------------------------------------------------------------------
# Review fixes (agy review of pull request #193)
# ---------------------------------------------------------------------------


def _var2_frame(n=300, seed=3):
    """A stable VAR(2) with non-symmetric cross-lag coupling."""
    rng = np.random.default_rng(seed)
    a1 = np.array([[0.5, 0.2, 0.0], [-0.1, 0.4, 0.15], [0.05, 0.0, 0.3]])
    a2 = np.array([[-0.3, 0.0, 0.1], [0.2, -0.25, 0.0], [0.0, 0.1, -0.2]])
    c = np.array([-1.0, -1.0, -2.0])
    y = np.zeros((n + 50, 3))
    for t in range(2, n + 50):
        y[t] = c + a1 @ y[t - 1] + a2 @ y[t - 2] + rng.normal(0.0, 0.05, 3)
    idx = pd.date_range(end="2022-05-22", periods=n, freq="W-SUN")
    return pd.DataFrame(y[50:], index=idx, columns=["log_alpha", "rho", "omega"])


@pytest.mark.parametrize("overrides", [{}, {"omega": -4.0}])
def test_zero_noise_paths_follow_the_lagged_recursion(overrides):
    frame = _var2_frame()
    for col, val in overrides.items():
        frame[col] = val
    proc = fit_latent_process(frame, 3)
    assert proc.var_path == ("full_var" if not overrides else "partial_var")
    assert proc.k_ar >= 2
    point = forecast_latent_point(proc, 6)
    zero = simulate_latent_paths(proc, 6, 1, rng=None)[0]
    np.testing.assert_allclose(zero, point, rtol=1e-12, atol=1e-12)
    # Hand-written recursion y(t) = c + sum_l A_l y(t - l) on the varying columns.
    var_idx = [proc.cols.index(c) for c in proc.varying_cols]
    hist = [row for row in proc.history]
    for h in range(6):
        y_next = proc.intercept + sum(
            proc.coefs[lag] @ hist[-1 - lag] for lag in range(proc.k_ar)
        )
        np.testing.assert_allclose(point[h, var_idx], y_next, rtol=1e-10)
        hist.append(y_next)


def test_lag_bound_keeps_residual_degrees_of_freedom():
    rng = np.random.default_rng(1)
    frame = pd.DataFrame(
        rng.normal(size=(12, 3)),
        columns=["log_alpha", "rho", "omega"],
        index=pd.date_range("2020-01-05", periods=12, freq="W-SUN"),
    )
    proc = fit_latent_process(frame, 3)
    assert proc.lag_bound == (12 - 3 - 1) // 4 == 2
    one = frame.assign(rho=-2.0, omega=-3.0).iloc[:6]
    assert fit_latent_process(one, 3).lag_bound == 2
    with pytest.raises(ValueError, match="at least 8"):
        fit_latent_process(frame.iloc[:7], 3)
    with_nan = frame.copy()
    with_nan.iloc[3, 0] = np.nan
    with pytest.raises(ValueError, match="finite"):
        fit_latent_process(with_nan, 2)


def test_model_rejects_settings_that_are_not_whole_numbers(daily_raw):
    with pytest.raises(ValueError, match="recovery_lag"):
        ConstrainedSIRDModel(daily_raw, recovery_lag=1.5)
    with pytest.raises(ValueError, match="window"):
        ConstrainedSIRDModel(daily_raw, window=0)
    with pytest.raises(TypeError, match="max_lag"):
        ConstrainedSIRDModel(daily_raw, max_lag=True)
    model = ConstrainedSIRDModel(daily_raw, window=7, frequency="D").fit()
    for steps in (0, -1, 2.5):
        with pytest.raises((ValueError, TypeError)):
            model.forecast(steps)
    paths = model.simulate(5, n_paths=20, seed=1)
    levels = (q for q in (0.1, 0.5, 0.9))
    assert list(paths.quantiles("new_cases", levels=levels).columns) == [0.1, 0.5, 0.9]


def test_model_rejects_dates_off_the_frequency_anchor():
    raw = synthetic_weekly()
    raw.index = pd.date_range("2021-01-04", periods=len(raw), freq="W-MON")
    with pytest.raises(ValueError, match="W-MON"):
        ConstrainedSIRDModel(raw, window=1, frequency="W", recovery_lag=2).fit()
    model = ConstrainedSIRDModel(raw, window=1, frequency="W-MON", recovery_lag=2).fit()
    dates = model.forecast(3).index
    assert dates[0] == model.origin + pd.Timedelta(days=7)
    assert (dates.dayofweek == 0).all()


def test_weekly_window_above_three_warns_for_anchored_codes():
    raw = synthetic_weekly()
    with pytest.warns(UserWarning, match="caps the window at 3"):
        ConstrainedSIRDModel(raw, window=7, frequency="W-SUN", recovery_lag=2).fit()


def test_stage1_rejects_unsorted_dates_and_ignores_extra_columns(daily_raw):
    with pytest.raises(ValueError, match="increasing"):
        reconstruct_latent_rates(daily_raw.iloc[::-1], 7, "D", 14)
    with pytest.raises(ValueError, match="increasing"):
        reconstruct_latent_rates(
            pd.concat([daily_raw.iloc[:50], daily_raw.iloc[49:]]), 7, "D", 14
        )
    _, plain = reconstruct_latent_rates(daily_raw, 7, "D", 14)
    _, extra = reconstruct_latent_rates(daily_raw.assign(country="World"), 7, "D", 14)
    pd.testing.assert_frame_equal(plain, extra)


def test_guards_change_an_inadmissible_step():
    args = (900.0, 100.0, 50.0, 0.0, 1050.0, [0.2], [0.8], [0.5])
    _, i_raw, _, _ = simulate_sird_guarded(*args, guard_nonneg=False)
    _, i_grd, r_grd, d_grd = simulate_sird_guarded(*args, guard_nonneg=True)
    assert i_raw[0] < 0.0
    assert i_grd[0] >= 0.0 and r_grd[0] >= 50.0 and d_grd[0] >= 0.0


def test_transforms_and_recursion_reject_invalid_rates():
    assert all(math.isnan(v) for v in stick_breaking_forward(-0.1, 0.5))
    with pytest.raises(ValueError, match="finite"):
        simulate_sird_guarded(900, 100, 0, 0, 1000, [np.nan], [0.1], [0.05])
    with pytest.raises(ValueError, match="equal lengths"):
        simulate_sird_guarded(900, 100, 0, 0, 1000, [0.1, 0.1], [0.1], [0.05])
    with pytest.raises(ValueError, match="finite"):
        covariance_factor(np.array([[1.0, np.nan], [np.nan, 1.0]]))
