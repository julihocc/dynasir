# Constrained Forecasting and Predictive Intervals

`ConstrainedSIRDModel` and `dynasir.analysis.intervals` (planned for v1.1.0)
provide the forecasting configuration evaluated in the DynaSIR manuscript. The
code was prototyped and validated in the manuscript companion code
(`julihocc/dynasir-companion-code`) and backported here. On the manuscript's
global benchmark the library reproduces the companion forecasts bit for bit.
The library counts the recovery warm-up on the smoothed rows (see Stage 1
below); the companion code counts it on the raw rows, so with a smoothing
window `w > 1` the two can differ when the series has infections in its
first periods.

`Model` keeps its 1.0.0 behaviour. The new classes and functions are additive.

## What Changes Compared with `Model`

| | `Model` (1.0.0) | `ConstrainedSIRDModel` |
| --- | --- | --- |
| Removal rates | `logit(beta)` and `logit(gamma)` forecast separately; `beta + gamma` can exceed 1 | stick-breaking map; `beta + gamma < 1` for every forecast |
| Infection rate | `logit(alpha)` (cumulative data) | `log(alpha)` |
| Unobserved rates | carried forward, then filled with 0 and clipped | left missing; carried forward over at most `L` periods |
| Forward recursion | unguarded | non-negative compartments, conserved population |
| Uncertainty | 27 combinations of lower, point and upper rate levels | Monte Carlo paths with Gaussian innovations of the latent VAR |
| Data | cumulative or incidence, SIRD or SIRDV | cumulative `C`, `D`, `N`; SIRD; whole-number recovery lag |

## Definitions

Let `C(t)`, `D(t)` and `N(t)` be cumulative cases, cumulative deaths and the
population after smoothing with `preprocess_data`, and let `L` be the recovery
lag in periods.

**Stage 1 (reconstruction).**

- `R+(t) = max(C(t - L) - D(t), 0)` and `I_raw(t) = C(t) - R+(t) - D(t)`.
- `I(t) = I_raw(t)` if `I_raw(t) > 1e-9 max(|C(t)|, 1)`, otherwise `0`; where
  `I(t) = 0`, `R(t) = max(C(t) - D(t), 0)`, otherwise `R(t) = R+(t)`.
- `S(t) = N(t) - C(t)`.
- With forward differences `dX(t) = X(t + 1) - X(t)`:
  `alpha(t) = (S(t) + I(t)) dC(t) / (S(t) I(t))`, `beta(t) = dR(t) / I(t)` and
  `gamma(t) = dD(t) / I(t)`.
- A rate is missing where its denominator is not positive. On a cohort-exit
  row (`I(t) > 0` and `I(t + 1) = 0`) the reconstruction forces
  `beta(t) + gamma(t) >= 1`, so the removal rates of that row are missing too.
- The first `L` rows of the smoothed series are a recovery warm-up: `C(t - L)`
  is not observed there, so they are not used for fitting. Smoothing with a
  window `w > 1` drops the first `w` raw periods, so the warm-up is counted on
  the smoothed rows.

**Stick-breaking map.** `rho(t) = beta(t) + gamma(t)` and
`omega(t) = gamma(t) / rho(t)`. The model forecasts the latent vector
`y(t) = (log alpha(t), logit rho(t), logit omega(t))`. Any real latent values
map back to `beta = rho (1 - omega) > 0` and `gamma = rho omega > 0` with
`beta + gamma = rho < 1`.

**Stage 2 (latent process).**
`y(t) = c + A_1 y(t - 1) + ... + A_p y(t - p) + u(t)` with
`u(t) ~ N(0, Sigma_u)`. The lag order `p` is chosen by AIC up to
`min(max_lag, max(1, (n - 3) // k), (n - k - 1) // (k + 1))`, where `n` is the
number of fit rows and `k` the number of varying columns. The last term keeps
at least `k` residual degrees of freedom, so the innovation covariance can be
estimated; a fit frame with fewer than `2k + 2` rows raises `ValueError`.
Columns with a sample standard deviation
below `1e-6` are held at their last value; with one varying column the model
is a fixed-order autoregression (`var_path` reports which case applied).

