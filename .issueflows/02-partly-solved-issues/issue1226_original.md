# Issue #1226: Memory-safe multi-file loading/merging and incremental append of new raw files into v9 .cellpy

Source: https://github.com/jepegit/cellpy/issues/1226

## Original issue text

### Problem
Merging many raw files of a long-lived cell in `cellpy.get([f1, f2, ...])` currently loads every raw file into pandas in memory and calls `data = self._append(data, new_data)` inside a loop (`cellreader.py:1535-1585`), reallocating a growing copy of the full `raw` DataFrame on every file.

On a real 3-year commercial cell dataset (`LGV JP3_SK05A30027`, 90 PEC CSV exports, **4.07 GiB** total, **17.15M** raw rows, `pec_csv` keeping **100** columns):

| Workload | CSV size | Raw rows | `raw` DF | RSS after load | Peak RSS | Peak commit |
|---|---:|---:|---:|---:|---:|---:|
| 10-file merge | 49.2 MiB | 212,921 | — | 740 MiB | 1,078 MiB | 1,967 MiB |
| 25-file merge | 163.0 MiB | 704,225 | 575 MiB | 2,107 MiB | 3,516 MiB | 4,479 MiB |
| 90-file merge (extrapolated) | 4,167 MiB | 17.15M | ~15 GiB | ~50 GiB | ~85–90 GiB | — |
| Single largest file (`Test17868.csv`) | 361.8 MiB | 1.33M | 830 MiB | 3,324 MiB | 4,239 MiB | 6,186 MiB |
| 90 files one-by-one (freeing between files) | 4,167 MiB | 17.15M | <=837 MiB | <=3,324 MiB | 4,239 MiB | 6,186 MiB |

Even a 32 GiB workstation OOMs trying to merge all 90 files in memory, and any worker updating an existing merged `.cellpy` when a new raw file arrives currently has to reload every historical raw file from scratch.

### Goal
1. **Memory-safe multi-file loading & merging** so combining dozens/hundreds of raw files (both `continuation` and `campaign` modes) stays bounded to roughly one raw file's memory footprint instead of O(N) total raw rows / O(N^2) concat copies.
2. **Incremental append of new raw files into an existing v9 `.cellpy` file** so that when new raw files arrive for a cell/test, cellpy only parses the *new* raw file(s) (and re-processes only the affected tail/boundary cycle if continuing a test), without reloading previously ingested raw files.

### Requirements & design considerations
- **Single-file memory footprint:** Investigate why a 362 MiB `pec_csv` file peaks at 3.3–4.2 GiB RSS (~9–12x CSV), e.g. wide unused vendor columns (100 columns kept in `raw`, string HH:MM:SS columns), intermediate pandas copies during `harmonize()` / step table / summary generation.
- **Out-of-core / streaming merge into v9 `.cellpy` (Parquet):** v9 `.cellpy` already stores `raw.parquet`, `steps.parquet`, `summary.parquet`, `fid.parquet`, and `meta.json`. Merging/appending via Parquet row-groups / PyArrow or Polars streaming (instead of concatenating all files as one giant pandas DataFrame in RAM) would keep memory bounded to one file/chunk at a time.
- **Incremental update contract:**
  - Track already-ingested raw files (identity, size/mtime/checksum, last `datapoint_num` / `cycle_num` / `test_id` / `test_time` offset) in `fid.parquet` / `meta.json`.
  - Given an existing `.cellpy` + a list of raw files (or new raw files to append), detect which files are already ingested vs new (and detect modified/grown tail files vs brand-new files), parse only the delta, append to `raw.parquet`, update `steps.parquet` / `summary.parquet` / `meta.json`, and atomically replace the `.cellpy` file.
  - Must work cleanly for both `mode="campaign"` (new distinct test appended with new `test_id`) and `mode="continuation"` (resumed/growing test continuing from the last cycle/datapoint).
  - Fall back cleanly (or raise a clear error) when an earlier file changed or schema/version differs.

### Acceptance criteria
- Merging 90 PEC CSV files (~4 GiB total) succeeds within bounded memory (e.g. peak RSS comparable to the largest single file, not O(total CSV)).
- Appending 1 new raw file to an existing multi-file v9 `.cellpy` reads only the new raw file (verified by timing and/or read count) and produces identical `raw`, `steps`, `summary`, and `tests` metadata as a full build.
- Works cleanly from both Python API and `cellpy-connectors` / BatBase worker workflows.

