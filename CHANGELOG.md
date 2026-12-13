# CHANGELOG.md

Agent work and repository housekeeping, by date. Library changes for releases are in `docs/CHANGELOG.md`.

## 2026-12-13

- Prepared release 1.1.0 (author approval 2026-12-13): version 1.1.0 in `pyproject.toml`, `dynasir.__version__` and the version test; `docs/CHANGELOG.md` moves `[Unreleased]` to `[1.1.0] - 2026-12-13` and records the archival 1.0.1 release; README version line; `black` formatting of five files that failed the CI check (no code change). CI installs Python 3.9 with `astral-sh/setup-uv` because `actions/setup-python` has no 3.9 build for the Ubuntu 26.04 runner image (the first run of the release pull request failed there). Merged `#191`, `#192` and `#193` into `dev` with merge commits.

- Applied 12 of the 14 findings of a review with Antigravity (`agy`, Orchestrator Neon) after reproducing each: the VAR lag bound keeps residual degrees of freedom, settings must be whole numbers, an origin off the frequency's anchor raises, an anchored weekly window above 3 warns, Stage 1 rejects unsorted dates and ignores extra columns, the interval tools reject missing values, invalid miscoverage levels and arrays of different lengths, the causal mask accepts time-zone-aware dates, and the transforms and recursion reject invalid inputs; 15 new tests. Finding 6 (saturation rows) is documented as a limitation; findings 9 and 11 did not reproduce.
- Parity with the companion code now holds on the panel too, against the companion branch that counts the warm-up on smoothed rows (see `MEMORY.md`).

## 2026-12-12

- Backported the manuscript's constrained forecaster (`ConstrainedSIRDModel`: stick-breaking removal rates with `beta + gamma < 1`, guarded Stage 1 and recursion, VAR Monte Carlo paths) and conformal interval tools (`dynasir.analysis.intervals`) from `julihocc/dynasir-companion-code`, with 33 tests and the user guide page `docs/user-guide/constrained-forecasting.md` (paper issue julihocc/dynasir-paper#17, part 1).
- Verified bit-for-bit parity with the companion code on the manuscript's datasets (see `MEMORY.md`).
- Counted the recovery warm-up on the smoothed rows, after a Gemini review, with a length check and two regression tests; parity with the companion code now holds on the global benchmark and on panel fits with window 1, not at window 2 (see `MEMORY.md`).

## 2026-12-04

- Fixed the two broken measles example notebooks so they run from `examples/` and from the repository root: `scenario_analysis_measles.ipynb` (invalid escapes in notebook JSON) and `validation_usa_measles.ipynb` (root-relative data path, non-numeric columns passed to `DataContainer`, wrong `visualize_results` call).
- Added the root agent documentation files `AGENTS.md`, `MEMORY.md`, `TODO.md` and `CHANGELOG.md`.
