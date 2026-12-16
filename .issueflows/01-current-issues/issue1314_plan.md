# Issue #1314: faster / leaner raw ingest for large PEC exports — findings and plan

Status: research done on synthetic data, plan **waiting for approval** before
the refactor. Tooling (generator, spike, benchmark option) is in the first PR.

## Test data without committing it

`benchmarks/synthetic_pec.py` writes PEC exports of any size from the
committed `testdata/data/pec.csv` (~1 GiB in ~15 s). Cycle number, total time
and real time continue from copy to copy. Knobs: `--mib`/`--copies`,
`--files N` (continuation files of one test), `--cycle-length k` (merge `k`
cycles into one long cycle). `benchmarks/pec_csv_rss.py --repeat N` now uses
it. `tests/test_synthetic_pec.py` keeps it honest on small files.

## Measurements (cloud container: 4 cores, 15 GiB RAM, like odin)

Current path, `build_cellpy_file([f], chunk_rows=...)`:

| File | Workload | Wall | Peak RSS |
|---|---|---|---|
| 1 GiB, normal cycles (~5k rows) | `chunk_rows=50_000`, core | 62 s | 0.45 GiB |
| 4.1 GiB, normal cycles | `chunk_rows=50_000` | 239 s | 0.56 GiB |
| 4.1 GiB, normal cycles | `chunk_rows=50_000`, core | 202 s | 0.53 GiB |
| 4.1 GiB, normal cycles | `chunk_rows=200_000`, core | 138 s | 0.62 GiB |
| 1 GiB, long cycles (~1.5 M rows) | `chunk_rows=50_000`, core | 30 s | **2.0 GiB** |

Time split (cProfile, 1 GiB, `chunk_rows=50_000`, core, 62 s total):

- CSV parse with pandas: ~12 s, plus a second pandas pass (`_scan_whole_file`) ~4 s
- `Real Time` strptime in pandas: ~8 s
- pandas → polars → pandas conversions: ~11 s
- step/summary fold per chunk (`update_core_data`): ~15 s
- parquet writes (spool parts, then copy into the zip): ~13 s

Spike, csv → core-column parquet only (`benchmarks/pec_csv_sink_spike.py`):

| File | Method | Wall | Peak RSS |
|---|---|---|---|
| 1 GiB | polars `scan_csv` → `sink_parquet` | 1.2 s | 0.69 GiB |
| 4.1 GiB | polars `scan_csv` → `sink_parquet` | 5.0 s | 0.70 GiB |
| 4.1 GiB | same, `POLARS_MAX_THREADS=1` | 12.0 s | 0.38 GiB |
| 4.1 GiB | pyarrow `open_csv` → `ParquetWriter` | 28.7 s | 2.7 GiB |

What this says:

1. The parse can go from ~half the run time to almost nothing: polars'
   streaming sink is 20–40× faster than today's pandas chunks, with flat RSS
   that does not grow with file size. pyarrow's batch reader is slower and its
   RSS grows; drop it.
2. Peak RSS of the chunked path is set by the **longest cycle**, not by
   `chunk_rows` (chunks end on a cycle boundary). That matches the 2–4 GiB
   seen on odin for `Test22269.csv`; normal cycles stay at ~0.5 GiB.
3. After the parse, the remaining cost is the per-chunk step/summary fold and
   writing parquet twice. Those need the second phase below.
4. Caveat: the synthetic file repeats one 2-cycle test, so it compresses far
   better than a real export and has short, regular cycles. The odin numbers
   (19 GiB in > 2 h, i.e. ~6× slower per GiB than here) still need one real
   profile on a production file to confirm where that time goes.

## Proposed plan (two-phase ingest, PEC first)

Phase A — csv → canonical raw parquet (new, polars lazy):

- `scan_csv` with an explicit schema from the header (core columns plus any
  `passthrough_columns`), unit factors, `Real Time` parse, cycle 0 → 1 shift,
  renaming to cellpy raw columns, all in one lazy plan → `sink_parquet` into a
  temp folder. The whole-file facts the chunked read needs today (min cycle,
  max |capacity|, rows without cycle) come from one cheap lazy aggregation
  instead of a second pandas pass.
