"""Unit tests for analysis.formatting and scenario comparison utilities."""

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import pytest

from dynasir.analysis.formatting import (
    add_forecast_highlight,
    format_count_axis,
    format_subplot_grid,
    format_time_axis,
    set_professional_style,
    use_professional_style,
)
from dynasir.analysis.visualization import compare_scenarios

plt.switch_backend("Agg")


def test_format_time_axis_ranges():
    """Verify format_time_axis across short, medium, long, and edge indices."""
    for periods, expected_range in ((20, "short"), (120, "medium"), (500, "long")):
        dates = pd.date_range("2020-01-01", periods=periods, freq="D")
        fig, ax = plt.subplots()
        ax.plot(dates, np.arange(periods))
        returned = format_time_axis(ax, dates, time_range="auto")
        assert returned is ax
        assert ax.xaxis.get_major_formatter() is not None
        plt.close(fig)

    # Single-timestamp index and empty/None guards
    single_idx = pd.date_range("2020-01-01", periods=1, freq="D")
    fig, ax = plt.subplots()
    assert format_time_axis(ax, single_idx) is ax
    assert format_time_axis(ax, pd.DatetimeIndex([])) is ax
    assert format_time_axis(ax, None) is ax
    plt.close(fig)


def test_format_subplot_grid_layouts():
    """Verify format_subplot_grid for single, 1D, and 2D axis layouts."""
    dates = pd.date_range("2020-01-01", periods=90, freq="D")

    fig1, ax1 = plt.subplots()
    format_subplot_grid(ax1, dates)
    plt.close(fig1)

    fig2, axes1d = plt.subplots(3, 1)
    format_subplot_grid(axes1d, dates, hide_inner_xlabels=True)
    assert all(not lbl.get_visible() for lbl in axes1d[0].get_xticklabels())
    plt.close(fig2)

    fig3, axes2d = plt.subplots(2, 2)
    format_subplot_grid(axes2d, dates, hide_inner_xlabels=False)
    plt.close(fig3)


def test_add_forecast_highlight_with_and_without_boundary():
    """Verify add_forecast_highlight adds patch and optional vertical boundary."""
    dates = pd.date_range("2020-01-01", periods=10, freq="D")
    fig, ax = plt.subplots()
    ax.plot(dates, np.arange(10))
    add_forecast_highlight(ax, dates[5], dates[9], add_boundary_line=True)
    assert len(ax.patches) == 1
    assert len(ax.lines) == 2
    plt.close(fig)

    fig2, ax2 = plt.subplots()
    ax2.plot(dates, np.arange(10))
    add_forecast_highlight(ax2, dates[5], dates[9], add_boundary_line=False)
    assert len(ax2.patches) == 1
    assert len(ax2.lines) == 1
    plt.close(fig2)


def test_format_count_axis():
    """Verify human-readable formatting for small and large counts."""
    fig, ax = plt.subplots()
    formatter_y = format_count_axis(
        ax, axis="y", decimals=1
    ).yaxis.get_major_formatter()
    assert formatter_y(0, 0) == "0"
    assert formatter_y(42, 0) == "42"
    assert formatter_y(1500, 0) == "1.5K"
    assert formatter_y(2_000_000, 0) == "2M"
    assert formatter_y(3_400_000_000, 0) == "3.4B"

    format_count_axis(ax, axis="x", decimals=2)
    with pytest.raises(ValueError, match="axis must be"):
        format_count_axis(ax, axis="z")
    with pytest.raises(ValueError, match="decimals must be"):
        format_count_axis(ax, decimals=-1)
    plt.close(fig)


def test_professional_style_and_context_manager():
    """Verify use_professional_style restores rcParams cleanly."""
    original_figsize = list(plt.rcParams["figure.figsize"])
    with use_professional_style(figure_size=(14, 9), font_size=13):
        assert list(plt.rcParams["figure.figsize"]) == [14.0, 9.0]
        assert plt.rcParams["font.size"] == 13.0
        assert plt.rcParams["axes.spines.top"] is False
    assert list(plt.rcParams["figure.figsize"]) == original_figsize

    with plt.rc_context():
        set_professional_style(figure_size=(10, 6), font_size=10)
        assert list(plt.rcParams["figure.figsize"]) == [10.0, 6.0]


def test_compare_scenarios_axes_and_empty_guard():
    """Verify compare_scenarios works with custom axes and empty scenarios."""
    dates = pd.date_range("2020-01-01", periods=5, freq="D")
    scenarios = {
        "Baseline": {"I": pd.DataFrame({"mean": [10, 20, 30, 40, 50]}, index=dates)},
        "Missing": {"C": pd.DataFrame({"mean": [1, 2, 3, 4, 5]}, index=dates)},
    }
    fig, ax = plt.subplots()
    returned = compare_scenarios(scenarios, compartment_code="I", ax=ax, show=False)
    assert returned is ax
    assert len(ax.lines) == 1
    plt.close(fig)

    fig_empty, ax_empty = plt.subplots()
    compare_scenarios({}, compartment_code="I", ax=ax_empty, show=False)
    assert len(ax_empty.lines) == 0
    plt.close(fig_empty)
