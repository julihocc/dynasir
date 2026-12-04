# CHANGELOG.md

Agent work and repository housekeeping, by date. Library changes for releases are in `docs/CHANGELOG.md`.

## 2026-12-04

- Fixed the two broken measles example notebooks so they run from `examples/` and from the repository root: `scenario_analysis_measles.ipynb` (invalid escapes in notebook JSON) and `validation_usa_measles.ipynb` (root-relative data path, non-numeric columns passed to `DataContainer`, wrong `visualize_results` call).
- Added the root agent documentation files `AGENTS.md`, `MEMORY.md`, `TODO.md` and `CHANGELOG.md`.
