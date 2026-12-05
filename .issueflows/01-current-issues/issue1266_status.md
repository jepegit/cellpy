# Issue #1266 — status

- [ ] Done

## What's done

- `test_benchmark_v8_cellpy_file_load` times five rounds
  (`benchmark.pedantic(..., rounds=5, iterations=1, warmup_rounds=1)`).
  The reported `stats.mean` is the mean of those warm loads.
- Other single-round benchmarks stay at one round. Batch summary and
  `get_cap` do not read a file in the timed section. The single-cell pipeline
  does, but the two attempts of run 47526384778 stayed at 0.122 s and 0.157 s
  against a 0.128 s baseline (warn, not a +100% fail). Peak RSS is not
  compared.
- `check_baseline.py` still compares `stats.mean` only. More rounds change
  how that mean is estimated, not the quantity. The committed
  `benchmarks/baselines/v1x_ubuntu_py313.json` is unchanged. It was captured
  on ubuntu-latest; a local refresh would not match the CI runner.

## Current state

Fix is on branch `1266-v8-benchmark-rounds`. Issue stays open until the PR
merges.

`uv run pytest benchmarks -q`: 5 passed. The v8 load reports 5 rounds
(local mean 0.065 s, stddev 0.003 s) against the committed 0.073 s baseline
(ratio about 0.89, inside the gate). The other benchmarks still report 1
round. `uv run pytest tests/test_check_baseline.py -q`: 4 passed.
`check_baseline.py` still reads `stats.mean`.

## Remaining

- Merge the PR. Do not merge from this agent.

## Decisions

- Only the v8 file load gets `rounds=5`. That was the benchmark that failed
  the +100% gate on one sample and passed on the retry of the same commit.
- No baseline refresh. Mean seconds per load is still the compared value.
