"""Horizontal quantile-wise median ensembling for epidemic forecasts (v1.2.0)."""

from __future__ import annotations

from typing import Sequence

import numpy as np
import pandas as pd


def quantile_median_ensemble(
    component_quantiles: Sequence[pd.DataFrame],
) -> pd.DataFrame:
    """Combine component predictive quantile frames by horizontal quantile-wise median.

    Each element of ``component_quantiles`` must share the same ``DatetimeIndex``
    (or row index) and quantile level columns. Taking the elementwise median
    across models preserves quantile monotonicity across levels by construction
    and avoids mixture-variance inflation when component medians diverge.
    """
    if not component_quantiles:
        raise ValueError("component_quantiles must contain at least one DataFrame")
    ref = component_quantiles[0]
    for i, df in enumerate(component_quantiles[1:], start=1):
        if not df.index.equals(ref.index):
            raise ValueError(f"Component {i} index does not match component 0")
        if list(df.columns) != list(ref.columns):
            raise ValueError(f"Component {i} quantile columns do not match component 0")
    stacked = np.stack([df.to_numpy(dtype=float) for df in component_quantiles], axis=0)
    combined = np.median(stacked, axis=0)
    return pd.DataFrame(combined, index=ref.index, columns=ref.columns)


def point_median_ensemble(arrays: Sequence[np.ndarray]) -> np.ndarray:
    """Combine component point forecast arrays by elementwise median."""
    if not arrays:
        raise ValueError("arrays must contain at least one array")
    stacked = np.stack([np.asarray(a, dtype=float) for a in arrays], axis=0)
    return np.median(stacked, axis=0)
