# TODO.md

| Item | Status |
| --- | --- |
| Fix `examples/scenario_analysis_measles.ipynb` (invalid notebook JSON) | Done (2026-12-04), pending merge |
| Fix `examples/validation_usa_measles.ipynb` (data path and later cells) | Done (2026-12-04), pending merge |
| Rewrite `scripts/test_notebooks.py` (pull request #191) | In review |
| Make continuous integration run on the `dev` branch | Pending |
| Backport the manuscript's constrained forecaster and conformal intervals (paper issue #17, part 1) | Done (2026-12-12), pending review |
| Decide whether the companion code adopts the smoothed-row warm-up and reruns the panel (Japan, United States and world change at window 2) | Decided (2026-12-13): adopt and rerun; companion branch `fix/warmup-smoothed-rows` |
| Mask non-exit saturation rows (`beta + gamma >= 1`) in Stage 1 like cohort exits (agy finding 6) | Pending: changes some weekly India fits with window 3, so it needs the companion and the manuscript to follow |
| Release v1.1.0 (version bump, tag, GitHub release) and archive it on Zenodo (paper issue #17, part 2) | Pending: needs the author's approval and the merged backport |
| Switch the companion code to import the backported functions from `dynasir` instead of its own prototypes | Pending: after the v1.1.0 release |
| Support vaccination, incidence input or fractional recovery lags in `ConstrainedSIRDModel` | Out of scope of the backport; `Model` covers them |

