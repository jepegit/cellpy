# cellpy performance benchmarks (Stage 0.9 / issue #436)

Opt-in `pytest-benchmark` suite measuring v1.x wall time on committed golden cells.
A default `uv run pytest` collects these functions (there is no `testpaths`
limit). That run does not apply the baseline gate. The scheduled GitHub Actions
workflow compares results against a committed baseline captured on
**ubuntu-latest**.

## Metrics

| Benchmark | What it measures |
| --- | --- |
| `test_benchmark_single_cell_pipeline` | `from_raw` → `make_step_table` → `make_summary` (canonical Arbin `.res`) |
| `test_benchmark_batch_summary_collection` | `concat_summaries` on 20 cells (same data path as `BatchSummaryCollector`) |
| `test_benchmark_v8_cellpy_file_load` | `cellpy.get()` on the v8 cellpy-file oracle |
| `test_benchmark_get_cap_all_cycles` | `get_cap(cycle=None)` on a pre-built cell |
| `test_benchmark_peak_rss_kib` | Peak RSS via `resource.getrusage` (Linux only; informational, not compare-gated) |

**Deferred:** v9 cellpy-file load — add when the v9 format lands (release plan §4).

## Commands

From the repo root:

```bash
# Local timing (no regression gate)
uv run pytest benchmarks/ --benchmark-only

# Capture baseline on **GitHub Actions ubuntu-latest** (commit the JSON).
# Do **not** capture on local WSL/macOS/Windows — use the GHA capture job so the
# ruler matches the compare runner.
#
# Recommended: run the **Benchmarks** workflow via *workflow_dispatch* (capture job)
# and download the `v1x-baseline` artifact, or copy means from a green GHA log.
uv run pytest benchmarks/ --benchmark-only --benchmark-save=v1x \
  --benchmark-json=benchmarks/baselines/v1x_ubuntu_py313.json

# Regression gate — warn +20%%, fail +100%% (CI uses this)
uv run pytest benchmarks/ --benchmark-only --benchmark-json=/tmp/bench.json
uv run python benchmarks/check_baseline.py /tmp/bench.json benchmarks/baselines/v1x_ubuntu_py313.json
```

Baselines are **runner-class specific**. Do not compare a macOS/Windows capture against
Linux CI.

## CI

The compare gate runs in [`.github/workflows/ci-scheduled.yml`](../.github/workflows/ci-scheduled.yml)
(Mondays 03:00 UTC, and **Actions → CI (scheduled) → Run workflow**). It uses `uv` on
`ubuntu-latest`, the same runner the baseline was captured on. The conda and pip
jobs in that workflow do not time these tests. The job **warns** on slowdowns above
+20% and **fails** only above +100%; faster runs pass. `check_baseline.py` still
compares `stats.mean`, including the five-round v8 load (#1267).

It does not run on pull requests (#1178). A slowdown fails the scheduled workflow.
It does not fail the Tier-1 `essential` or Tier-2 `full` merge gates, and those
gates do not run this compare. That is later detection, not a wider fail band.

To refresh the committed baseline, trigger **Actions → Benchmarks → Run workflow**.
The `capture-baseline` job uploads `benchmarks/baselines/v1x_ubuntu_py313.json`.
Commit that JSON when a speedup should become the new ruler.

## Legacy

`tests/test_cellpy.py` contains an older `@pytest.mark.benchmark` on diagnostics load;
new work belongs here under `benchmarks/`.

## Ingest-engine equivalence (#1321)

`benchmarks/engine_equivalence.py` builds PEC exports with two ingest engines
(`config.reader.chunk_engine` values, or `whole` for the unchunked reader), each
in a fresh process, and compares `raw`, `steps` and `summary` of the two
`.cellpy` files column by column. It prints time and peak RSS per engine and
exits with status 1 on a difference. Use it on the real exports in
`cellpy/cellpy-pec-fixtures` (folders of `.csv.zip` are unzipped for you) before
changing or switching an engine:

```bash
uv run python benchmarks/engine_equivalence.py path/to/pec01 --engines whole polars
uv run python benchmarks/engine_equivalence.py --synthetic-mib 1024 --all-columns
```
