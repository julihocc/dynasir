"""Integration tests for Monte Carlo probabilistic forecasting (#110)."""

import time

import numpy as np
import pandas as pd
import pytest

from dynasir import (
    ConstrainedSIRDModel,
    DataContainer,
    Model,
    compute_outbreak_probability,
    compute_outbreak_size_quantiles,
    compute_time_to_elimination,
)


def _build_sird_model(seed: int = 123) -> Model:
    dates = pd.date_range("2020-01-01", periods=45, freq="D")
    rng = np.random.default_rng(seed)
    inc = np.concatenate([rng.poisson(25, 25), rng.poisson(120, 20)])
    cum_d = np.cumsum(rng.poisson(1, 45))
    raw = pd.DataFrame({"I": inc, "D": cum_d, "N": 1_000_000}, index=dates)
    container = DataContainer(raw, mode="incidence", window=3)
    model = Model(container, stop=str(dates[39].date()))
    model.create_model()
    model.fit_model(max_lag=2)
    return model


def test_probabilistic_helpers_exact():
    """Verify outbreak probability, size quantiles, and time to elimination."""
    idx = pd.date_range("2021-01-01", periods=4, freq="D")
    paths = np.array(
        [
            [10.0, 50.0, 250.0, 300.0],
            [20.0, 210.0, 220.0, 100.0],
            [5.0, 10.0, 15.0, 20.0],
            [30.0, 40.0, 60.0, 205.0],
        ]
    )
    per_step, any_prob = compute_outbreak_probability(paths, idx, threshold=200.0)
    assert list(per_step.values) == pytest.approx([0.0, 0.25, 0.5, 0.5])
    assert any_prob == pytest.approx(0.75)

    q = compute_outbreak_size_quantiles(paths, statistic="peak")
    assert q["q05"] <= q["q25"] <= q["q50"] <= q["q75"] <= q["q95"]

    r0_paths = np.array(
        [
            [1.4, 1.1, 0.9, 0.8],  # eliminates at step 3 (sustained=2)
            [
                1.2,
                0.9,
                1.1,
                0.7,
            ],  # single dip at step 2 does not qualify for sustained=2
            [1.5, 1.4, 1.3, 1.2],  # never eliminates
            [0.8, 0.7, 0.6, 0.5],  # eliminates at step 1
        ]
    )
    elim = compute_time_to_elimination(r0_paths, r0_threshold=1.0, sustained_periods=2)
    assert elim["elimination_probability"] == pytest.approx(0.5)
    assert elim["median_steps"] == pytest.approx(2.0)
    assert elim["mean_steps"] == pytest.approx(2.0)


def test_model_forecast_probabilistic_reproducible_and_monotone():
    """Verify deterministic seeding, threshold monotonicity, and quantile order."""
    model = _build_sird_model()
    res1 = model.forecast_probabilistic(
        periods=5,
        n_simulations=500,
        outbreak_threshold=100.0,
        seed=42,
        return_paths=True,
    )
    res2 = model.forecast_probabilistic(
        periods=5,
        n_simulations=500,
        outbreak_threshold=100.0,
        seed=42,
        return_paths=True,
    )
    pd.testing.assert_series_equal(
        res1["outbreak_probability"], res2["outbreak_probability"]
    )
    assert res1["any_outbreak_probability"] == pytest.approx(
        res2["any_outbreak_probability"]
    )
    assert res1["paths"]["I"].shape == (500, 5)
    assert (res1["outbreak_probability"] >= 0.0).all()
    assert (res1["outbreak_probability"] <= 1.0).all()

    q = res1["outbreak_size_quantiles"]
    assert q["q05"] <= q["q25"] <= q["q50"] <= q["q75"] <= q["q95"]

    res_high_th = model.forecast_probabilistic(
        periods=5, n_simulations=500, outbreak_threshold=10000.0, seed=42
    )
    assert (
        res_high_th["outbreak_probability"] <= res1["outbreak_probability"] + 1e-12
    ).all()


def test_model_forecast_probabilistic_10k_and_parallel():
    """Verify 10,000 Monte Carlo runs complete fast and parallel matches sequential."""
    model = _build_sird_model()
    t0 = time.perf_counter()
    res_10k = model.forecast_probabilistic(
        periods=5, n_simulations=10000, outbreak_threshold=100.0, seed=99
    )
    elapsed = time.perf_counter() - t0
    assert elapsed < 5.0
    assert len(res_10k["compartment_quantiles"]) == 5

    res_seq = model.forecast_probabilistic(
        periods=5, n_simulations=200, outbreak_threshold=100.0, seed=7, n_jobs=1
    )
    res_par = model.forecast_probabilistic(
        periods=5, n_simulations=200, outbreak_threshold=100.0, seed=7, n_jobs=2
    )
    pd.testing.assert_series_equal(
        res_seq["outbreak_probability"], res_par["outbreak_probability"]
    )
    assert res_seq["outbreak_size_quantiles"] == pytest.approx(
        res_par["outbreak_size_quantiles"]
    )


def test_model_forecast_probabilistic_sirdv_and_constrained_summary():
    """Verify SIRDV probabilistic forecasting and ConstrainedSIRDModel.outbreak_summary."""
    dates = pd.date_range("2020-01-01", periods=50, freq="D")
    rng = np.random.default_rng(11)
    c_vals = np.cumsum(rng.poisson(120, 50) + 20)
    d_vals = np.cumsum(rng.poisson(2, 50))
    v_vals = np.cumsum(rng.poisson(500, 50))
    raw_sirdv = pd.DataFrame(
        {"C": c_vals, "D": d_vals, "V": v_vals, "N": 1_000_000}, index=dates
    )
    container = DataContainer(raw_sirdv, window=3)
    model = Model(container, stop=str(dates[44].date()))
    model.create_model()
    model.fit_model(max_lag=2)
    sirdv_prob = model.forecast_probabilistic(
        periods=5, n_simulations=200, outbreak_threshold=5000.0, seed=5
    )
    assert "outbreak_probability" in sirdv_prob
    assert "time_to_elimination" in sirdv_prob

    raw_sird = raw_sirdv[["C", "D", "N"]]
    c_model = ConstrainedSIRDModel(raw_sird, window=3, frequency="D", recovery_lag=14)
    c_model.fit()
    paths = c_model.simulate(steps=5, n_paths=200, seed=5)
    summary = paths.outbreak_summary(threshold=100.0)
    assert "outbreak_probability" in summary
    assert "outbreak_size_quantiles" in summary
    assert "time_to_elimination" in summary
