"""Unit and integration tests for outbreak detection and Model.monitor_outbreaks."""

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import pytest

from dynasir import ALERT_COLUMNS, DataContainer, Model, detect_outbreaks

plt.switch_backend("Agg")


def test_detect_outbreaks_static_threshold_and_severity():
    """Verify static threshold episodes, peak tracking, and severity tiers."""
    dates = pd.date_range("2022-01-01", periods=10, freq="D")
    cases = pd.Series([10, 20, 120, 250, 320, 40, 15, 550, 600, 10], index=dates)
    alerts = detect_outbreaks(cases, threshold=100.0)

    assert list(alerts.columns) == ALERT_COLUMNS
    assert len(alerts) == 2

    ep1 = alerts.iloc[0]
    assert ep1["start_date"] == dates[2]
    assert ep1["end_date"] == dates[4]
    assert ep1["duration"] == 3
    assert ep1["peak_date"] == dates[4]
    assert ep1["peak_value"] == pytest.approx(320.0)
    assert ep1["trigger"] == "threshold"
    assert ep1["severity"] == "high"  # 320 / 100 = 3.2 in [3.0, 5.0)

    ep2 = alerts.iloc[1]
    assert ep2["severity"] == "critical"  # 600 / 100 = 6.0 >= 5.0


def test_detect_outbreaks_sustained_r0():
    """Verify R0 detector requires at least r0_consecutive_periods consecutive periods."""
    dates = pd.date_range("2022-01-01", periods=10, freq="D")
    df = pd.DataFrame(
        {
            "I": [10, 15, 18, 12, 20, 35, 60, 95, 110, 50],
            "R0": [0.8, 1.3, 1.4, 0.9, 1.2, 1.6, 2.1, 2.6, 0.9, 0.7],
        },
        index=dates,
    )
    alerts = detect_outbreaks(df, r0_threshold=1.0, r0_consecutive_periods=3)
    # Indices 1-2 have length 2 (<3), so only indices 4-7 (length 4) should trigger
    assert len(alerts) == 1
    assert alerts.iloc[0]["start_date"] == dates[4]
    assert alerts.iloc[0]["end_date"] == dates[7]
    assert alerts.iloc[0]["trigger"] == "r0"
    assert alerts.iloc[0]["severity"] == "high"  # peak R0 2.6 in [2.5, 4.0)


def test_detect_outbreaks_acceleration_ignores_deceleration():
    """Verify acceleration detector triggers on upward acceleration, not deceleration."""
    dates = pd.date_range("2022-01-01", periods=8, freq="D")
    # d1 = [nan, 1, 2, 10, 20, -15, -10, -2]
    # d2 = [nan, nan, 1, 8, 10, -35, 5, 8] -> index 6,7 have d2>0 but d1<0!
    cases = pd.Series([10, 11, 13, 23, 43, 28, 18, 16], index=dates)
    alerts = detect_outbreaks(cases, acceleration_threshold=5.0)
    assert len(alerts) == 1
    assert alerts.iloc[0]["start_date"] == dates[3]
    assert alerts.iloc[0]["end_date"] == dates[4]
    assert alerts.iloc[0]["trigger"] == "acceleration"


def test_detect_outbreaks_merges_overlapping_triggers_and_empty():
    """Verify multi-trigger merging and empty result handling."""
    dates = pd.date_range("2022-01-01", periods=6, freq="D")
    df = pd.DataFrame(
        {
            "I": [10, 20, 40, 120, 250, 30],
            "R0": [0.9, 1.2, 1.5, 1.8, 1.9, 0.8],
        },
        index=dates,
    )
    alerts = detect_outbreaks(
        df,
        threshold=100.0,
        r0_threshold=1.0,
        r0_consecutive_periods=3,
        acceleration_threshold=10.0,
    )
    assert len(alerts) == 1
    assert alerts.iloc[0]["trigger"] == "acceleration,r0,threshold"

    no_alerts = detect_outbreaks(df["I"], threshold=1000.0)
    assert no_alerts.empty
    assert list(no_alerts.columns) == ALERT_COLUMNS


def test_detect_outbreaks_validation_errors():
    """Verify input validation errors."""
    s = pd.Series([1, 2, 3])
    with pytest.raises(ValueError, match="r0_consecutive_periods"):
        detect_outbreaks(s, r0_consecutive_periods=0)
    with pytest.raises(ValueError, match="threshold"):
        detect_outbreaks(s, threshold=-5.0)
    with pytest.raises(KeyError, match="missing_col"):
        detect_outbreaks(pd.DataFrame({"I": [1, 2]}), column="missing_col")


def test_model_monitor_outbreaks_and_visualize():
    """End-to-end Model.monitor_outbreaks and Model.visualize_outbreaks."""
    dates = pd.date_range("2020-01-01", periods=40, freq="D")
    inc = np.concatenate([np.full(25, 20.0), np.linspace(30.0, 250.0, 15)])
    cum_d = np.cumsum(np.full(40, 1.0))
    raw = pd.DataFrame({"I": inc, "D": cum_d, "N": 1_000_000}, index=dates)

    container = DataContainer(raw, mode="incidence", window=3)
    model = Model(container, stop=str(dates[34].date()))
    model.create_model()
    model.fit_model(max_lag=2)
    model.forecast(steps=5)
    model.run_simulations(n_jobs=1)
    model.generate_result()

    fc_alerts = model.monitor_outbreaks(threshold=100.0)
    assert model.outbreak_alerts is fc_alerts
    assert list(fc_alerts.columns) == ALERT_COLUMNS

    hist_alerts = model.monitor_outbreaks(threshold=100.0, include_historical=True)
    assert "source" in hist_alerts.columns
    assert not hist_alerts.empty

    fig, ax = plt.subplots()
    returned_ax = model.visualize_outbreaks(compartment_code="I", ax=ax)
    assert returned_ax is ax
    plt.close(fig)
