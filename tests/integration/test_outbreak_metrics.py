"""Integration tests for outbreak-specific evaluation metrics (#109)."""

import json
import tempfile

import numpy as np
import pandas as pd
import pytest

from dynasir import (
    OUTBREAK_METRICS,
    DataContainer,
    Model,
    calculate_outbreak_metrics,
    evaluate_forecast,
)


def test_outbreak_metrics_detection_and_false_alarm():
    """Test sensitivity, false alarm rate, timing error, and size error."""
    dates = pd.date_range("2021-01-01", periods=10, freq="D")
    actual = pd.Series([10, 20, 30, 250, 300, 280, 40, 20, 15, 10], index=dates)
    # Forecast predicts outbreak 1 day late (starts index 4 instead of 3) + 1 FP at index 8
    forecast = pd.DataFrame(
        {
            "mean": [10, 15, 25, 180, 260, 290, 50, 25, 210, 12],
            "median": [10, 15, 25, 180, 260, 290, 50, 25, 210, 12],
            "gmean": [10, 15, 25, 180, 260, 290, 50, 25, 210, 12],
            "hmean": [10, 15, 25, 180, 260, 290, 50, 25, 210, 12],
        },
        index=dates,
    )
    testing_data = pd.DataFrame({"I": actual}, index=dates)
    ev = evaluate_forecast(
        {"I": forecast},
        testing_data,
        compartment_codes=("I",),
        outbreak_threshold=200.0,
    )
    assert "outbreak" in ev["I"]
    outbreak = ev["I"]["outbreak"]
    assert set(outbreak.keys()) == set(OUTBREAK_METRICS)
    # TP=2 (indices 4,5), FN=1 (index 3) -> sensitivity = 2/3
    assert outbreak["outbreak_detection_rate"] == pytest.approx(2.0 / 3.0)
    # FP=1 (index 8), TN=6 -> FAR = 1/7
    assert outbreak["false_alarm_rate"] == pytest.approx(1.0 / 7.0)
    # Nearest forecast onset (index 4) - actual onset (index 3) = +1.0 day
    assert outbreak["outbreak_timing_error"] == pytest.approx(1.0)
    # MAE during actual outbreak (indices 3, 4, 5): |250-180|, |300-260|, |280-290| -> 120/3 = 40
    assert outbreak["outbreak_size_error"] == pytest.approx(40.0)


def test_outbreak_metrics_backward_compatibility_and_json_roundtrip():
    """Verify outbreak_threshold=None preserves exact legacy output and JSON saves."""
    dates = pd.date_range("2021-01-01", periods=5, freq="D")
    df = pd.DataFrame(
        {
            "mean": [100, 250, 300, 80, 60],
            "median": [100, 240, 290, 80, 60],
            "gmean": [100, 245, 295, 80, 60],
            "hmean": [100, 235, 285, 80, 60],
        },
        index=dates,
    )
    testing_data = pd.DataFrame({"C": [110, 260, 280, 90, 50]}, index=dates)

    legacy = evaluate_forecast({"C": df}, testing_data, compartment_codes=("C",))
    assert "outbreak" not in legacy["C"]

    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tmp:
        stem = tmp.name[:-5]

    try:
        with_outbreak = evaluate_forecast(
            {"C": df},
            testing_data,
            compartment_codes=("C",),
            outbreak_threshold=200.0,
            save_evaluation=True,
            filename=stem,
        )
        with open(f"{stem}.json", "r", encoding="utf-8") as fh:
            loaded = json.load(fh)
        assert loaded == with_outbreak
    finally:
        import os

        if os.path.exists(f"{stem}.json"):
            os.unlink(f"{stem}.json")


def test_outbreak_metrics_early_timing_and_integer_index():
    """Verify negative timing error for early alerts and integer index handling."""
    forecast = pd.Series([10, 220, 240, 30, 10])
    actual = pd.Series([10, 20, 250, 260, 10])
    metrics = calculate_outbreak_metrics(forecast, actual, threshold=200.0)
    assert metrics["outbreak_timing_error"] == pytest.approx(-1.0)


def test_model_evaluate_forecast_with_outbreak_threshold():
    """End-to-end Model.evaluate_forecast integration with outbreak_threshold."""
    dates = pd.date_range("2020-01-01", periods=45, freq="D")
    rng = np.random.default_rng(7)
    inc = np.concatenate([rng.poisson(20, 30), rng.poisson(120, 15)])
    cum_d = np.cumsum(rng.poisson(1, 45))
    raw = pd.DataFrame({"I": inc, "D": cum_d, "N": 1_000_000}, index=dates)

    container = DataContainer(raw, mode="incidence", window=3)
    model = Model(container, stop=str(dates[34].date()))
    model.create_model()
    model.fit_model(max_lag=2)
    model.forecast(steps=5)
    model.run_simulations(n_jobs=1)
    model.generate_result()

    testing = container.data.loc[model.forecasting_interval]
    ev = model.evaluate_forecast(
        testing, compartment_codes=("I",), outbreak_threshold=80.0
    )
    assert "outbreak" in ev["I"]
    assert 0.0 <= ev["I"]["outbreak"]["outbreak_detection_rate"] <= 1.0
    assert 0.0 <= ev["I"]["outbreak"]["false_alarm_rate"] <= 1.0
