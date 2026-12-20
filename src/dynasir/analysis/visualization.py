"""
Visualization functions for epidemiological models and forecasts.

This module provides functions to visualize epidemic data, model results,
and forecasts with various plotting options.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional, Sequence, Union

import matplotlib.pyplot as plt
import pandas as pd

from ..core.constants import (
    CENTRAL_TENDENCY_METHODS,
    COMPARTMENT_LABELS,
    METHOD_COLORS,
    METHOD_NAMES,
)
from .formatting import format_time_axis


def _overlay_outbreak_alerts(
    ax: plt.Axes,
    alerts: Union[pd.DataFrame, Sequence[Dict[str, Any]]],
    highlight_color: str = "red",
    highlight_alpha: float = 0.18,
    show_start_markers: bool = True,
) -> None:
    """Overlay shaded outbreak periods and alert start markers onto axes."""
    if isinstance(alerts, pd.DataFrame):
        if alerts.empty:
            return
        records = alerts.to_dict("records")
    else:
        records = list(alerts)
        if not records:
            return

    added_span_label = False
    added_marker_label = False
    for alert in records:
        start_date = alert["start_date"]
        end_date = alert.get("end_date", start_date)
        if start_date != end_date:
            ax.axvspan(
                start_date,
                end_date,
                color=highlight_color,
                alpha=highlight_alpha,
                label=None if added_span_label else "Outbreak Alert",
                zorder=0,
            )
            added_span_label = True
        if show_start_markers:
            ax.axvline(
                x=start_date,
                color=highlight_color,
                linestyle=":",
                linewidth=1.8,
                alpha=0.9,
                label=None if added_marker_label else "Alert Start",
                zorder=5,
            )
            added_marker_label = True


def visualize_results(
    results: Dict[str, Any],
    compartment_code: str,
    testing_data: Optional[pd.DataFrame] = None,
    log_response: bool = False,
    alpha: float = 0.3,
    format_axis: bool = True,
    alerts: Optional[Union[pd.DataFrame, Sequence[Dict[str, Any]]]] = None,
) -> None:
    """
    Visualize forecast results for a specific compartment.

    Args:
        results: Dictionary containing forecast results for each compartment
        compartment_code: Code of the compartment to visualize (e.g., 'C', 'D', 'I')
        testing_data: Optional DataFrame with actual values for comparison
        log_response: Whether to use logarithmic scale for y-axis
        alpha: Transparency for simulation paths
        format_axis: Apply professional time axis formatting (default: True)

    Raises:
        KeyError: If compartment_code is not found in results

    Examples:
        >>> results = model.results
        >>> visualize_results(
        ...     results,
        ...     "C",
        ...     testing_data=test_df,
        ...     log_response=True,
        ...     format_axis=True
        ... )
    """
    if compartment_code not in results:
        raise KeyError(f"Compartment '{compartment_code}' not found in results")

    # Work on a local copy and align the forecast index to testing_data when provided
    compartment = results[compartment_code].copy()

    if testing_data is not None:
        target_index = testing_data.index
        # Align forecast to test period if lengths match or test covers forecast
        if len(target_index) == len(compartment.index):
            compartment.index = target_index
        elif len(target_index) >= len(compartment.index):
            compartment.index = target_index[: len(compartment.index)]

    # Plot individual simulation paths with low alpha
    for col in compartment.columns:
        if col not in CENTRAL_TENDENCY_METHODS:  # Skip central tendency methods
            plt.plot(
                compartment.index,
                compartment[col].values,
                color="gray",
                alpha=alpha,
                linestyle="--",
            )

    # Plot central tendency methods
    for i, method in enumerate(CENTRAL_TENDENCY_METHODS):
        if method in compartment:
            central_tendency = compartment[method]
            plt.plot(
                central_tendency.index,
                central_tendency.values,
                color=METHOD_COLORS[method],
                label=METHOD_NAMES[method],
                linewidth=2,
            )

    # Plot actual testing data if provided
    if testing_data is not None and compartment_code in testing_data.columns:
        plt.plot(
            testing_data.index,
            testing_data[compartment_code],
            color="red",
            label="Actual",
            linewidth=2,
        )

    plt.xlabel("Date")
    plt.ylabel(f"{COMPARTMENT_LABELS[compartment_code]} Cases")
    plt.title(f"Forecast for {COMPARTMENT_LABELS[compartment_code]}")
    plt.legend()
    plt.grid(True, alpha=0.3)

    if log_response:
        plt.yscale("log")

    # Apply professional time axis formatting if requested
    if format_axis:
        ax = plt.gca()
        format_time_axis(ax, compartment.index, time_range="auto")

    if alerts is not None:
        _overlay_outbreak_alerts(plt.gca(), alerts)
        plt.legend()


def visualize_outbreaks(
    results: Dict[str, Any],
    alerts: Union[pd.DataFrame, Sequence[Dict[str, Any]]],
    compartment_code: str = "I",
    testing_data: Optional[pd.DataFrame] = None,
    log_response: bool = False,
    alpha: float = 0.3,
    format_axis: bool = True,
    ax: Optional[plt.Axes] = None,
    highlight_color: str = "red",
    highlight_alpha: float = 0.18,
    show_start_markers: bool = True,
) -> plt.Axes:
    """Visualize forecast results with highlighted outbreak alert periods.

    Args:
        results: Dictionary containing forecast results for each compartment.
        alerts: Alerts DataFrame from :func:`detect_outbreaks` or
            ``Model.monitor_outbreaks``, or a sequence of alert dicts.
        compartment_code: Compartment to visualize (default ``"I"``).
        testing_data: Optional actual testing DataFrame overlay.
        log_response: Whether to use a logarithmic y-axis.
        alpha: Transparency for individual simulation paths.
        format_axis: Apply time-axis formatting (default ``True``).
        ax: Optional matplotlib axes to draw onto.
        highlight_color: Shading and marker color for alerts.
        highlight_alpha: Shading transparency for outbreak spans.
        show_start_markers: Draw vertical markers at alert onset dates.

    Returns:
        plt.Axes: Axes containing the outbreak visualization.
    """
    if ax is None:
        _, ax = plt.subplots(figsize=(10, 6))
    plt.sca(ax)
    visualize_results(
        results=results,
        compartment_code=compartment_code,
        testing_data=testing_data,
        log_response=log_response,
        alpha=alpha,
        format_axis=format_axis,
    )
    _overlay_outbreak_alerts(
        ax,
        alerts=alerts,
        highlight_color=highlight_color,
        highlight_alpha=highlight_alpha,
        show_start_markers=show_start_markers,
    )
    ax.legend()
    return ax


def compare_scenarios(
    scenarios: Dict[str, Any],
    compartment_code: str = "I",
    level: str = "point",  # Default to point estimate (beta_level='point')
    title: Optional[str] = None,
    ax: Optional[plt.Axes] = None,
    show: bool = False,
) -> plt.Axes:
    """
    Compare multiple simulation scenarios on a single plot.

    Args:
        scenarios: Dictionary mapping scenario names to results Box objects
                  (output of model.create_scenario() or model.results)
        compartment_code: Compartment code to visualize (default 'I')
        level: Forecasting level to plot (default 'point').
               This refers to the middle component of the scenario key
               (alpha|beta|gamma), specifically the beta level which drives transmission.
        title: Optional custom title
        ax: Optional matplotlib axes to plot onto. If None, creates a new figure.
        show: Whether to call ``plt.show()`` after plotting (default False).

    Returns:
        plt.Axes: The axes containing the scenario comparison plot.

    Examples:
        >>> scenarios = {
        ...     "Baseline": model.results,
        ...     "High Beta": results_high,
        ...     "No Importation": results_closed
        ... }
        >>> compare_scenarios(scenarios, "I")
    """
    if ax is None:
        _, ax = plt.subplots(figsize=(10, 6))

    last_index = None
    plotted = False
    for name, results_box in scenarios.items():
        if compartment_code not in results_box:
            logging.warning(
                "Compartment %s not found in scenario %s", compartment_code, name
            )
            continue

        df = results_box[compartment_code]

        if "mean" in df.columns:
            series = df["mean"]
        else:
            series = df.mean(axis=1)

        ax.plot(series.index, series.values, label=name, linewidth=2)
        last_index = series.index
        plotted = True

    ax.set_xlabel("Date")
    ax.set_ylabel(
        f"{COMPARTMENT_LABELS.get(compartment_code, compartment_code)} (Mean)"
    )
    ax.set_title(
        title
        or f"Scenario Comparison: {COMPARTMENT_LABELS.get(compartment_code, compartment_code)}"
    )
    if plotted:
        ax.legend()
    ax.grid(True, alpha=0.3)

    if last_index is not None and isinstance(last_index, pd.DatetimeIndex):
        format_time_axis(ax, last_index)

    if show:
        plt.tight_layout()
        plt.show()

    return ax