- Thread cap configurable (default: all cores; BatBase can set 1–2).

Phase B — steps and summary from that parquet:

- B1 (first, low risk): feed the existing fold with frames read from the
  parquet, cut at cycle ends, so step/summary code and parity tests stay as
  they are. Removes parse + conversion cost; keeps the long-cycle RSS limit.
- B2 (later, bigger): compute the step table with a polars `group_by` over
  step runs straight from the parquet (and the summary from steps), so no
  cycle has to be held as pandas. That removes the long-cycle limit, and
  probably belongs in cellpy-core. Decide after B1 is measured.

Phase C — write `raw.parquet` into the v9 zip straight from the Phase A
parquet (row groups copied), instead of pandas → arrow spool parts → copy.

Defaults: use the new path automatically for `pec_csv` above a size threshold
(e.g. 256 MiB), keep `chunk_rows` working as today, and document a GiB/min
and RSS envelope for operators.

Acceptance as in the issue: benchmark table, steps/summary parity tests
against today's whole-file and `chunk_rows` frames (synthetic files with
normal and long cycles), recommendation for defaults.

## Implemented (approved 2026-12-16: phases A + B1 + C)

- **A** `readers/instruments/pec_csv_spool.py`: `SpooledRead` (default
  `chunk_rows` reader, `config.reader.chunk_engine = "polars"`). polars
  `scan_csv` → `sink_parquet` of the selected columns as text, then one
  batch-wise pass for whole-file facts and pandas-equivalent dtypes. Chunks
  are typed/converted per batch and cut at cycle ends exactly as before.
  Files with rows without a cycle number fall back to the pandas reader
  (blank lines vs `,,,,` rows cannot be told apart after parsing). Local
  files are read in place (no temp copy). `chunk_engine = "pandas"` keeps
  the old path.
- **B1** `streaming._Parked`: before every chunk but the last, kept raw rows
  and steps of finished cycles are set aside, so `update_core_data` (which
  rebuilds the summary from everything in the cell) no longer costs more per
  chunk as the file goes on. Per-chunk fold on 4 GiB was 0.07 → 0.20 s from
  first to last chunk; now flat 0.07 s. The last chunk folds with all rows
  back, so the final summary is computed from the same inputs as before.
- **C** temporary raw parts are written lz4 without dictionary/statistics;
  the stored `raw.parquet` keeps zstd-3. A full "copy the phase-A parquet into
  the zip" is not possible as planned: the stored raw is harmonized, rebased
  and renumbered by the fold, not the csv columns.

| File | Workload | Before | After |
|---|---|---|---|
| 1 GiB | `chunk_rows=50_000`, core | 62 s, 0.45 GiB | 30 s, 0.8 GiB |
| 1 GiB | `chunk_rows=200_000`, core | – | 15 s, 0.8 GiB |
| 4.1 GiB | `chunk_rows=50_000`, all columns | 239 s, 0.56 GiB | 141 s, 1.4 GiB |
| 4.1 GiB | `chunk_rows=50_000`, core | 202 s, 0.53 GiB | 101 s, 0.96 GiB |
| 4.1 GiB | `chunk_rows=200_000`, core | 138 s, 0.62 GiB | 59 s, 0.9 GiB |
| 1 GiB, 1.5 M-row cycles | `chunk_rows=50_000`, core | 30 s, 2.0 GiB | 13 s, 2.35 GiB |

Remaining (follow-ups, not in this PR):

- B2: step table in polars straight from the spool, so long cycles do not
  set peak memory; and keep chunk frames in polars through the fold (the
  pandas ↔ polars conversions are now the largest cost, ~8 s/GiB).
- Default: switch on `chunk_rows` automatically for big `pec_csv` files.
- Profile one real production export (synthetic data is very regular).
