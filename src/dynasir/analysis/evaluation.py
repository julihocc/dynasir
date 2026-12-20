"""
Evaluation metrics for epidemiological models and forecasts.

This module provides functions to evaluate the performance of epidemiological
models against test data using various statistical metrics.
"""

from __future__ import annotations

import json
import math
import warnings
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np
import pandas as pd
from sklearn.metrics import mean_absolute_error, mean_squared_error

from ..core.constants import CENTRAL_TENDENCY_METHODS


def _mape(actual: np.ndarray, forecast: np.ndarray) -> float:
    """Mean absolute percentage error over the non-zero actual values.

    Percentage errors are undefined where the actual value is zero, which is
    common in incidence data for eliminated diseases. Those points are skipped
    with a warning; if every actual value is zero the result is NaN.
    """
    nonzero = actual != 0
    n_zero = int((~nonzero).sum())
    if n_zero:
        warnings.warn(
            f"MAPE skips {n_zero} of {actual.size} point(s) where the actual value "
            "is zero (percentage errors are undefined there).",
            UserWarning,
            stacklevel=3,
        )
    if not nonzero.any():
        return float("nan")
    return float(
        np.mean(np.abs((actual[nonzero] - forecast[nonzero]) / actual[nonzero])) * 100
    )


def _smape(actual: np.ndarray, forecast: np.ndarray) -> float:
    """Symmetric MAPE, 200 * mean(|a - f| / (|a| + |f|)), on a 0-200 scale.

    Points where both values are zero count as zero error.
    """
    denominator = np.abs(actual) + np.abs(forecast)
    terms = np.zeros_like(denominator, dtype=float)
    defined = denominator != 0
    terms[defined] = np.abs(actual[defined] - forecast[defined]) / denominator[defined]
    return float(np.mean(terms) * 200)


def _contiguous_onset_indices(mask: np.ndarray) -> List[int]:
    """Return 0-based start positions of maximal contiguous True runs."""
    onsets: List[int] = []
    in_run = False
    for idx, flag in enumerate(mask):
        if flag and not in_run:
            onsets.append(idx)
            in_run = True
        elif not flag:
            in_run = False
    return onsets


def calculate_outbreak_metrics(
    forecast: Union[pd.DataFrame, pd.Series, np.ndarray],
    actual: Union[pd.Series, np.ndarray],
    threshold: float,
    method: str = "mean",
) -> Dict[str, Optional[float]]:
    """Calculate outbreak-specific forecast evaluation metrics.

    Args:
        forecast: Forecast DataFrame (with central-tendency columns such as
            ``"mean"`` or ``"median"``) or 1D Series/array.
        actual: Observed Series or array aligned with ``forecast``.
        threshold: Non-negative finite threshold defining an outbreak
            (``value > threshold``).
        method: Column name to extract when ``forecast`` is a DataFrame.

    Returns:
        Dictionary with ``outbreak_detection_rate``, ``false_alarm_rate``,
        ``outbreak_timing_error`` (mean signed onset difference in days for a
        DatetimeIndex or integer steps otherwise; ``None`` when either actual
        or forecast has no outbreak), and ``outbreak_size_error`` (mean
        absolute error during actual outbreak periods; ``None`` when no actual
        outbreak occurs).
    """
    if isinstance(threshold, bool) or not isinstance(
        threshold, (int, float, np.number)
    ):
        raise ValueError(f"threshold must be a finite number, got {threshold!r}")
    threshold_val = float(threshold)
    if not math.isfinite(threshold_val) or threshold_val < 0.0:
        raise ValueError(
            f"threshold must be finite and non-negative, got {threshold_val!r}"
        )

    if isinstance(forecast, pd.DataFrame):
        if method not in forecast.columns:
            raise KeyError(
                f"Forecast DataFrame does not contain method column {method!r}"
            )
        fc_series = forecast[method]
    elif isinstance(forecast, pd.Series):
        fc_series = forecast
    else:
        fc_series = pd.Series(np.asarray(forecast, dtype=float))

    if isinstance(actual, pd.Series):
        act_series = actual
    else:
        act_series = pd.Series(
            np.asarray(actual, dtype=float),
            index=(
                fc_series.index[: len(actual)]
                if len(fc_series) >= len(actual)
                else None
            ),
        )

    fc_vals = np.array(fc_series.to_numpy(dtype=float), copy=True)
    act_vals = np.array(act_series.to_numpy(dtype=float), copy=True)
    if fc_vals.size > 0:
        fc_vals[~np.isfinite(fc_vals)] = 0.0
    if act_vals.size > 0:
        act_vals[~np.isfinite(act_vals)] = 0.0

    if len(fc_vals) != len(act_vals):
        raise ValueError(
            f"forecast length ({len(fc_vals)}) does not match actual length ({len(act_vals)})"
        )

    if len(act_vals) == 0:
        return {
            "outbreak_detection_rate": 0.0,
            "false_alarm_rate": 0.0,
            "outbreak_timing_error": None,
            "outbreak_size_error": None,
        }

    actual_outbreak = act_vals > threshold_val
    forecast_outbreak = fc_vals > threshold_val

    tp = int(np.sum(actual_outbreak & forecast_outbreak))
    fp = int(np.sum((~actual_outbreak) & forecast_outbreak))
    tn = int(np.sum((~actual_outbreak) & (~forecast_outbreak)))
    fn = int(np.sum(actual_outbreak & (~forecast_outbreak)))

    detection_rate = float(tp / (tp + fn)) if (tp + fn) > 0 else 0.0
    false_alarm_rate = float(fp / (fp + tn)) if (fp + tn) > 0 else 0.0

    actual_onsets = _contiguous_onset_indices(actual_outbreak)
    forecast_onsets = _contiguous_onset_indices(forecast_outbreak)
    if not actual_onsets or not forecast_onsets:
        timing_error: Optional[float] = None
    else:
        index = act_series.index
        is_dt = isinstance(index, pd.DatetimeIndex)
        signed_errors: List[float] = []
        for act_pos in actual_onsets:
            if is_dt:
                act_t = index[act_pos]
                diffs = [
                    (index[fc_pos] - act_t).total_seconds() / 86400.0
                    for fc_pos in forecast_onsets
                ]
                nearest = min(diffs, key=abs)
                signed_errors.append(float(nearest))
            else:
                diffs = [float(fc_pos - act_pos) for fc_pos in forecast_onsets]
                nearest = min(diffs, key=abs)
                signed_errors.append(float(nearest))
        timing_error = float(np.mean(signed_errors))

    if actual_outbreak.any():
        size_error: Optional[float] = float(
            np.mean(np.abs(act_vals[actual_outbreak] - fc_vals[actual_outbreak]))
        )
    else:
        size_error = None

    return {
        "outbreak_detection_rate": detection_rate,
        "false_alarm_rate": false_alarm_rate,
        "outbreak_timing_error": timing_error,
        "outbreak_size_error": size_error,
    }


