"""Tests for conformal calibration and interval scores (dynasir.analysis.intervals)."""

import math

import numpy as np
import pandas as pd
import pytest

from dynasir.analysis import (
    causal_calibration_mask,
    conformal_quantile,
    cqr_interval,
    empirical_coverage,
    interval_score,
    nest_central_intervals,
    split_conformal_interval,
    weighted_interval_score,
)

ALPHAS = (0.05, 0.2, 0.5)


def _pinball(q, y, tau):
    return (np.where(y <= q, 1.0, 0.0) - tau) * (q - y)


def test_interval_score_closed_forms():
    assert (
        interval_score(np.array([2.0]), np.array([6.0]), np.array([4.0]), 0.5)[0] == 4.0
    )
    assert (
        interval_score(np.array([2.0]), np.array([6.0]), np.array([7.0]), 0.5)[0] == 8.0
    )
    assert (
        interval_score(np.array([2.0]), np.array([6.0]), np.array([1.0]), 0.05)[0]
        == 44.0
    )


def test_weighted_interval_score_equals_mean_pinball_loss():
    rng = np.random.default_rng(12)
    n = 500
    y = rng.lognormal(3.0, 1.0, n)
    center = rng.lognormal(3.0, 1.0, n)
    bounds = {}
    total = _pinball(center, y, 0.5)
    for alpha, spread in zip(ALPHAS, (3.0, 2.0, 1.0)):
        lo = center - spread * rng.uniform(0.5, 2.0, n)
        hi = center + spread * rng.uniform(0.5, 2.0, n)
        bounds[alpha] = (lo, hi)
        total = (
            total + _pinball(lo, y, alpha / 2.0) + _pinball(hi, y, 1.0 - alpha / 2.0)
        )
    expected = total / (len(ALPHAS) + 0.5)
    assert np.allclose(weighted_interval_score(center, bounds, y), expected, rtol=1e-12)
    assert np.allclose(weighted_interval_score(center, {}, y), np.abs(y - center))


def test_conformal_quantile_finite_sample_rule():
    scores = np.arange(1.0, 20.0)  # n = 19
    assert conformal_quantile(scores, 0.05) == 19.0
    assert conformal_quantile(scores[:18], 0.05) == math.inf
    assert conformal_quantile(np.arange(1.0, 40.0), 0.05) == 38.0
    assert conformal_quantile(np.array([3.0, 1.0, 2.0]), 0.5) == 2.0
    assert conformal_quantile(np.arange(1.0, 10.0), 0.2) == 8.0
    assert conformal_quantile(np.empty(0), 0.5) == math.inf
    for bad in (0.0, 1.0, -0.1):
        with pytest.raises(ValueError, match="alpha"):
            conformal_quantile(scores, bad)


def test_split_conformal_returns_an_unbounded_interval_when_too_few_scores():
    lo, hi = split_conformal_interval(10.0, np.ones(5), np.ones(5), 0.05)
    assert lo == 0.0 and hi == math.inf
    lo, hi = cqr_interval(1.0, 2.0, np.ones(5), np.ones(5), np.ones(5), 0.05)
    assert lo == 0.0 and hi == math.inf


def test_split_conformal_covers_at_the_nominal_rate_on_exchangeable_data():
    rng = np.random.default_rng(2026)
    n_cal, n_trials, alpha = 39, 4000, 0.05
    hits = 0
    for _ in range(n_trials):
        point = rng.lognormal(6.0, 0.5, n_cal + 1)
        obs = point * np.exp(rng.standard_t(4, n_cal + 1) * 0.3)
        lo, hi = split_conformal_interval(point[-1], point[:-1], obs[:-1], alpha)
        hits += int(lo <= obs[-1] <= hi)
    cover = hits / n_trials
    se = math.sqrt(0.95 * 0.05 / n_trials)
    assert 1.0 - alpha - 4.0 * se <= cover <= 1.0 - alpha + 1.0 / (n_cal + 1) + 4.0 * se


def test_cqr_widens_narrows_and_never_crosses():
    n = 39
    lower = np.full(n, 100.0)
    upper = np.full(n, 400.0)
    lo, hi = cqr_interval(100.0, 400.0, lower, upper, upper.copy(), 0.05)
    assert np.isclose(lo, 100.0) and np.isclose(hi, 400.0)
    lo, hi = cqr_interval(100.0, 400.0, lower, upper, np.full(n, 800.0), 0.05)
    assert lo < 100.0 and hi > 400.0
    assert np.isclose(np.log1p(hi) - np.log1p(400.0), np.log1p(800.0) - np.log1p(400.0))
    mid = float(np.expm1(0.5 * (np.log1p(100.0) + np.log1p(400.0))))
    lo, hi = cqr_interval(100.0, 400.0, lower, upper, np.full(n, mid), 0.05)
    assert np.isclose(lo, mid) and np.isclose(hi, mid)
    lo, hi = cqr_interval(100.0, 110.0, lower, upper, np.full(n, mid), 0.05)
    assert lo <= hi


def test_nesting_keeps_the_median_inside_every_interval():
    bounds = {0.05: (90.0, 300.0), 0.2: (95.0, 450.0), 0.5: (110.0, 150.0)}
    nested = nest_central_intervals(102.0, bounds)
    assert list(nested) == list(bounds)
    lo95, hi95 = nested[0.05]
    lo80, hi80 = nested[0.2]
    lo50, hi50 = nested[0.5]
    assert lo95 <= lo80 <= lo50 <= 102.0 <= hi50 <= hi80 <= hi95
    assert nested[0.5] == (102.0, 150.0)
    assert nested[0.05] == (90.0, 450.0)


def test_causal_calibration_mask_uses_only_observed_outcomes():
    targets = ["2022-01-01", "2022-01-08", "2022-01-15", pd.Timestamp("2022-01-22")]
    mask = causal_calibration_mask(targets, "2022-01-15")
    assert mask.tolist() == [True, True, True, False]
    assert not causal_calibration_mask(targets, "2021-12-31").any()


def test_empirical_coverage_counts_closed_intervals():
    assert empirical_coverage([0, 0, 0, 0], [1, 1, 1, 1], [0, 1, 2, -1]) == 0.5
    with pytest.raises(ValueError):
        empirical_coverage([], [], [])
