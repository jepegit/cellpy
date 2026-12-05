# Issue #1266: v8 cellpy-file benchmark uses one timed round and flakes the CI baseline gate

Source: https://github.com/jepegit/cellpy/issues/1266

## Original issue text

## Problem / context

`benchmarks/test_performance.py::test_benchmark_v8_cellpy_file_load` times one `cellpy.get` of the committed v8 oracle:

```python
benchmark.pedantic(run, iterations=1, warmup_rounds=1)
```

`BenchmarkFixture.pedantic` defaults to `rounds=1`, so the reported mean is that single timed read. `benchmarks/check_baseline.py` compares `stats.mean` and fails when the slowdown is above +100% (ratio 2.0). One slow read on a shared GitHub-hosted runner is enough to fail the job.

Evidence from PR #1264, Benchmarks run https://github.com/jepegit/cellpy/actions/runs/47526384778 (same commit, two attempts):

- Attempt 1 failed: `test_benchmark_v8_cellpy_file_load` mean 0.159061 s vs baseline 0.072760 s (ratio 2.186). On that same run the other gated benchmarks were at or below their baselines (`single_cell_pipeline` 0.122 s vs 0.128 s, `batch_summary_collection` 0.039 s vs 0.049 s, `get_cap_all_cycles` 0.045 s vs 0.062 s).
- Attempt 2 passed: the same v8 load mean was 0.085683 s (ratio 1.18). No code change between the attempts.

`test_benchmark_peak_rss_kib` is not compared.

## Spec

- Time `test_benchmark_v8_cellpy_file_load` over several rounds (5). Keep `iterations=1` and the existing warmup round, so `stats.mean` stays the mean warm-load time that `check_baseline.py` already compares.
- Leave the other single-round benchmarks at one round. Batch summary and `get_cap` do not read a file inside the timed section. The single-cell pipeline does read a file, but the two attempts above stayed at 0.122 s and 0.157 s against a 0.128 s baseline (warn at +22%, not a +100% fail). Peak RSS is informational and is skipped by the checker.
- Do not replace `benchmarks/baselines/v1x_ubuntu_py313.json`. The compared quantity is still mean seconds per load. That file was captured on `ubuntu-latest`; a local refresh would not match the CI runner.

## Acceptance criteria

- [ ] `test_benchmark_v8_cellpy_file_load` calls `benchmark.pedantic(..., rounds=5, iterations=1, warmup_rounds=1)`.
- [ ] `check_baseline.py` still compares `stats.mean` and needs no change for this.
- [ ] The committed baseline JSON is unchanged.
- [ ] `uv run pytest benchmarks -q` passes.

## Out of scope

- Raising the +100% fail tolerance, or rebaselining on GitHub Actions.
- Adding rounds to the in-memory benchmarks or to the peak-RSS benchmark.
