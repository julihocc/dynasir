"""
Analysis module for DynaSIR package.

This module provides visualization and evaluation functionality
for epidemiological models and forecasts.

Modules:
    visualization: Functions for plotting and visualizing epidemic data and forecasts
    evaluation: Metrics and evaluation functions for model performance assessment
    formatting: Utilities for professional plot formatting and styling
    intervals: Conformal calibration and proper scores of predictive intervals
"""

from .detection import ALERT_COLUMNS, detect_outbreaks
from .evaluation import (
    calculate_outbreak_metrics,
    evaluate_forecast,
    evaluate_model,
)
from .formatting import (
    add_forecast_highlight,
    format_count_axis,
    format_subplot_grid,
    format_time_axis,
    set_professional_style,
    use_professional_style,
)
from .intervals import (
    causal_calibration_mask,
    conformal_quantile,
    cqr_interval,
    empirical_coverage,
    interval_score,
    nest_central_intervals,
    split_conformal_interval,
    weighted_interval_score,
)
from .probabilistic import (
    compute_outbreak_probability,
    compute_outbreak_size_quantiles,
    compute_time_to_elimination,
)
from .reporting import ModelReport, create_comparison_report
from .visualization import compare_scenarios, visualize_outbreaks, visualize_results

__all__ = [
    "ALERT_COLUMNS",
    "detect_outbreaks",
    "calculate_outbreak_metrics",
    "evaluate_forecast",
    "evaluate_model",
    "compare_scenarios",
    "visualize_outbreaks",
    "visualize_results",
    "format_time_axis",
    "format_count_axis",
    "format_subplot_grid",
    "add_forecast_highlight",
    "set_professional_style",
    "use_professional_style",
    "ModelReport",
    "create_comparison_report",
    "causal_calibration_mask",
    "conformal_quantile",
    "cqr_interval",
    "empirical_coverage",
    "interval_score",
    "nest_central_intervals",
    "split_conformal_interval",
    "weighted_interval_score",
    "compute_outbreak_probability",
    "compute_outbreak_size_quantiles",
    "compute_time_to_elimination",
]
