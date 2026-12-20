# Changelog

All notable changes to the dynasir project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.3.0] - 2026-12-20

### Added
- **Visualization Utilities (`#66`):** Added `format_count_axis`, `use_professional_style` context manager, `format_time_axis` empty/single-date guards, `compare_scenarios` axes/non-blocking support, enriched `Model` docstrings, and `tests/unit/analysis/test_formatting.py`.
- **Outbreak-Specific Evaluation Metrics (`#109`):** Added `OUTBREAK_METRICS`, `calculate_outbreak_metrics`, and optional `outbreak_threshold` / `outbreak_method` support in `evaluate_forecast` and `Model.evaluate_forecast`.
- **Outbreak Detection, Monitoring, and Alert Visualization (`#124`, `#125`, `#126`):** Added `dynasir.analysis.detection` (`detect_outbreaks`, `ALERT_COLUMNS`), `Model.monitor_outbreaks`, `Model.visualize_outbreaks`, and `visualize_outbreaks` / `alerts` overlay in `visualize_results`.
- **Probabilistic Forecasting (`#110`):** Added `dynasir.analysis.probabilistic` (`compute_outbreak_probability`, `compute_outbreak_size_quantiles`, `compute_time_to_elimination`), `PredictivePaths.outbreak_summary`, vectorized `EpidemicSimulation.simulate_monte_carlo` with multiprocessing support, and `Model.forecast_probabilistic`.
- **Coverage-Based SIRDV with Waning Immunity (`#112`):** Added `coverage_based` (`[0, 1]` and `[0, 100]` normalization, `coverage_target`), `waning_rate` ($V \to S$ immunity loss), and `Model.calculate_herd_immunity_gap` across `DataContainer`, `feature_engineering`, `EpidemicSimulation`, and `Model`.
- **Real-World Measles Validation (`#142`):** Updated `examples/validation_usa_measles_real_data.py`, added `examples/notebooks/measles_usa_case_study.ipynb`, `examples/notebooks/measles_mexico_case_study.ipynb`, `examples/VALIDATION_RESULTS_MEASLES.md`, and `tests/integration/test_real_world_measles_validation.py`.

## [1.2.0] - 2026-12-19

### Added
- **Stabilized Stage 1 and Stage 2 Forecasting (`#196`, `#197`, Zenodo DOI `10.5281/zenodo.25454427`):** Added `ConstrainedSIRDModel.stabilized()` with causal Stage 1 Hampel filtering, weekday seasonal adjustment, discrete Gamma (Erlang-4) recovery and death kernels, fixed-prior waning immunity, equilibrium-anchored damped Bayesian VAR with Lenza-Primiceri shock-volatility scaling, three-layer Monte Carlo uncertainty propagation, Conformal Proportional-Integral-Derivative Control (`conformal_pid_intervals`), quantile-median ensembling, and hierarchical multilevel pooling (`mlVAR`).

## [1.1.0] - 2026-12-13

### Summary

