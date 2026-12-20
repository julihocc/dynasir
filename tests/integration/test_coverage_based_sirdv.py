"""Integration tests for coverage-based SIRDV with waning immunity (#112)."""

import numpy as np
import pandas as pd
import pytest

from dynasir import DataContainer, Model
from dynasir.core.exceptions import DataValidationError


def _annual_measles_coverage_df(percentage: bool = False) -> pd.DataFrame:
    dates = pd.date_range("2000-12-31", periods=20, freq="YE")
    inc = np.array(
        [
            120,
            95,
            80,
            150,
            60,
            45,
            70,
            55,
            40,
            85,
            110,
            65,
            50,
            40,
            90,
            130,
            75,
            60,
            55,
            70,
        ],
        dtype=float,
    )
    deaths = np.cumsum((inc * 0.002).round())
    cov = np.linspace(0.84, 0.94, 20)
    if percentage:
        cov = cov * 100.0
    return pd.DataFrame(
        {"I": inc, "D": deaths, "N": 100_000_000.0, "V": cov},
        index=dates,
    )


def test_coverage_based_proportion_and_percentage_equivalence():
    """Verify [0, 1] and [0, 100] coverage inputs produce identical compartments."""
    df_prop = _annual_measles_coverage_df(percentage=False)
    df_pct = _annual_measles_coverage_df(percentage=True)

    c_prop = DataContainer(
        df_prop, mode="incidence", frequency="YE", window=1, coverage_based=True
    )
    c_pct = DataContainer(
        df_pct, mode="incidence", frequency="YE", window=1, coverage_based=True
    )

    pd.testing.assert_series_equal(c_prop.data["V"], c_pct.data["V"])
    pd.testing.assert_series_equal(
        c_prop.data["coverage_actual"], c_pct.data["coverage_actual"]
    )
    pd.testing.assert_series_equal(c_prop.data["delta"], c_pct.data["delta"])

    # Conservation N = S + I_active + R + D + V
    total = (
        c_prop.data["S"]
        + c_prop.data["I_active"]
        + c_prop.data["R"]
        + c_prop.data["D"]
        + c_prop.data["V"]
    )
    np.testing.assert_allclose(total.values, c_prop.data["N"].values, rtol=1e-9)


def test_coverage_target_and_waning_immunity():
    """Verify coverage_target delta formula and V -> S waning immunity dynamics."""
    dates = pd.date_range("2005-12-31", periods=15, freq="YE")
    df = pd.DataFrame(
        {
            "I": np.full(15, 100.0),
            "D": np.cumsum(np.full(15, 1.0)),
            "N": 1_000_000.0,
            "coverage_actual": np.full(15, 0.90),
            "coverage_target": np.full(15, 0.95),
        },
        index=dates,
    )
    container = DataContainer(
        df,
        mode="incidence",
        frequency="YE",
        window=1,
        coverage_based=True,
        waning_rate=0.02,
    )
    # delta > 0 because target (0.95) > actual (0.90) + waning (0.02 * 0.90)
    assert (container.data["delta"].iloc[:-1] > 0.0).all()

    model = Model(
        container,
        stop=str(dates[11].date()),
        waning_rate=0.02,
        herd_threshold=0.95,
    )
    model.create_model()
    model.fit_model(max_lag=1)
    model.forecast(steps=3)
    model.run_simulations(n_jobs=1)
    model.generate_result()

    gap = model.calculate_herd_immunity_gap()
    assert np.allclose(gap.values, 0.05, atol=1e-9)

    # Population conservation in forecast scenarios
    res = model.results
    for h in range(len(model.forecasting_interval)):
        tot = (
            res["S"]["mean"].iloc[h]
            + res["I_active"]["mean"].iloc[h]
            + res["R"]["mean"].iloc[h]
            + res["D"]["mean"].iloc[h]
            + res["V"]["mean"].iloc[h]
        )
        assert tot == pytest.approx(1_000_000.0, rel=1e-4)

    # Scenario override of waning_rate
    high_waning = model.create_scenario("High Waning", {"waning_rate": 0.15})
    assert high_waning["V"]["mean"].iloc[-1] < model.results["V"]["mean"].iloc[-1]


def test_model_overrides_container_waning_rate():
    """Verify Model(..., waning_rate=0.01) rebuilds rates consistently."""
    df = _annual_measles_coverage_df(percentage=True)
    container = DataContainer(
        df, mode="incidence", frequency="YE", window=1, coverage_based=True
    )
    model = Model(container, waning_rate=0.01, herd_threshold=0.95)
    assert model.waning_rate == pytest.approx(0.01)
    assert model.training_container.waning_rate == pytest.approx(0.01)
    gap = model.calculate_herd_immunity_gap()
    # Coverage grows from 0.84 to 0.94 -> gap shrinks from 0.11 to 0.01
    assert gap.iloc[0] == pytest.approx(0.11)
    assert gap.iloc[-1] == pytest.approx(0.01)


def test_coverage_validation_and_cumulative_backward_compat():
    """Verify coverage validation errors and cumulative SIRDV backward compatibility."""
    dates = pd.date_range("2020-01-01", periods=10, freq="D")
    bad_df = pd.DataFrame(
        {"C": np.arange(10, 20), "D": np.arange(10), "N": 1000, "V": 150.0},
        index=dates,
    )
    with pytest.raises(DataValidationError):
        DataContainer(bad_df, coverage_based=True)

    # Cumulative SIRDV (coverage_based=False) must still treat V as counts
    cum_df = pd.DataFrame(
        {
            "C": np.cumsum(np.full(25, 50.0)),
            "D": np.cumsum(np.full(25, 1.0)),
            "N": 1_000_000.0,
            "V": np.cumsum(np.full(25, 500.0)),
        },
        index=pd.date_range("2020-01-01", periods=25, freq="D"),
    )
    cum_c = DataContainer(cum_df, window=3)
    assert "coverage_actual" not in cum_c.data.columns
    assert cum_c.data["V"].iloc[-1] > 1000.0