_calculate_outbreak_metrics = calculate_outbreak_metrics


def evaluate_forecast(
    results: Dict[str, Any],
    testing_data: pd.DataFrame,
    compartment_codes: Tuple[str, ...] = ("C", "D", "I"),
    save_evaluation: bool = False,
    filename: Optional[str] = None,
    outbreak_threshold: Optional[float] = None,
    outbreak_method: str = "mean",
) -> Dict[str, Any]:
    """
    Evaluate forecast performance against test data.

    Args:
        results: Dictionary containing forecast results for each compartment
        testing_data: DataFrame with actual values for comparison
        compartment_codes: Tuple of compartment codes to evaluate
        save_evaluation: Whether to save results to JSON file
        filename: Optional filename for saving (auto-generated if None)
        outbreak_threshold: Optional threshold for outbreak-specific metrics.
            When provided, adds an ``"outbreak"`` entry per compartment.
        outbreak_method: Central tendency column used for outbreak metrics
            (default ``"mean"``).

    Returns:
        Dictionary with evaluation metrics for each compartment and method:
        ``mae``, ``mse``, ``rmse``, ``mape`` (over non-zero actual values; NaN
        if all are zero) and ``smape`` (0-200 scale), plus ``outbreak`` when
        ``outbreak_threshold`` is provided.
    """
    evaluation = {}

    for compartment_code in compartment_codes:
        compartment = results[compartment_code]
        evaluation[compartment_code] = {}

        for method in CENTRAL_TENDENCY_METHODS:
            forecast = np.array(compartment[method].values, copy=True)
            actual = np.array(testing_data[compartment_code].values, copy=True)

            # Replace NaN or inf with 0
            if forecast.size > 0:
                forecast[~np.isfinite(forecast)] = 0
            if actual.size > 0:
                actual[~np.isfinite(actual)] = 0

            if actual.size == 0 and forecast.size == 0:
                mae, mse, rmse, mape, smape = 0, 0, 0, 0, 0
            else:
                mae = mean_absolute_error(actual, forecast)
                mse = mean_squared_error(actual, forecast)
                rmse = np.sqrt(mse)
                mape = _mape(actual, forecast)
                smape = _smape(actual, forecast)

            evaluation[compartment_code][method] = {
                "mae": mae,
                "mse": mse,
                "rmse": rmse,
                "mape": mape,
                "smape": smape,
            }

        if outbreak_threshold is not None:
            evaluation[compartment_code]["outbreak"] = calculate_outbreak_metrics(
                forecast=compartment,
                actual=testing_data[compartment_code],
                threshold=outbreak_threshold,
                method=outbreak_method,
            )

    if save_evaluation:
        if filename is None:
            now = pd.Timestamp.now()
            filename = now.strftime("%Y%m%d%H%M%S")
        with open(f"{filename}.json", "w") as f:
            json.dump(evaluation, f)

    return evaluation


def evaluate_model(
    results: Dict[str, Any], testing_data: pd.DataFrame, **kwargs
) -> Dict[str, Any]:
    """
    Evaluate model performance against test data.

    This is a convenience wrapper around evaluate_forecast.

    Args:
        results: Dictionary containing forecast results for each compartment
        testing_data: DataFrame with actual values for comparison
        **kwargs: Additional keyword arguments passed to evaluate_forecast

    Returns:
        Dictionary with evaluation metrics for each compartment and method
    """
    return evaluate_forecast(results, testing_data, **kwargs)
