# Real-World Measles Validation Results (Issue #142)

## Overview

End-to-end validation of `dynasir` on real-world annual measles surveillance data from Our World in Data (`examples/data/owid/measles_us_cases.csv`, `examples/data/owid/reported_cases_measles.csv`, and `examples/data/owid/measles_vaccination_mcv1.csv`) demonstrates reliable fitting, outbreak detection, outbreak-specific evaluation, Monte Carlo probabilistic forecasting, and coverage-based SIRDV herd immunity tracking across both epidemic resurgence and elimination regimes.

## Datasets and Preprocessing Guidelines

1. **Native Annual Frequency and Zero-Safe Incidence Mode:**
   - Index annual observations at year-end (`YearEnd(0)`, for example `1980-12-31`) and pass explicit `start`/`stop` year-end timestamps to `Model`.
   - Use `DataContainer(..., mode="incidence", frequency="YE", window=1, incidence_offset=1.0)`.
   - Setting `incidence_offset=1.0` keeps rates finite across zero-case elimination years (17 zero-case years in Mexico between 1980 and 2023) without altering compartment counts.
2. **Coverage-Based SIRDV (`coverage_based=True`):**
   - Pass Our World in Data MCV1 percentages (`[0, 100]`) directly via column `V`; `DataContainer` normalizes coverage into `[0, 1]` and enforces $S + I_{\mathrm{active}} + R + D + V = N$.
   - Compare against the measles herd immunity threshold $p_c = 1 - 1/R_0 \approx 0.95$ (corresponding to $R_0 \in [12, 18]$).
3. **Interpreting Central Tendency in Annual Cohort Forecasts:**
   - Upper-scenario combinations (`upper|point|...`) compound exponentially over multi-year horizons and pull the scenario `mean` upward.
   - Always inspect `median` (`outbreak_method="median"`) alongside `forecast_probabilistic(...)` quantiles (`q05` through `q95`) and exceedance probabilities.

## Case Study Summaries

- **United States (`1980–2024`, `examples/notebooks/measles_usa_case_study.ipynb`, `examples/validation_usa_measles_real_data.py`):**
  - Captures the 1989–1991 resurgence, post-2000 elimination, and 2019 reintroduction (`1,274` cases), with mean MCV1 herd immunity gap of `3.36%` below the `95%` threshold and realistic `median` forecasts (`277.5` cases in 2019, `7.5–18.6` in 2020–2024).
- **Mexico (`1980–2023`, `examples/notebooks/measles_mexico_case_study.ipynb`):**
  - Handles 17 zero-case elimination years without `LinAlgError` or `NaN` values, tracks MCV1 coverage expansion from `21%` in the early 1980s toward elimination-era levels, and evaluates 2020 reintroduction risk probabilistically.
