# Claude Code IPEDS Lookup Tool — v2 (Labor Market Layer)

This folder is **v2**. The canonical **v1** (student-demand-only) lives in the sibling folder
`../Claude Code IPEDS Lookup Tool/` — treat that as read-only reference. This folder is now
**v2-only**: the IPEDS completions engine plus the labor market layer. The standalone v1
CLI/Streamlit/launcher were removed from this folder during cleanup (2026-05-28); v1's app
still lives in its own folder.

**Status:** In service. Last large change: December 2026 refresh (accuracy fixes, routine
refresh tooling, five-tab layout, metro layer, peer sets, distance-ed and tuition, growth
categories, second majors, Word brief). Run the app via `Launch IPEDS Tool v2.command`
(Streamlit, port 8502) or `python3 src/main_v2.py` (command line). Live app on Hugging Face
Spaces; see `DEPLOYMENT.md`.

## Structure
- **Shared completions engine** — `src/loader.py`, `joiner.py`, `aggregator.py`,
  `reporter.py`, `resolver.py`. The labor and report layers import it. Edit with care.
- **Labor layer** — `src/core/` (CIP-SOC crosswalk), `src/labor/` (loaders, aggregator,
  occupations, metro, vintages).
- **Report layer** — `src/reports/` (orchestrator `combine.py`, `summary.py`, `categories.py`,
  `extras.py`, `selection.py`, `brief.py`, Excel `writer.py`, `labels.py`), `src/app_v2.py`
  (Streamlit), `src/main_v2.py` (command line).
- **Regression guard** — `src/main.py` + `tests/test_v1_regression.py` lock the completions
  engine's output against `tests/fixtures/v1_baseline.xlsx`. Run the test after any edit to a
  shared-engine module.

## Start here
`README.md` (how it works, how to refresh data), `DEPLOYMENT.md` (how to publish). Design
history is under `docs/`.

## Working rules learned the hard way
- **One vintage list.** Every release year shown to a user comes from `src/labor/vintages.py`,
  filled from the loaded files. Never type a release year in user-facing code;
  `tests/test_vintages.py` fails if you do.
- **Openings are summed, in whole jobs.** BLS thousands are converted once, in
  `src/labor/aggregator.py`. Do not multiply by 1000 anywhere else.
- **Each geography is weighted by its own employment.** When a program's occupations are
  blended, U.S. wage and growth use each occupation's U.S. employment; a state's wage (and
  California's projected growth) use the state's employment in each occupation. Owner's
  decision, 2 December 2026. `labor/aggregator.py` `_own_geography_weights`;
  `tests/test_aggregator.py` pins it.
- **No version or process language** ("v2", "Phase", "legacy") in the app, the workbook or the
  brief. `tests/test_clean_language.py` checks.
- **Tests:** `python3 scripts/run_tests.py`. Tests are plain scripts; pytest is not installed.
  Run them from a copy outside iCloud if a file read stalls.
- **The Mac is not the hosts.** This Mac runs Python 3.9 and an older Streamlit; both hosts
  build with Python 3.12 and the exact package versions in `tested-versions.txt`. The GitHub
  run (`.github/workflows/tests.yml`) tests those versions (pandas 3) and the newest pandas 2,
  and compares seven reports cell by cell (`scripts/report_fingerprint.py`). Wait for it to
  pass before uploading to either host. Do not widen a version range in `requirements.txt`
  without adding the new version to that run; `tests/test_deploy.py` checks pandas.
- **Never edit `tested-versions.txt` by hand.** It is the installed list from a passing
  GitHub run (README, "Running the tests", says how to refresh it).
- **No percentage on a tiny base.** "Change since" figures and the trend line are blank when
  the first year had fewer than `MIN_BASE_FOR_CHANGE` completions (`src/reports/summary.py`;
  the owner sets the cutoff). Use `change_since` for any new change figure; do not divide by hand.
- **Publishing:** `git push origin main`, then `python3 scripts/deploy_space.py`. Never
  `git push` to the Hugging Face remote.
- **`Claude outputs/`** holds working files and superseded data. It is gitignored; keep it so.

## Non-negotiables
- **Protect the completions engine.** After editing any shared-engine module, re-run
  `python3 tests/test_v1_regression.py` — output must match the baseline unless a change is
  explicitly intended and approved.
- **Source rigor.** Distinguish confirmed facts from inferences. Cite primary sources
  (BLS, NCES, Census). Flag analytical gaps explicitly. Document every methodology choice
  in code AND in report footers.
- **Vintage discipline.** OEWS / BLS Projections / EDD / Census have different base years;
  every report must disclose the mismatch (the Disclosure sheet and Notes tab do).
- **No web scraping or paid sources.** All data sources must be free and ToS-clean.

## User context
Strategic planning analyst at Azusa Pacific University. Executive-audience standard. Values
brevity, pushback on weak sourcing, plain language over engineering jargon, and explicit
acknowledgment of analytical limitations.
