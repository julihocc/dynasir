# AGENTS.md

## Purpose

DynaSIR is a Python library for epidemiological forecasting that combines discrete SIRD/SIRDV models with time series forecasting of the transition rates. This file tells agents how the repository is organized and which rules to follow.

## Structure

- `src/dynasir/`: library source (data containers, models, forecasting backends, analysis and reporting).
- `tests/`: pytest suite.
- `examples/`: example notebooks and scripts; `examples/notebooks/` holds the numbered tutorial notebooks and `examples/data/` the datasets they read.
- `scripts/`: maintenance and verification scripts (for example `scripts/test_notebooks.py`).
- `docs/`: user and developer documentation; `docs/CHANGELOG.md` is the release changelog (Keep a Changelog format).
- `benchmarks/`: performance benchmarks.

## Rules for agents

- Work on the `dev` branch line; open pull requests into `dev` as drafts.
- Agent documentation files (`AGENTS.md`, `MEMORY.md`, `TODO.md`, `CHANGELOG.md`) live only at the repository root, not in each folder (decision of 2026-12-04).
- Record user-facing library changes in `docs/CHANGELOG.md` under `[Unreleased]`. Record agent work and repository housekeeping in the root `CHANGELOG.md`.
- Example notebooks must run from their own directory (the working directory Jupyter uses when a notebook is opened). Resolve data paths relative to the notebook, or try both the notebook directory and the repository root.
- Write in full words, without abbreviations, in documentation and commit messages.