**Forward recursion.** From the state at the origin `t_0`,
`n(t) = alpha(t) S(t) I(t) / (S(t) + I(t))`, `S(t + 1) = S(t) - n(t)`,
`I(t + 1) = I(t) + n(t) - (beta(t) + gamma(t)) I(t)`,
`R(t + 1) = R(t) + beta(t) I(t)` and `D(t + 1) = D(t) + gamma(t) I(t)`, with
the guards described in `dynasir.models.constrained.dynamics`.

**VAR Monte Carlo.** Each of the `M` paths draws one innovation per step from
`N(0, Sigma_u)`, maps the latent path to rates and integrates it. Incident new
cases and new deaths per period are the increments of `C = I + R + D` and `D`.
Before sampling, the zero-noise path is checked against the point forecast.
Parameter-estimation uncertainty and observation noise are not sampled.

## Example

```python
import numpy as np
from dynasir import ConstrainedSIRDModel

# raw: DataFrame with cumulative columns C, D, N on a daily DatetimeIndex
model = ConstrainedSIRDModel(
    raw, window=7, frequency="D", recovery_lag=14, max_lag=1, stop="2022-08-31"
).fit()
point = model.forecast(steps=14)          # rates, compartments, new_cases, new_deaths
paths = model.simulate(steps=14, n_paths=1000, seed=20261209)
bands = paths.quantiles("new_cases", levels=(0.025, 0.5, 0.975))
```

For weekly data use, for example, `frequency="W-SUN"`, `recovery_lag=2` and
`window=1`.

## Calibrating Intervals over Rolling Origins

The Monte Carlo band reflects only the innovation variance of the latent
process. `dynasir.analysis.intervals` calibrates it with past forecast errors
on the `log(1 + y)` scale:

```python
from dynasir.analysis import causal_calibration_mask, cqr_interval

# history: one row per earlier origin for a fixed horizon h, with the
# columns target_date, q025, q975 (model band) and y_obs (observed value)
mask = causal_calibration_mask(history["target_date"], origin)
lower, upper = cqr_interval(
    lower=q025_now,
    upper=q975_now,
    calib_lower=history.loc[mask, "q025"],
    calib_upper=history.loc[mask, "q975"],
    calib_obs=history.loc[mask, "y_obs"],
    alpha=0.05,
)
```

`split_conformal_interval` calibrates a point forecast instead,
`nest_central_intervals` makes intervals at several levels nested, and
`interval_score`, `weighted_interval_score` and `empirical_coverage` score
them.

## Limitations

- The conformal guarantee assumes that calibration and test scores are
  exchangeable. When the calibration period is calmer than the test period
  (for example before a new wave), calibrated intervals can cover less than
  the nominal level. Report the empirical coverage over held-out origins.
- At least `1/a - 1` calibration scores are needed for a finite interval at
  miscoverage level `a` (19 for 95% intervals); with fewer the interval is
  `[0, inf)`.
- The model needs an active epidemic at the origin: `fit()` raises
  `ValueError` when the reconstructed `I(t_0)` is zero.
- Vaccination (`V`), incidence-mode input and fractional recovery lags are
  not supported by `ConstrainedSIRDModel`; use `Model` for those. The
  window, recovery lag, maximum lag, horizon and number of paths must be
  whole numbers (a `ValueError` names the setting otherwise), and the data
  must have strictly increasing dates.
- Weekly data is smoothed over at most 3 weeks; `fit()` warns when a larger
  window is requested with an anchored weekly code such as `W-SUN`. Pass the
  anchored code that matches the dates (for example `W-MON` for Monday
  data): `fit()` raises `ValueError` when the origin is not on the
  frequency's anchor, because the forecast dates would skip a period.
- A row that is not a cohort exit can still have `beta + gamma >= 1` when
  the whole active pool is replaced within one period. Stage 1 clips such a
  row to `logit(rho) = logit(1 - 1e-10)`, about 23, as the companion code
  does. The manuscript's tuned fits have no such rows; some fits with a
  3-period window on the weekly India series do. Masking these rows like
  cohort exits would change those fits, so it is left for a later release.
