# Issue #1178: flaky benchmark

Source: https://github.com/jepegit/cellpy/issues/1178

## Original issue text

The CI benchmark test seems to be flaky and too often fails. Put it in the full test suite that is run on schedule instead.

## Notes at capture (2026-12-05)

#1267 (merged) made `test_benchmark_v8_cellpy_file_load` use five rounds so one
slow `cellpy.get` no longer sets `stats.mean`. That did not move the compare
job. `.github/workflows/benchmarks.yml` still ran
`benchmarks/check_baseline.py` on pull requests and pushes that touch
`src/cellpy/**`, `benchmarks/**`, `pyproject.toml`, or `uv.lock`. Warn stays
+20% and fail stays +100%. The job was not a required status check on
`master` (only `essential (linux / uv)` is). A red Benchmarks workflow still
failed the pull request's checks.

The scheduled suite is `.github/workflows/ci-scheduled.yml` (Mondays 03:00 UTC
and manual dispatch). Its conda and pip matrix is not the ubuntu/`uv` ruler
the committed baseline was captured with.
