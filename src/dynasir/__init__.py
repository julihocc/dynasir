"""DynaSIR: Hybrid epidemic intelligence for SIRD/SIRDV inverse modeling.

This package provides tools for modeling and analyzing epidemic data using
discrete SIRD/SIRDV models combined with time series analysis.

v1.3.0 Highlights:
- Outbreak detection (detect_outbreaks), Model.monitor_outbreaks, and
  visualize_outbreaks alert overlays
- Outbreak-specific evaluation metrics (OUTBREAK_METRICS, calculate_outbreak_metrics)
- Monte Carlo probabilistic forecasting (Model.forecast_probabilistic,
  PredictivePaths.outbreak_summary, vectorized simulate_monte_carlo)
- Coverage-based SIRDV with waning immunity and Model.calculate_herd_immunity_gap
- Enhanced formatting utilities (format_count_axis, use_professional_style) and
  real-world United States and Mexico measles case studies

v1.2.0 Highlights:
- Stabilized ConstrainedSIRDModel.stabilized() pipeline: causal Stage 1 Hampel
  filter, weekday adjustment, Erlang-4 kernels, and fixed-prior waning
- Equilibrium-anchored damped Bayesian VAR with Lenza-Primiceri shock scaling,
  three-layer Monte Carlo propagation, Conformal PID Control, quantile-median
  ensemble, and hierarchical multilevel pooling

v1.1.0 Highlights:
- ConstrainedSIRDModel (dynasir.models.constrained): stick-breaking removal
  rates (beta + gamma < 1), guarded reconstruction and recursion, and VAR
  Monte Carlo predictive paths
- dynasir.analysis.intervals: conformal and CQR intervals, interval score,
  weighted interval score, and coverage

Version: 1.3.0
"""

import logging

# Import main functionality from modular structure
from .analysis.detection import ALERT_COLUMNS, detect_outbreaks
from .analysis.evaluation import (
    calculate_outbreak_metrics,
    evaluate_forecast,
    evaluate_model,
)
from .analysis.probabilistic import (
    compute_outbreak_probability,
    compute_outbreak_size_quantiles,
    compute_time_to_elimination,
)
from .analysis.formatting import (
    add_forecast_highlight,
    format_count_axis,
    format_subplot_grid,
    format_time_axis,
    set_professional_style,
    use_professional_style,
)
from .analysis.visualization import (
    compare_scenarios,
    visualize_outbreaks,
    visualize_results,
)
from .core.config import get_settings

# Import specific constants and exceptions to avoid star imports
from .core.constants import (
    ACTIVE_INFECTIONS,
    CENTRAL_TENDENCY_METHODS,
    COMPARTMENT_LABELS,
    COMPARTMENTS,
    FORECASTING_LEVELS,
    LOGIT_RATIOS,
    METHOD_COLORS,
    METHOD_NAMES,
    OUTBREAK_METRICS,
    RATIOS,
    RESULT_COMPARTMENTS,
)
from .core.exceptions import (
    DataValidationError,
    DateRangeError,
    DynaSIRError,
    NotDataFrameError,
)
from .data.container import DataContainer, validate_data
from .epydemics import process_data_from_owid
from .models.constrained import ConstrainedSIRDModel
from .models.sird import Model
from .utils.transformations import prepare_for_logit_function

__version__ = "1.3.0"
__author__ = "Juliho David Castillo Colmenares"
__email__ = "juliho.colmenares@gmail.com"

# Configure logging
settings = get_settings()
logging.basicConfig(level=settings.LOG_LEVEL, format=settings.LOG_FORMAT)

# Define __all__ for explicit exports
__all__ = [
    # Version info
    "__version__",
    "__author__",
    "__email__",
    # Constants
    "RATIOS",
    "LOGIT_RATIOS",
    "COMPARTMENTS",
    "COMPARTMENT_LABELS",
    "RESULT_COMPARTMENTS",
    "ACTIVE_INFECTIONS",
    "FORECASTING_LEVELS",
    "CENTRAL_TENDENCY_METHODS",
    "METHOD_NAMES",
    "METHOD_COLORS",
    "OUTBREAK_METRICS",
    "ALERT_COLUMNS",
    # Exceptions
    "DynaSIRError",
    "NotDataFrameError",
    "DataValidationError",
    "DateRangeError",
    # Analysis functions
    "detect_outbreaks",
    "calculate_outbreak_metrics",
    "evaluate_forecast",
    "evaluate_model",
    "compare_scenarios",
    "visualize_outbreaks",
    "visualize_results",
    "compute_outbreak_probability",
    "compute_outbreak_size_quantiles",
    "compute_time_to_elimination",
    # Formatting utilities
    "format_time_axis",
    "format_count_axis",
    "format_subplot_grid",
    "add_forecast_highlight",
    "set_professional_style",
    "use_professional_style",
    # Main classes and functions
    "DataContainer",
    "Model",
    "ConstrainedSIRDModel",
    "process_data_from_owid",
    "validate_data",
    "prepare_for_logit_function",
]
