# Issue #1178 — status

- [ ] Done

## What's done

- `benchmark compare (ubuntu / uv)` now runs in
  `.github/workflows/ci-scheduled.yml` (Mondays 03:00 UTC and
  **Actions → CI (scheduled) → Run workflow**).
- The step is the previous one: `uv` on `ubuntu-latest`,
  `pytest benchmarks/ --benchmark-only`, then
  `benchmarks/check_baseline.py` against
  `benchmarks/baselines/v1x_ubuntu_py313.json`. Defaults stay warn +20% and
  fail +100%. No `--fail-tolerance` flag. The five-round v8 load from #1267
  is unchanged.
- `.github/workflows/benchmarks.yml` no longer runs on pull requests or
  pushes. Manual dispatch still captures a baseline artifact.
- Docs: `benchmarks/README.md`, `ci-tiers.md`, `dev_various.md`, and the
  merge-gate note in `this-project.md`.

## Current state

The comparison is the same ruler on a later schedule. A +100% slowdown fails
the scheduled workflow. It does not fail a pull request. `master` branch
protection still requires only `essential (linux / uv)`. The Benchmarks
workflow was not a required check; it did mark pull requests red when the
compare failed.

Local checks (Python 3.13, mdbtools installed):

- `uv run pytest tests/test_check_baseline.py -q`: 4 passed.
- `uv run pytest benchmarks/ --benchmark-only -q`: 5 passed. The v8 load
  still reports 5 rounds.
- `check_baseline.py` against `benchmarks/baselines/v1x_ubuntu_py313.json`
  exited 0 (no slowdown beyond +20% on this machine). That local pass is
  not the CI ruler.

Not fully resolved until the pull request merges.

## Remaining

- Merge the pull request. Do not merge from this agent.

## Decisions

- #1267 is not a reason to close #1178. Five rounds changed how the v8 mean
  is estimated. The compare job was still on pull requests.
- Do not run the compare under conda or pip. That environment is not the
  committed ubuntu/`uv` baseline, so it would fail or pass for the wrong
  reason.
