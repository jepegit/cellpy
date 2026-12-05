# Issue #1178 plan: move the benchmark compare onto the scheduled suite

## Goal

Stop the flaky benchmark compare from running on pull requests. Run the same
compare in the weekly scheduled workflow.

## Constraints

- Do not change warn (+20%) or fail (+100%) in `benchmarks/check_baseline.py`.
- Do not edit `benchmarks/baselines/v1x_ubuntu_py313.json`.
- Keep the compare on `ubuntu-latest` with `uv`. The conda and pip matrix is a
  different machine and would not match that baseline.
- Keep the five-round v8 load from #1267.
- Tier-1 `essential` and Tier-2 `full` in `ci.yml` stay the merge gates.
- Baseline capture stays a manual **Benchmarks** workflow dispatch.

## Approach

1. Add the existing compare steps as `benchmark-compare` in `ci-scheduled.yml`.
   Same pytest invocation, same `check_baseline.py` arguments, no
   `--fail-tolerance` override.
2. Remove `pull_request` and `push` from `benchmarks.yml`. Leave
   `workflow_dispatch` and the capture job.
3. Say in the docs that a slowdown now fails the Monday run, not the pull
   request. The fail band is unchanged.

## Out of scope

- Raising the fail tolerance or rebaselining.
- Timing the benchmarks inside the conda or pip jobs.
- Closing #1178 from this branch. The pull request stays open for review.