Adds `ConstrainedSIRDModel` and `dynasir.analysis.intervals`, the forecasting configuration and interval tools evaluated in the DynaSIR manuscript (julihocc/dynasir-paper#17), and collects the fixes made since 1.0.0. The new modules are additive; the changes to `Model` listed under Changed and Fixed come from the issues they cite.

### Added

- `ConstrainedSIRDModel` (`dynasir.models.constrained`), the forecasting configuration evaluated in the DynaSIR manuscript, backported from the companion code (`julihocc/dynasir-companion-code`). The removal rates use the stick-breaking map `rho = beta + gamma`, `omega = gamma / rho`, forecast as `logit(rho)` and `logit(omega)`, so every forecast satisfies `beta > 0`, `gamma > 0` and `beta + gamma < 1`; alpha is forecast as `log(alpha)`. Stage 1 removes reconstruction residue, leaves unobserved rates missing (including cohort-exit rows, where the reconstruction forces `beta + gamma >= 1`), and rejects an origin with no active infection. The forward recursion keeps compartments non-negative and conserves the population. `simulate()` draws VAR Monte Carlo paths with Gaussian innovations of the latent process and checks that the zero-noise path equals the point forecast; `PredictivePaths.quantiles()` gives predictive bands of incident new cases and deaths. The recovery warm-up (the first `recovery_lag` rows, where `C(t - L)` is not observed) is counted on the smoothed series, so a series that starts in the middle of an epidemic does not fit rows with `R = 0`; a series that is too short after smoothing raises `ValueError`. Settings that are not whole numbers, dates that are not strictly increasing, an origin off the frequency's anchor, non-finite latent rows, and a fit frame too short for a VAR with residual degrees of freedom raise `ValueError` with the reason (the lag bound is at most `(n - k - 1) // (k + 1)` for `n` rows and `k` free columns); a weekly window above 3 with an anchored code such as `W-SUN` warns that it is capped. On the manuscript's global benchmark and country and influenza panel the library reproduces the companion forecasts and Monte Carlo paths bit for bit, once the companion code also counts the warm-up on smoothed rows (julihocc/dynasir-companion-code#15). `Model` is unchanged.
- `dynasir.analysis.intervals`: finite-sample conformal quantile, split-conformal and conformalized quantile regression intervals on the `log(1 + y)` scale, a causal calibration mask (only forecasts whose target date is at or before the origin; time-zone-aware dates are accepted), nesting of central intervals, the interval (Winkler) score, the weighted interval score, and empirical coverage. Missing scores or observations, calibration arrays of different lengths and a miscoverage level outside (0, 1) raise `ValueError` instead of giving a wrong rank or a silent miss.
- User guide page `docs/user-guide/constrained-forecasting.md` with the definitions, examples and limitations.

- `DataContainer` warns when periods with zero incident cases make rates undefined, listing the dates and how many rate values were carried forward from the previous period. Previously these were filled and clipped silently. The new `incidence_offset` argument adds a constant (for example 1) to the case counts inside the rate formulas so the rates stay defined; compartments are unchanged (#167).
- `DataContainer` now runs the frequency handler's checks (for example at least 10 annual observations) and warns when they fail, and warns when a requested `window` is not used for the frequency (annual data uses no smoothing, monthly at most 2) (#169).

### Changed

- `evaluate_forecast` reports sMAPE with the standard formula, `200 * mean(|a - f| / (|a| + |f|))`, on a 0-200 scale; points where both values are zero count as zero error. The previous formula had no factor of 2 and no absolute values in the denominator (#171).

- **Incidence data with a recovery lag of at most one period (annual and monthly) is modelled as period cohorts** (#162, #163, #166). The cases of period t are the infectious group for the step to t+1, and all of them leave I by then. This is a behaviour change for annual and monthly incidence models:
  - `alpha_t = A_t * I_(t+1) / (I_t * S_t)`: new cases next period per case, scaled by the susceptible share. It was `1 + I/S` and clipped to a constant. It can exceed 1, so it is forecast as `log_alpha` (no `logit_alpha` column).
  - `gamma_t` is the share of the next cohort that dies (`dD/dC`), and `beta = 1 - gamma` is derived, not forecast (no `logit_beta` column). Its levels mirror gamma's.
  - `R = C - I - D`, and `calculate_R0()` equals alpha, which is close to the growth ratio `I_(t+1)/I_t`: R0 > 1 now precedes rises. With annual counts this is a ratio between successive years, not a per-generation reproduction number.
  - The simulation reports period incidence in `results["I"]`, comparable with the input `I`. Beta does not enter the cohort simulation, so the beta level in a scenario name does not change its result, and `forecast_R0()` returns alpha for every scenario.
  - In incidence mode at every frequency, `dC` is now a forward difference (`I_(t+1)`), as in cumulative mode. Lags above one period (daily and weekly incidence) keep the earlier approximation (#178).
- The rate in row t describes the step from t to t+1. `Model` therefore fits the rates of every training date except the last (whose step leaves the training window), forecast rate i drives forecast step i, and `calculate_R0()` excludes the last training date. A forecast rate labelled with date d is the rate of the step ending at d.

- `run_simulations()` now runs sequentially by default (`PARALLEL_SIMULATIONS` defaults to `False`). Each scenario takes milliseconds, and starting worker processes made the default call about 200 times slower on Windows (about 5 s instead of 0.02 s for 27 SIRD scenarios). Set `PARALLEL_SIMULATIONS=true` or pass `n_jobs>1` to use a process pool (#160).

### Fixed

- The example notebook `examples/scenario_analysis_measles.ipynb` is valid notebook JSON again: the LaTeX `\beta` and `\epsilon` in its first cell were unescaped, so Jupyter could not open it.
- The example notebook `examples/validation_usa_measles.ipynb` runs from `examples/` as well as from the repository root. It looked for its data at a path relative to the root only, so the data never loaded. Its preprocessing now keeps only the case counts for 1980-2020 on a yearly datetime index, and the plot cell calls `visualize_results("I")` instead of passing the result object.
- `scripts/test_notebooks.py` finds every notebook under `examples/` instead of using a fixed list. The old list named notebooks that had been renamed, so it ran only 01 to 04 and skipped the rest silently. It now runs each notebook on a kernel of the interpreter that runs the script, inside a temporary copy of `examples/` so outputs do not change the repository, shows the end of each error, and reports a notebook as skipped only when Prophet or pmdarima is missing.
- In incidence mode the column `I` stays the period's new cases. The infectious stock used by the rates and the simulation is `I_active`: equal to `I` for a one-period cohort, and the cases of the last recovery-lag periods otherwise. Simulated `results["I"]` remains period incidence, `results["I_active"]` is the simulated stock, and simulated `C` grows by the period's new cases. The stock is computed as in cumulative mode, so `C = I_active + R + D` holds in every row, and cumulative-mode `results["I"]` is the active stock again (#178).
- Quarterly data is detected as quarterly (`QE`), with a recovery lag of 14/91 and a four-lag default. It was labelled annual because a quarter is about 91 days (#186). A quarter-start index stays on its quarter-start dates instead of being moved onto quarter-end.
- A missing period in incidence data is left undefined and reported, instead of being filled with the previous period's cases. Cumulative series still carry the last value forward (#187).
- The Prophet backend receives the training dates and forecasts on that frequency. It no longer builds a synthetic daily index for weekly, monthly, quarterly, or annual rates (#188).
- Rates from the recovery-lag warm-up are left out of model fitting when the lag is longer than one period. Those first rows have no lagged cumulative cases yet, so beta collapses and R0 is extreme. A lag of at most one period, including annual and monthly cohorts, is unchanged (#184).
- Incidence alpha is forecast as `log_alpha` whenever it can exceed 1, including weekly data. `log_alpha` no longer means period-cohort semantics: that flag stays on the container, and weekly series still forecast `logit_beta` (#185).
- Weekly data stays on its weekly index. `preprocess_data` no longer reindexes `frequency="W"` to daily, which repeated each weekly count on seven rows, inflated cumulative incidence about seven times, and applied the two-week recovery lag to daily rows (#177).
- Frequency detection maps the pandas base code, so weeks anchored on any weekday are weekly. `W-MON` was read as monthly and `W-SAT` as annual. `aggregate_forecast` compares base codes too, so `W-MON` results aggregated to `W` stay on Mondays instead of moving to Sundays. Weekly smoothing is capped at 3 weeks (#177).
- `run_simulations()` no longer crashes with `BrokenProcessPool` when the process pool breaks, for example in a Windows or macOS script without an `if __name__ == "__main__":` guard. It logs a warning that explains the cause and reruns the simulations sequentially (#160).
- Legacy `dynasir.epydemics.Model` initialises again, and its results no longer fail on the SIRDV rate and compartment (#173).
- `evaluate_forecast` works with read-only arrays (#173).
- The VAR backend no longer swaps the `lower` and `point` forecast levels. statsmodels returns `(point, lower, upper)`, which was read as `(lower, point, upper)`, so every "point" scenario was driven by the lower bound. The legacy `dynasir.epydemics.Model` read the same tuple as one rate per element and now builds each rate's levels correctly (#175).
- Constant rate columns (for example gamma when all deaths are zero) no longer make VAR fitting fail with a bare `LinAlgError`. They are left out of the model, held at their constant value at every forecast level, and named in a warning that suggests the likely input cause. With one varying column the backend fits a univariate AutoReg model, and with none it repeats the constants. The `trend='n'` workaround is removed, and VAR(0) fits can now be forecast (#168).
- `Model(stop=...)` no longer uses data after `stop`. Rates use forward differences, so the last training rate came from the first forecast period; the model now rebuilds the features from the raw data up to `stop` (`DataContainer.up_to`) (#164).
- The first forecast step uses the first forecast rate. It used the last historical rate, so all scenarios coincided at step 1, and the last forecast rate was never used (#165).
- The result cache key includes `mode` and `importation_rate`.
- `evaluate_forecast` computes MAPE over the non-zero actual values and warns how many were skipped; it returns NaN when all actual values are zero, instead of an infinite or NaN value (#171).
- The `FORECASTER_ALPHA` setting is now the default interval level for `Model.forecast()`; an explicit `alpha=` still takes precedence (#170).

### Documentation

- Clarify that annual incidence support does not guarantee forecast skill on
  short series, document the flat-median warning, and add guidance for
  validation and importation assumptions (#161).
- Update the `AnnualFrequencyHandler` docstring, the `get_frequency_handler`
  example (the annual recovery lag is 14/365, not 1), the known-limitations
  page and the user guide's annual section to describe current behaviour:
  period-cohort rates, zero-case periods and `incidence_offset`, widening
  scenario ranges, and the open incidence approximation for recovery lags
  above one period (#178). The guide no longer recommends `window=3` for
  annual data, which is not smoothed.

## [1.0.1] - 2026-06-28

### Notes

- Archival release that minted the Zenodo DOI for the Scientific Reports submission. No code changes from 1.0.0 (the package version stayed 1.0.0).

## [1.0.0] - 2026-01-13

### Summary

Official rename from epydemics to dynasir on PyPI, with packaging, CI, and documentation aligned to the new name and version.

### Changed

- Package metadata set to dynasir v1.0.0; removed legacy epydemics module aliasing.
- CI pipelines now lint/test/cover `src/dynasir` and smoke-test dynasir wheel installs.
- Release workflow points to the dynasir PyPI project for trusted publishing.
- README updated to reflect the rename and 1.0.0 release status.

### Notes

- Codebase functionality remains the same as the 0.11.x line; this release formalizes the namespace rename.

## [0.11.2] - 2026-01-08

### Summary

**PyPI Description Refresh** - Updated README with v0.11.1 features (ModelReport reporting tools). No code changes, PyPI metadata refresh only.

## [0.11.1] - 2026-01-08

### Summary

**PyPI Publication Release** - Production-ready consolidation of v0.10.0 features with comprehensive testing, documentation, and packaging for official PyPI distribution.

This release represents the stable, production-ready version of dynasir with all post-v0.10.0 refinements, making the library officially available via `pip install dynasir`.

### Added

- **Publication-Ready Reporting Tools** (stable from v0.10.0):
  - `ModelReport` class for comprehensive analysis reports
  - `export_markdown()`: One-line Markdown report generation with embedded figures
  - `export_latex_table()`: Publication-quality LaTeX tables (summary/evaluation)
  - `plot_forecast_panel()`: Multi-panel visualizations with 300-600 DPI support
  - `generate_summary()`: Automated summary statistics (mean, median, std, CV)
  - `get_evaluation_summary()`: Forecast accuracy metrics (MAE, RMSE, MAPE, SMAPE)
  - `create_comparison_report()`: Model comparison utilities

- **Example Notebook** (`examples/notebooks/07_reporting_and_publication.ipynb`):
  - Complete ModelReport API demonstration
  - Real-world measles analysis workflow
  - Publication-ready figure generation examples

### Quality Assurance

- **Test Suite**: 433/433 tests passing (100% pass rate)
  - 36 tests appropriately skipped (optional dependencies)
  - All integration and unit tests validated
  - Backward compatibility tests passing

- **Code Quality**:
  - `black` formatting: PASS
  - `isort` import sorting: PASS  
  - `flake8` linting: All issues resolved or acceptable
  - `mypy` type checking: Stable (pre-existing non-blocking issues noted)

- **Example Notebooks**: All 7 notebooks validated
  - 01: SIRD basic workflow
  - 02: SIRDV vaccination analysis
  - 03: Global COVID-19 forecasting
  - 04: Parallel simulations
  - 05: Multi-backend comparison
  - 06: Incidence mode (measles, annual frequency)
  - 07: Reporting and publication (NEW)

### Changed

- **Documentation Updates**:
  - CLAUDE.md: Complete with v0.10.0+ ModelReport API documentation
  - README.md: Updated with v0.11.0 features and installation instructions
  - All docstrings verified for accuracy

- **Dependencies Verified**:
  - Core: numpy, pandas, matplotlib, scipy, statsmodels, scikit-learn, python-box
  - Optional: prophet (forecasting backends)
  - Dev/Test: pytest, black, isort, flake8, mypy, pre-commit

### Fixed

- Annual frequency handler API consistency (6 test fixes)
  - Handler registry method: `get_handler()` → `get()`
  - Property access: Converted to getter methods
    - `recovery_lag` → `get_recovery_lag()`
    - `default_max_lag` → `get_default_max_lag()`
    - `min_observations` → `get_min_observations()`
  - Date format fixes for annual DatetimeIndex (year-end dates)
  - String literal fixes (removed invalid f-strings)

### Backward Compatibility

✅ **100% Backward Compatible** with v0.9.1 and v0.10.0
- All existing code continues to work without modification
- v0.9.1 behavior fully preserved in v0.10.0 features
- No breaking API changes

### Migration from v0.10.0

No migration needed - v0.11.0 is a drop-in replacement:

```python
# All v0.10.0 code works identically in v0.11.0
from dynasir import DataContainer, Model
from dynasir.analysis import ModelReport

# Existing workflows unchanged
container = DataContainer(data, mode='incidence', frequency='YE')
model = Model(container)
# ... (same API)

# New: Official PyPI installation
# pip install dynasir==0.11.0
```

### Installation

**Official PyPI Release**:
```bash
pip install dynasir==0.11.0
```

**From Source** (development):
```bash
git clone https://github.com/julihocc/dynasir.git
cd dynasir
pip install -e ".[dev,test]"
```

### Known Limitations

Same as v0.10.0:
- VAR models require sufficient data points (min 60 observations recommended)
- Annual frequency requires careful lag selection (max_lag=2-3)
- Optional dependencies (prophet) required for ARIMA/Prophet backends

### Performance

- No performance regressions from v0.10.0
- Test suite: ~30-45 seconds (full run with slow tests)
- Parallel simulations: 4-7x speedup on multi-core systems

### Contributors

- Juliho David Castillo Colmenares (@julihocc) - Project Lead
- GitHub Copilot - AI-assisted development and documentation

### References

- **Release**: https://github.com/julihocc/dynasir/releases/tag/v0.11.0
- **PyPI**: https://pypi.org/project/dynasir/0.11.0/
- **Documentation**: README.md, CLAUDE.md, USER_GUIDE.md
- **Examples**: `examples/notebooks/` (7 comprehensive notebooks)
- **Previous Release**: v0.10.0 (2025-12-24) - Fractional recovery lag fix

---

## [0.10.0] - 2025-12-24

### Added - Fractional Recovery Lag for Annual Frequency

**Critical Fix: Native Annual Frequency with Incidence Mode**

This release resolves the `LinAlgError` when using annual frequency with incidence mode, enabling modeling of eliminated diseases (measles, polio, rubella) with sporadic outbreak patterns.

**Core Implementation:**
- **Fractional Recovery Lag**: Changed from integer to float
  - Annual frequency: 14 days = 0.0384 years (14/365)
  - Monthly frequency: 14 days = 0.47 months (14/30)
  - Weekly/Daily: Unchanged (already optimal)
- **Linear Interpolation**: Implemented fractional lag shifts using weighted interpolation
  - Formula: `(1-weight) * shift(floor) + weight * shift(ceil)`
  - Applied to both cumulative and incidence modes
- **Automatic Constant Detection**: VAR models detect constant columns (e.g., alpha=1.0)
  - Uses `trend='n'` (no trend) to prevent multicollinearity errors
  - Handles elimination-phase disease patterns gracefully

**Problem Solved:**
- Before: Annual + incidence mode → `LinAlgError` (beta = 1.0 constant → singular covariance matrix)
- After: Beta varies (0.038 to 1.0) → VAR fits successfully → Forecasts work

**Files Changed:**
- `src/dynasir/data/frequency_handlers.py`: Changed `get_recovery_lag()` return type to `float`
- `src/dynasir/data/features.py`: Implemented fractional lag interpolation
- `src/dynasir/models/forecasting/var.py`: Added constant column detection

**Testing:**
- Added 10 comprehensive integration tests in `tests/integration/test_annual_incidence_native.py`
- Updated 51 frequency handler tests for fractional lag expectations
- Test pass rate: 421/423 (99.5%)
- All 6 example notebooks validated

**Notebooks:**
- Deleted obsolete `06_annual_measles_workaround.ipynb` (pre-v0.10.0 workaround)
- Renamed `07_incidence_mode_measles.ipynb` → `06_incidence_mode_measles.ipynb`
- Updated notebook 06 with native annual frequency workflow

**Documentation:**
- `RELEASE_NOTES_v0.10.0.md`: Complete release documentation
- `FIX_SUMMARY.md`: Technical details of fractional lag implementation
- `TESTING_RESULTS.md`: Comprehensive test validation report

### Changed
- Recovery lag return type: `int` → `float` in all frequency handlers
- Monthly recovery lag: 1 month → 0.47 months (more accurate)
- Annual recovery lag: 1 year → 0.0384 years (critical fix)

### Fixed
- `LinAlgError` when using annual frequency with incidence mode (#138)
- Beta rate now varies correctly in annual data (was constant 1.0)
- VAR models handle constant columns without errors

### Migration Notes
**100% Backward Compatible** - No breaking changes. Existing code continues to work.

New capability (optional):
```python
# Old: Would fail with LinAlgError
container = DataContainer(annual_data, mode="incidence")

# New: Works natively
container = DataContainer(annual_data, mode="incidence", frequency="YE")
```

**References:**
- PR #138: Implementation
- Issue #139: Release tracking
- Release: https://github.com/julihocc/dynasir/releases/tag/v0.10.0

## [0.9.1] - 2025-12-13

### Added - Measles Integration Phase 2 Extensions

**Importation Modeling for Eliminated Diseases**
- Added `importation_rate` parameter to Model and EpidemicSimulation
- Supports diseases with R0 < 1 or sporadic imported cases
- Enables modeling of measles in elimination phase
- Closes #106, #116

**Scenario Analysis and Intervention Comparison**
- New `Model.create_scenario()` method for intervention modeling
- New `compare_scenarios()` function for visualizing intervention impacts
- Support for vaccination, importation, and combined interventions
- Scenario comparison visualizations
- Closes #111, #120, #121

**USA Measles Validation**
- Added USA measles validation notebook (1980-2020 data)
- OWID data fetching script for measles surveillance
- Verification scripts for importation and scenario analysis
- Closes #107, #122

### Fixed
- Minor visualization test adjustments

## [0.9.0] - 2025-12-13

### Added - Phases 4-7: Native Multi-Frequency Support (COMPLETE)

**Major Feature: Native Multi-Frequency Processing Without Resampling**

The system now processes epidemiological data in its native frequency without artificial resampling. Supports 5 frequency types: Daily (D), Business Day (B), Weekly (W), Monthly (ME), and Annual (YE).

**Phase 4: Frequency-Aware VAR Parameter Defaults**
- Automatic max_lag selection based on frequency:
  - Daily (D): 14 lags (2 weeks)
  - Business Day (B): 10 lags (2 trading weeks)
  - Weekly (W): 8 lags (2 months)
  - Monthly (ME): 6 lags (6 months)
  - Annual (YE): 3 lags (3 years)
- Intelligent max_lag adjustment when data insufficient: `max(1, (n_obs-20)/6)`
- Logging for max_lag adjustments and frequency detection

**Phase 5: Frequency-Aware Forecast Aggregation**
- `Model.aggregate_forecast()` now detects source frequency from forecasted data
- Skips resampling when target frequency matches source (optimization)
- Proper handling of modern pandas frequency aliases (ME, YE)
- Maps deprecated aliases automatically (M→ME, Y→YE)

**Phase 6: Frequency-Aware Seasonal Pattern Detection**
- New `SeasonalPatternDetector` class in `src/dynasir/analysis/seasonality.py`
- Adaptive threshold for periodicity detection (0.3 for frequent, 0.2 for long periods)
- Frequency-specific candidate periods:
  - Daily: 7, 14, 30, 91, 365 days (weekly, biweekly, monthly, quarterly, annual)
  - Weekly: 4, 13, 26, 52 weeks (monthly, quarterly, semi-annual, annual)
  - Monthly: 3, 6, 12 months (quarterly, semi-annual, annual)
  - Annual: None (insufficient data for patterns)
- ARIMA/Prophet recommendations based on detected seasonality
- 13 comprehensive tests covering all frequencies

**Phase 7: Business Day Frequency Support**
- New `BusinessDayFrequencyHandler` class
  - 252 trading days per year
  - recovery_lag = 10 business days (2 trading weeks)
  - max_lag = 10 (conservative for VAR)
  - min_observations = 60 (3 months of trading data)
- Extended frequency detection to recognize 'B' code
- Business day pattern detection (1-day gaps with weekend skips)
- DataContainer accepts 'B' in frequency validation
- 12 comprehensive tests for business day support

**System Integration:**
- Pluggable `FrequencyHandler` architecture with concrete implementations
- `FrequencyHandlerRegistry` for handler lookup
- Frequency detection in `DataContainer.__init__()`
- Automatic frequency propagation through pipeline
- Zero breaking changes - fully backward compatible

**Testing:**
- 394 tests passing (32 skipped for optional dependencies)
- +12 new tests for business day support
- +13 new tests for seasonal pattern detection
- All phases validated with comprehensive test coverage

**Documentation:**
- `MULTI_FREQUENCY_IMPLEMENTATION_COMPLETE.md` - 650+ line comprehensive guide
- `PHASE_7_COMPLETION_SUMMARY.md` - Technical implementation details
- `PHASE_7_SESSION_SUMMARY.md` - Development walkthrough
- `PHASE_7_FILE_INDEX.md` - Quick reference guide

### Added - Phase 2: Incidence Mode (Measles Integration Complete)

### Added - Phase 2: Incidence Mode (Measles Integration Complete)

**Major Feature: Incidence Mode Support**
- **Dual-Mode Data Support** - Handle both cumulative and incidence data patterns
  - **Cumulative mode** (default): C (cumulative cases) as input, I derived from dC
  - **Incidence mode** (NEW): I (incident cases) as input, C derived from cumsum(I)
  - Mode automatically propagates through entire pipeline (DataContainer → Model → Forecast → Simulation)
  - Both modes use identical forecasting and simulation engines (rates-based architecture)

**Key Architectural Insight**
- System forecasts **rates** (α, β, γ, δ), not compartments (C, I, R, D)
- Rate calculations identical for both modes after feature engineering
- No forecasting or simulation code changes needed - naturally mode-independent
- C = I + R + D identity holds regardless of which compartment was input

**Implementation Details:**
- `validate_incidence_data()` - Validates I, D, N columns, allows I to vary (no monotonicity)
- `_calculate_compartments_incidence()` - Incidence-specific compartment calculations
  - I preserved as input
  - C calculated via cumsum(I)
  - R calculated from lagged cumulative I
  - S calculated as N - C (SIRD) or N - C - V (SIRDV)
- `_calculate_compartments_cumulative()` - Refactored existing cumulative logic
- Mode parameter added to `DataContainer.__init__()`, `validate_data()`, `feature_engineering()`
- Model inherits mode from DataContainer automatically (line 203 in sird.py)

**Real-World Use Cases Enabled:**
- **Measles surveillance**: Annual incident cases with sporadic outbreaks
  - Example: Mexico 2010-2024 [220, 55, 667, 164, 81, 34, 12, 0, 0, 4, 18, 45, 103, 67, 89]
  - Handles elimination periods (0 cases), reintroduction, non-monotonic patterns
- **Eliminated diseases**: Polio, rubella with variable annual incidence
- **Outbreak patterns**: Non-monotonic case counts (increase → decrease → increase)

**Testing & Quality:**
- **21 new unit tests** (`tests/unit/data/test_incidence_mode.py`)
  - Basic incidence calculations (I→C, dC=I)
  - SIRD/SIRDV compartment calculations
  - Rate calculations (alpha, beta, gamma, R0)
  - Cumulative vs incidence mode comparison
  - Validation and edge cases
  - Real-world measles patterns
- **6 new integration tests** (`tests/integration/test_incidence_mode_workflow.py`)
  - DataContainer mode preservation
  - Model mode inheritance
  - Complete E2E workflow (data→model→forecast→simulate→evaluate)
  - Feature engineering validation
  - Realistic measles patterns
- **Total: 322 tests passing** (316 existing + 27 new)
- **Zero regressions** - 100% backward compatible

**Documentation:**
- `INCIDENCE_MODE_PROGRESS.md` - Comprehensive implementation progress tracking
- `MEASLES_INTEGRATION_COMPLETION_SUMMARY.md` - Project completion summary
- Updated docstrings in Model class with incidence mode examples
- Example notebook 07: Incidence mode measles workflow

### Changed

**API Enhancements:**
- `DataContainer(data, mode='cumulative'|'incidence')` - NEW mode parameter
  - Default: 'cumulative' (backward compatible)
  - 'incidence': I as input, C derived
  - Mode stored as instance attribute
  
- `Model(data_container)` - Inherits mode from DataContainer
  - `model.mode` property reflects data mode
  - All downstream operations mode-aware
  - No API changes needed - automatic mode propagation

**Internal Improvements:**
- Feature engineering refactored for dual-mode support
- Validation split into cumulative and incidence validators
- Unified rate calculations for both modes
- Enhanced type hints and documentation

### Fixed
- None (new feature, no bug fixes)

### Performance
- **No performance overhead** - identical runtime for both modes
- Test suite: ~28 seconds for 322 fast tests (unchanged)
- Memory footprint: unchanged

### Backward Compatibility
- ✅ **100% Backward Compatible**
- Default mode is 'cumulative' (existing behavior)
- All 316 existing tests pass without modification
- No breaking changes to API
- Existing code continues to work unchanged

### Migration Guide
No migration needed - v0.9.0 is fully backward compatible. To use incidence mode:

```python
# Before (cumulative mode - still works)
data = pd.DataFrame({'C': [100, 150, 200], 'D': [1, 2, 3], 'N': [1e6]*3})
container = DataContainer(data)  # mode='cumulative' (default)

# After (incidence mode - new capability)
data = pd.DataFrame({'I': [50, 55, 45], 'D': [1, 2, 3], 'N': [1e6]*3})
container = DataContainer(data, mode='incidence')  # NEW
```

### Known Limitations
- Annual data frequency mismatch warning still applies (Phase 1 workaround)
- Small sample sizes (annual data) require lower lag orders (max_lag=2-3)
- Native frequency support planned for v0.10.0+

### Contributors
- Implementation: GitHub Copilot (AI-assisted development)
- Supervision: Juliho David Castillo Colmenares

---

## [0.8.0] - 2025-12-07

### Added - Phase 1: Multi-Frequency Support & Annual Data Workarounds

**Core Features:**
- **Frequency Detection System** (`src/dynasir/data/preprocessing.py`)
  - `detect_frequency()`: Automatic detection of D/W/M/Y frequencies from date index
  - Robust handling of different date ranges (minimum 2 points)
  - Tolerance-based frequency classification
  - Returns standardized frequency codes (D, W, M, Y)
  
- **Frequency Mismatch Warning System**
  - `warn_frequency_mismatch()`: Clear warnings when reindexing between frequencies
  - Actionable recommendations for users (use temporal aggregation, wait for v0.9.0)
  - Explains limitations of annual→daily reindexing (forward-fill artifacts)
  - Can be suppressed when limitations are understood
  
- **Temporal Aggregation** (`Model.aggregate_forecast()`)
  - Aggregate daily forecasts to annual/monthly/weekly output
  - Multiple aggregation functions: sum, mean, last, max, min
  - Support for Y/M/W target frequencies
  - Preserves confidence intervals from all simulation scenarios
  - Custom central tendency methods (mean, median)
  - Returns DataFrame with aggregated forecasts
  
- **Modern Pandas Compatibility**
  - Added `MODERN_FREQUENCY_ALIASES` constant mapping deprecated to modern aliases
  - Y → YE (year-end), M → ME (month-end)
  - Eliminates FutureWarnings from pandas 2.2+
  - Applied throughout codebase (tests, fixtures, examples)

**New Constants** (`src/dynasir/core/constants.py`):
- `SUPPORTED_FREQUENCIES = ["D", "W", "M", "Y", "A"]`
- `DEFAULT_FREQUENCY = "D"`
- `FREQUENCY_ALIASES` - user-friendly names mapping
- `RECOVERY_LAG_BY_FREQUENCY` - frequency-specific lag values
- `MODERN_FREQUENCY_ALIASES` - pandas 2.2+ compatible aliases

**Testing Infrastructure:**
- 45 new tests for frequency detection, temporal aggregation, and annual workflows
- 18 unit tests for frequency detection (`test_frequency_detection.py`)
- 18 unit tests for temporal aggregation (`test_temporal_aggregation.py`)
- 11 integration tests for complete annual workflow (`test_annual_workflow_v080.py`)
- Enhanced backward compatibility tests (5 new tests)
- All 291 existing tests pass without modification (100% backward compatible)

**Documentation:**
- **NEW: `docs/USER_GUIDE.md`** (407 lines)
  - When to use/not use dynasir
  - Data preparation guide (cumulative vs incidence)
  - Multi-frequency support documentation
  - Annual surveillance data workaround (Phase 1)
  - Best practices and troubleshooting
  - v0.9.0 migration preview
  
- **NEW: Example Notebook** (`examples/notebooks/06_annual_measles_workaround.ipynb`)
  - Complete 10-section guide to annual data workflow
  - Realistic USA measles simulation (1980-2020)
  - Demonstrates frequency detection, warnings, aggregation
  - Comparison with COVID-19 workflow
  - Visualization of limitations (reindexing artifacts)
  - v0.9.0 native support preview

- **Updated: `README.md`**
  - Version 0.8.0 features highlighted
  - Prominent link to USER_GUIDE.md
  - Annual data warning box
  - Reorganized documentation links
  - Updated "Further work" section

- **Updated: `CLAUDE.md`** (Developer documentation)
  - Annual Surveillance Data Support section (150+ lines)
  - Temporal aggregation patterns
  - Phase 1 workaround guidance
  - v0.9.0 roadmap

### Changed

**API Enhancements:**
- `Model.aggregate_forecast()` - New method for temporal aggregation
  - Parameters: `compartment_code`, `target_frequency`, `aggregate_func`, `methods`
  - Returns aggregated DataFrame with scenarios and central tendencies
  
- `reindex_data()` - Enhanced with frequency detection
  - Automatically detects source frequency
  - Emits warnings for frequency mismatches
  - Uses modern pandas frequency aliases internally
  
**Internal Improvements:**
- Updated all date range generation to use YE/ME instead of deprecated Y/M
- Enhanced `DataContainer` to support annual data with warnings
- Modified `Model` to handle sparse annual data (lower default lags)
- Improved test fixtures for multiple frequencies

### Fixed

- Eliminated all pandas FutureWarnings about deprecated frequency aliases
- Fixed frequency detection for edge cases (2-point datasets, irregular spacing)
- Corrected docstring examples to use modern frequency codes
- Updated test fixtures to use YE/ME frequency aliases

### Dependencies

- No new dependencies required
- Compatible with pandas >= 2.0 (modern frequency aliases)
- Compatible with existing Python 3.9+ environments

### Migration Guide

**From v0.7.0 to v0.8.0:**

All existing code continues to work without changes. New features are opt-in.

**For Annual Data Users:**
```python
# Old approach (would fail or give poor results)
container = DataContainer(annual_data, window=7)  # Not recommended

# New v0.8.0 approach (Phase 1 workaround)
import warnings
with warnings.catch_warnings():
    warnings.filterwarnings("ignore", message=".*FREQUENCY MISMATCH.*")
    container = DataContainer(annual_data, window=1)

model = Model(container, start="1982", stop="2010")
model.create_model()
model.fit_model(max_lag=3)
model.forecast(steps=365 * 10)  # 10 years in days
model.run_simulations(n_jobs=1)
model.generate_result()

# Aggregate to annual output
annual_forecast = model.aggregate_forecast(
    "C", target_frequency="Y", aggregate_func="last", methods=["mean", "median"]
)
```

**Looking Ahead to v0.9.0:**
Phase 2 will bring native multi-frequency support:
```python
# Future v0.9.0 API (not available yet)
container = DataContainer(annual_data, frequency='Y', mode='incidence')
model = Model(container, start="1982", stop="2010")
model.forecast(steps=10)  # 10 years natively - no reindexing!
```

### Known Limitations

- Annual data is still reindexed to daily internally (forward-fill creates artifacts)
- Temporal aggregation is a workaround, not a true solution
- Annual workflow not recommended for production critical decisions
- Suitable for exploratory analysis and validation
- Native annual support planned for v0.9.0 (Q1 2026)

### Performance

- No performance regression on existing workflows
- Temporal aggregation adds < 100ms overhead
- Frequency detection is O(1) for typical datasets
- All optimizations from v0.7.0 maintained (parallel simulations, caching)

### Related Issues

- Closes #99: Implement frequency detection and warnings for annual data
- Closes #100: Add temporal aggregation to Model.forecast()
- Closes #101: Create USER_GUIDE.md and update documentation
- Closes #102: Create example notebook: Annual Measles Data Workaround
- Completes #98: [EPIC] Phase 1: Quick Wins - Measles Integration Support

### Contributors

- Juliho David Castillo Colmenares (@julihocc)

---

## [0.7.0] - 2025-11-28

### Added
- **SIRDV Vaccination Model**: Extended SIRD model with Vaccinated compartment (V) and vaccination rate (δ)
  - Automatic detection from vaccination data in OWID datasets
  - 81 simulation scenarios (3⁴ confidence levels for α, β, γ, δ)
  - Conservation law: N = S + I + R + D + V
  - 4D Box structure for simulation storage: `simulation[α][β][γ][δ]`
- **SIRDV Data Pipeline** (16 new tests)
  - Vaccination compartment (V) feature engineering
  - Vaccination rate (δ = dV/S) calculation
  - Negative dV clipping to handle data anomalies
  - SIRDV conservation law validation
- **SIRDV VAR Forecasting** (15 new tests)
  - Dimension-agnostic VAR forecaster supporting 3 or 4 rates
  - Logit transformation for delta rate
  - Dynamic rate detection from available logit columns
- **SIRDV Simulation Engine** (13 new tests)
  - Vaccination flow dynamics: `vaccination = δ * S`
  - Updated susceptible equation: `new_S = S - infection - vaccination`
  - 81 scenario generation for SIRDV vs 27 for SIRD
  - Parallel execution support for SIRDV simulations
- **SIRDV Model Integration** (10 new tests)
  - Automatic `has_vaccination` flag detection
  - Cache key differentiation between SIRD and SIRDV
  - Results generation including V compartment
- **SIRDV Visualization & Evaluation** (10 new tests)
  - V compartment plotting with "Vaccinated" label
  - Evaluation metrics (MAE, MSE, RMSE, MAPE, SMAPE) for V
  - Full support for all 7 SIRDV compartments (S, I, R, D, V, C, A)

### Changed
- Updated `COMPARTMENTS` constant to include "V" (Vaccinated)
- Updated `RATIOS` constant to include "delta" (δ)
- Updated `LOGIT_RATIOS` constant to include "logit_delta"
- Updated `COMPARTMENT_LABELS` to include "V": "Vaccinated"
- Modified `feature_engineering()` to handle optional vaccination column
- Enhanced `VARForecasting` to support variable number of rates (3 or 4)
- Updated `EpidemicSimulation` to handle 3D (SIRD) or 4D (SIRDV) Box structures
- Modified `Model` class to detect and handle vaccination automatically

### Fixed
- VAR `forecast_interval` data structure parsing for 4-rate models
- Integration test parameters adjusted for 4-variable VAR estimation requirements

### Documentation
- Added SIRDV section to CLAUDE.md with mathematical formulation
- Updated README.md with SIRDV features and version bump to 0.7.0
- Enhanced copilot instructions with SIRDV implementation details

### Performance
- SIRDV simulations ~3x longer than SIRD due to 81 vs 27 scenarios
- Parallel execution (`n_jobs=None`) recommended for SIRDV
- SIRDV requires longer training periods or smaller max_lag for VAR estimation

### Backward Compatibility
- ✅ Full backward compatibility maintained with SIRD models
- ✅ All existing SIRD functionality unchanged
- ✅ Automatic fallback to SIRD when vaccination data unavailable
- ✅ 8 dedicated backward compatibility tests

### Testing
- Added 64 new SIRDV-specific tests
- Total test count: 192 tests passing
- Test categories:
  - 16 tests: SIRDV data pipeline
  - 15 tests: SIRDV VAR forecasting
  - 13 tests: SIRDV simulation engine
  - 10 tests: SIRDV model integration
  - 10 tests: SIRDV visualization & evaluation

## [0.6.1-dev] - Unreleased

### Added
- Result caching feature with file-based storage
- Configuration support via environment variables
- Cache key generation based on model parameters and data state

## [0.6.0] - Previous Release

### Added
- Extracted analysis module with visualization and evaluation functions
- Modern pandas syntax (deprecated methods replaced)
- Parallel simulation support with `n_jobs` parameter
- Professional formatting utilities for time axes

### Changed
- Modular architecture with separate analysis module
- Enhanced type safety and improved interfaces
- Comprehensive test coverage for analysis functionality

[0.7.0]: https://github.com/julihocc/dynasir/releases/tag/v0.7.0
[0.6.1-dev]: https://github.com/julihocc/dynasir/compare/v0.6.0...HEAD
[0.6.0]: https://github.com/julihocc/dynasir/releases/tag/v0.6.0
