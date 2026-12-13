# MEMORY.md

Context and decisions for agents working in this repository, with date and reason.

- 2026-12-04: Agent documentation files go only at the repository root, not in each folder. Reason: the user's decision, to avoid duplicated files across a code repository.
- 2026-12-04: Example notebooks are opened by Jupyter with their own folder as the working directory, so data paths must work from there. Reason: `examples/validation_usa_measles.ipynb` used a root-relative path and never loaded its data.
- 2026-12-04: Continuous integration does not run on pushes to `dev`. Reason: observed while working on pull request #191; tracked in `TODO.md`.
