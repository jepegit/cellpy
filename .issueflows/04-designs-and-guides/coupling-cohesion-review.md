# Coupling and cohesion review of `src/cellpy`

**Date:** 2026-12-04 (Europe/Oslo). **Tree measured:** `master` at `005cd1df` (the #687 merge). **Scope:** `src/cellpy` only. No production code was changed. This document is analysis plus a paste-ready issue list. It does not open GitHub issues.

The scores below are relative ranks from a static scan, not a quality grade. Reading the hot files changed the order: `batch.facade` ranks high because an orchestrator touches many packages, and that is acceptable. The real problems are `CellpyCell`, the mixed `data_structures` module, the plotting package still importing `plotutils`, and a three-module cycle around chunked PEC reads.

## 1. Summary

`src/cellpy` is 197 modules, 67,588 physical lines, 46,492 code lines (docstrings count as code; see §2), 2,171 functions, 219 classes.

The **runtime** import graph — module-body imports, excluding `TYPE_CHECKING` and `if __name__ == "__main__"` — has **471 internal edges and 0 cycles**. That is deliberate: `import cellpy` stays light (`src/cellpy/__init__.py`, issue #837) and the heavy seams are imported inside functions. Those function-body imports put back **4 cycles** (190 lazy internal edges). Eight of the lazy edges are one-way dodges of an existing runtime path. The sharpest cycle is three modules that only import each other inside functions:

`cellreader` → `streaming` → `pec_csv` → `cellreader`.

Cohesion is uneven. Step and summary **math** already leaves `CellpyCell` through `self.core` (`OldCellpyCellCore` / `NativeCellpyCellCore`). The class is still the orchestrator for load, merge, save, summary extras, and metadata: **177 methods, 99 public, 47 instance attributes, 3,218 code lines** (82% of `cellreader.py`). `data_structures.py` puts the `Data` model, the loader factory, database ABCs, and curve interpolation in one module. The plotting split (`prepare` / `FigureSpec` / `Backend`) is real, and `plotutils` still sits in the middle of it.

### Hotspot rank

Formula, max-normalised over this tree, so the top module is not "84% bad":

`0.40 * code_lines + 0.20 * fan_out + 0.15 * fan_in + 0.15 * largest_class_lines + 0.10 * category_count/6`

Categories are an import heuristic (dataframe, io, plot, config, cli, net, plus other cellpy packages). A loader that only imports pandas and pathlib looks "mixed" under this rule. The narrative below overrides the score where the reading disagrees.

| Rank | Module | Score | Code lines | Fan-out | Fan-in | What dominates |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `readers/cellreader.py` | 0.840 | 3916 | 16 | 2 | `CellpyCell`, 3218 lines, 177 methods |
| 2 | `readers/data_structures.py` | 0.368 | 1342 | 5 | 25 | `Data` is 315 lines; the rest is other jobs |
| 3 | `batch/facade.py` | 0.347 | 827 | 11 | 2 | `Batch`, 378 lines. Orchestrator, delegates `plot` |
| 4 | `utils/plotutils.py` | 0.321 | 1201 | 10 | 0 | Functions. Public facade, imported back by `plotting` |
| 5 | `cli_api.py` | 0.310 | 1810 | 2 | 0 | One module for setup, doctor, MCP, templates |
| 6 | `readers/instruments/arbin_res.py` | 0.305 | 1154 | 6 | 0 | `DataLoader`, 967 lines, 35 methods |
| 7 | `plotting/collected.py` | 0.294 | 1712 | 5 | 2 | `sequence_plotter`, 476 lines, complexity 90 |
| 8 | `readers/instruments/base.py` | 0.281 | 603 | 7 | 16 | `BaseLoader` shell. Stable hub (I = 0.30) |
| 9 | `parameters/internal_settings.py` | 0.261 | 519 | 3 | 43 | Header/limit hub. Stable (I = 0.07). Leave for SPEED-30 |
| 10 | `utils/helpers.py` | 0.258 | 1106 | 6 | 1 | No class. Summary concat, outliers, journal, IO |
| 11 | `readers/instruments/pec_csv.py` | 0.254 | 921 | 5 | 0 | `DataLoader` 668 lines, plus `ChunkedRead` |
| 12 | `plotting/backends/mpl.py` | 0.245 | 1167 | 3 | 1 | `MatplotlibBackend` 1108 lines, one public method |

Instability `I = fan_out / (fan_in + fan_out)` on runtime edges. `cellreader` is `16/18 = 0.89` (unstable hub: it reaches out, almost nothing imports it at module level). `internal_settings` is `3/46 = 0.07` (stable dependency). Fan-in leaders: `exceptions` 43, `internal_settings` 43, `config` 26, `data_structures` 25, the `cellpy` package 20, `instruments/base.py` 16.

Code lines by area: instruments 10,188 (43 modules), other readers 8,679, utils 4,379, plotting 3,439, CLI 2,870, batch 2,588, cellpy-file 1,813, parameters 1,152, collect 1,129, config 1,112.

## 2. Method and metrics

`graphify-out/graph.json` is not in this checkout, so there was no `graphify query`. The sibling checkouts `../cellpy-core` and `../cellpy-design-and-development` are not on this machine. The plans were read from GitHub instead:

- `cellpy/cellpy-design-and-development` `CURRENT.md` (status sync 2026-12-04) and `roadmap/stages/stage6-github-issues.md` (draft, not confirmed: epics F, P including proposed P0, X, C, M, H).
- `cellpy/cellpy-core` `.issueflows/04-designs-and-guides/cellpy-core-migration.md` and `cellpy-core-integration-into-cellpy.md`. The integration note still says cellpy imports nothing from `cellpycore`. That sentence is stale. The seam is in this tree (`self.core`, `native_core.py`).
- Local: `.issueflows/04-designs-and-guides/cellpy-v2-epic.md`, `cellpycell-di-restructuring.md` (#520), `plotting-collected.md`, `src-layout.md`.

Tool (stdlib only, committed with this review):

```bash
uv run --no-project .issueflows/00-tools/coupling_cohesion_scan.py src/cellpy
uv run --no-project .issueflows/00-tools/coupling_cohesion_scan.py src/cellpy --json /tmp/cc.json
```

What it counts:

- **Code lines.** `tokenize` lines that are not blank and not comment-only. A docstring is a string token, so it counts as code. `CellpyCell.get_cap` is 53 code lines with complexity 1: that is a docstring, not a 53-line algorithm. Complexity and method counts are the check on that inflation.
- **Complexity.** McCabe-style: 1 + `if` / `for` / `while` / `except` / `with` / `assert` / `if`-expression / `match` case / boolean operator, nested function bodies excluded.
- **Runtime edge.** `import` / `from` in a module or class body, including `try` and ordinary `if`. Not `TYPE_CHECKING` (13 such edges). Not `if __name__ == "__main__"` (demo blocks; two runtime edges sat there).
- **Lazy edge.** The same import inside a function. A **cycle dodge** is a lazy edge A→B where the runtime graph already has a path B→A.
- **Cycles.** Tarjan on the runtime graph, then again with lazy edges added.
- **Instrument branch.** A compare whose string, or whose list/tuple/set of strings, is a loader module stem (`pec_csv`, `arbin_res`, …). Framework modules (`base`, `contract`, `registry`, …) are not stems.
- **Repeated shape.** Structural hash of a function (node types, names and constants stripped) when the walk has at least 80 nodes, grouped across files.

Limits of the scan, checked by reading:

- "Plot" on `arbin_sql.py`, `maccor_txt.py`, `custom.py` is a matplotlib import inside manual `_check_*` / `c_heck_loader` functions, not inside `DataLoader`.
- Name `config` is a common local. The scan's `config` name-loads (80 in `plotting/prepare/summary.py`) are not 80 uses of the session singleton. Singleton use is the import of `cellpy.config` / `cellpy.parameters.prms`, which the import graph does count.
- A static cycle through `import cellpy` overstates what runs at import time. `cellpy/__init__.py` does not import `cellreader` until an attribute is used. Section 3 separates those.

## 3. Coupling

### The runtime graph is acyclic on purpose

Zero runtime SCCs. The package root re-exports `get`, `merge_cells`, `read_meta`, and `prms` through `__getattr__` (`src/cellpy/__init__.py` lines 55–99). That is the right dependency direction for a library people import from notebooks: the root must not import every loader.

The cost is pushed into function bodies. Adding those edges produces four strongly connected components.

**Triangle, all lazy, all real at call time.**

| From | Import | Where |
| --- | --- | --- |
| `readers/cellreader.py` | `streaming.build_cellpy_file` | `_get_chunked`, line 5779 |
| `readers/streaming.py` | `instruments.pec_csv.ChunkedRead` | `_chunked_read`, line 255 |
| `readers/streaming.py` | `cellreader.get` / `_shift_continuation_raw` | lines 294, 315, 368, 534 |
| `readers/instruments/pec_csv.py` | `CellpyCell` | `load_pec_csv_groups_by_lot`, line 71 |

`streaming._check_chunk_rows` (line 264) imports `ChunkedRead` **before** it rejects `instrument != "pec_csv"`. Any chunked call constructs the PEC type, then raises for every other instrument. This is the coupling Stage 6 **P0** already describes (`CURRENT.md`: chunked loading is PEC-only and outside any protocol; `streaming.py` checks `instrument != "pec_csv"`). P0 is proposed and **not confirmed** (decision J5). Do not start a second design.

**Plotting component (22 modules once lazy edges are included).** The edges that close it:

- `utils/plotutils.py` lazily imports `plotting.prepare.summary` and `plotting.backends`.
- `plotting/prepare/summary.py` lazily imports `plotutils.SummaryPlotInfo` (line 285) and `partition_summary_cv_steps` (line 476).
- `plotting/backends/plotly.py` lazily imports `plotutils.set_plotly_template` (lines 380, 588, 881). The comment on line 379 says the lazy import exists to avoid a circular import.
- `plotting/registry.py` lazily imports `collect.collector`, and the collector lazily imports `plotting`.

The `Backend` protocol (`plotting/backends/base.py`) is dependency inversion. The implementations still reach around it into the old facade.

**File-format component (19 modules).** Inflated, but the stitch is real: loaders do `from cellpy import prms` (for example `arbin_res.py` line 45), which is an edge to the package. The package's `read_meta` lazily imports `readers.cellpy_file`. That package imports `data_structures`, and `list_instruments` lazily imports `arbin_res` (line 1155) for `mdb_export_unavailable_reason`. At import time `__init__.py` does not run `read_meta`, so this SCC is not an import-time crash. It is still why a loader edit shows up in the same component as the file reader.

**Config component (10 modules).** `config/loader.py` lazily imports `config.legacy` (`active_config_file` line 94, `load_config` line 321) because legacy migration imports the loader. Local to the config stack. `internals/connections.py` and `otherpath.py` lazily import `config` / `credentials` for the same reason (cycle dodges).

### Cycle dodges (lazy edge where the runtime graph already reaches back)

| Source | Target | Function |
| --- | --- | --- |
| `config/loader.py` | `config/legacy.py` | `active_config_file`, `load_config` |
| `internals/connections.py` | `config`, `config/credentials.py` | `check_connection` |
| `internals/otherpath.py` | `config/credentials.py` | `_credentials_from_env` |
| `readers/cellpy_file/fids.py` | `cellpy_file/read.py` | `read_fid_table` |
| `readers/cellpy_file/meta_archive.py` | `cellpy_file/v9.py` | `read_meta` |
| `readers/cellpy_file/read.py` | `cellpy_file/legacy_read.py` | `load` |
| `readers/data_structures.py` | `instruments/arbin_res.py` | `list_instruments` |

`read.py` → `legacy_read.py` is the v4–v8 path Stage 6 **X2** wants behind an extra. `list_instruments` → `arbin_res` is a concrete loader leaking into the data-model module.

### Hubs

Runtime fan-out of `cellreader.py` (16): `config`, `exceptions`, `exporters.tabular`, `internals.connections`, `parameters.cell_schema`, `parameters.internal_settings`, `parameters.prms`, `readers`, `capacity_curves`, four `cellpy_file` modules, `data_structures`, `slicing`, `test_meta`. Lazy, on top of that: `filters`, `merger`, `streaming`, `native_core`, `instruments.contract`, `harmonize`, `incremental`, `registry`, `metadata_sources`, `exporters`, `utils.soc`, `utils.step_ir`. Only `utils/helpers.py` and `utils/live.py` import `cellreader` at module level. Everyone else, including the package root, imports it inside a function so the cycle stays hidden.

`instruments/base.py` has fan-in 16. Every shipped loader subclasses `BaseLoader`, `AutoLoader`, or `TxtLoader`. `registry.py` says so itself (lines 19–23): built-in loaders do not go through the `InstrumentLoader` protocol yet. That is Stage 6 epic **P**, unconfirmed.

Cross-package runtime edges, top of the list: instruments → `parameters` (20), instruments → `exceptions` (18), instruments → `config` (15), instruments → the `cellpy` package (11). The loader layer depends on three different settings objects.

### Globals and hidden configuration

`config/session.py` keeps a process-global `_session` (line 14), filled on first `get_config()`, with `ContextVar` overrides so workers do not share a mutated config (#850). That is a session singleton, and the override design is the good part.

Loaders still import **both** `cellpy.config` and `from cellpy import prms`. `parameters/prms.py` no longer forwards `prms.Paths` (removed in 2.1, #717, comment at line 456). What remains are module globals the config model does not own. `arbin_res.py` reads them at import time:

```64:68:src/cellpy/readers/instruments/arbin_res.py
ODBC = prms._odbc
SEARCH_FOR_ODBC_DRIVERS = prms._search_for_odbc_driver

_use_subprocess = config.instruments.Arbin.use_subprocess
```

Line 99 then falls back to `prms.sub_process_path` when `config.instruments.Arbin.sub_process_path` is empty. The name defined in `parameters/prms.py` is `_sub_process_path` (line 395), not `sub_process_path`. That fallback is a second, private namespace, and the attribute it asks for is not the one that module defines. #520's ADR says full inversion of `prms` is a non-goal. Stopping this second namespace is smaller than that ADR and does not require injecting config into every call.

`internal_settings.py` (fan-in 43) imports both `cellpy.config` and `from cellpy import prms` (lines 1–11) and also `cellpycore.units.CellpyUnits`. It is the header and file-version contract (`CELLPY_FILE_VERSION = 9`). High fan-in with low fan-out is the right shape for a shared contract. Replacing the header dicts is SPEED-30 **F1** in cellpy-core, then **F2** in this repo. Do not split this module locally first.

### Instrument-name branches

The scan finds four compares against a loader id, not a forest of `if instrument ==` :

| Location | Test |
| --- | --- |
| `cellreader.py:2840` | `self.tester in ["arbin_res"]` inside `_continuation_time_shift` (Excel datetimes) |
| `data_structures.py:865` | `local_instrument` in `InstrumentFactory._is_expected_discovery_skip` |
| `data_structures.py:1154` | `loader_id == "arbin_res"` before importing that loader |
| `streaming.py:264` | `instrument != "pec_csv"` |

Most dispatch already goes through `InstrumentFactory` and, for third-party code, `registry.py`. The four sites are the leftovers. The PEC check is the one that blocks a second chunked loader. The Arbin datetime check is a behaviour branch in the merge path that no other loader can extend without editing `CellpyCell`.

### Public surface versus internals

`__all__` in `src/cellpy/__init__.py` lists `cellreader`, `dbreader`, `prmreader`, `prms`, `filefinder`, `do`, plus `get` / `merge_cells` / `print_instruments` / `list_instruments` / `instrument_meta_schema` / `read_meta`. The comment above it says the sanctioned API is the functions, and everything else is an explicit module path. Both are public today.

`plotutils` has runtime fan-in 0 inside `src/cellpy` and is still the import path documented for `summary_plot`, `ica_plot`, `dva_plot`. The new package imports it, not the other way round at module level. Callers outside this tree (notebooks, `tests/test_plotutils_*.py`) are the other dependents. Moving symbols without re-exports would break that.

## 4. Cohesion

### `CellpyCell` still does every job around the core

V2-09 is marked done in `cellpy-v2-epic.md` (capacity curves, exporters, slicing extracted; #520 injects `core=` and `instrument_factory=`). The class that remains:

| Method | Code lines | Complexity | Role |
| --- | --- | --- | --- |
| `from_raw` | 154 | 32 | Load and merge raw files |
| `_make_summary` | 132 | 23 | Orchestrate `self.core.make_core_summary` |
| `get_step_numbers` | 107 | 30 | Query |
| `save` | 102 | 30 | Persist |
| `_append` | 92 | 17 | Continuation merge |
| `loadcell` / `load` | 82 / 46 | 14 / 5 | Read `.cellpy` |
| `add_soc` | 82 | 16 | Opt-in summary columns |
| `__init__` | 75 | 10 | Build core, factory, config snapshot |
| `make_summary` / `make_step_table` | 71 / 66 | 8 / 14 | Public wrappers over the core |
| `merge` | 51 | 14 | Campaign vs continuation |
| `set_instrument` | 50 | 15 | Factory |
| `get` (module function) | 246 | 41 | 32 named parameters plus `**kwargs` |

`make_step_table` (line 3349) and `_make_summary` (line 5371) call `self.core`. That boundary should stay. The cohesion gap is everything else still living on the same type: file IO, continuation merge, instrument selection, summary extras (`add_soc`, `_refresh_c_rates`), and the 32-parameter `get`.

Two raw dialects are still inside this class. Stage 6 **X1** (unconfirmed, and it should not start before the 2.2.0 tag) says multi-file `from_raw` still runs the legacy loader plus `to_native` per file, while one file goes through `harmonize(parse())`. Extracting `from_raw` before that inventory splits the same code twice. `native_core.py` is a narrow adapter (the module docstring limits it to load → step table → summary → save). Plotting and `get_cap` are unsupported on a native-schema cell. That is an incomplete seam, not a reason to grow `CellpyCell` further.

### `data_structures.py` is several modules

| Symbol | Code lines | Job |
| --- | --- | --- |
| `Data` | 315, 32 methods | The cell's frames and metadata |
| `InstrumentFactory` | 118, 15 methods | Register and construct loaders |
| `FileID` | 97 | Provenance of one raw file |
| `BaseSimpleDbReader` | 58 | Database ABC, next to `Data` |
| `list_instruments` / `find_all_instruments` / `generate_default_factory` | module level | Discovery |
| `interpolate_y_on_x*` / `group_by_interpolate` / `collect_capacity_curves` | from line 1450 | Curve math |
| `xldate_as_datetime`, `humanize_bytes`, `check64bit` | module level | Unrelated helpers |
| `_check_path_things` and two siblings | from line 1889 | Manual checks, not tests |

Fan-in 25 means every change to interpolation or the factory rebuilds the dependency of everyone who only wanted `Data` or `FileID`. `list_instruments` special-cases `arbin_res` (the dodge in §3). `registry.py` is the protocol-shaped discovery path and is unused by built-ins.

### Loaders share a shell and a few literal copies

`get_raw_units` is an abstract method on `BaseLoader` (line 371), so a repeated name is the template, not by itself a copy. The sets are not the same eleven files. `get_raw_units`, `get_raw_limits`, and `loader` each show up in the Arbin family plus `biologics_mpr`, `ext_nda_reader`, `neware_nda`, `neware_xlsx`, and `pec_csv`. `parse` is also in eleven modules, swapping in `batmo_bdf` and `maccor_txt_native`. `declarations` is in ten. The bodies are not all the same.

These are the same shape, not just the same name (structural hash, names stripped):

| Copies | Functions |
| --- | --- |
| `arbin_res`, `arbin_sql`, `arbin_sql_7` | `DataLoader.get_headers_global` (30 lines, identical walk) |
| `batmo_bdf`, `maccor_txt`, `neware_txt` | `DataLoader.validate` (22 lines) |
| `arbin_sql`, `arbin_sql_7` | `_check_sql_loader` (46 lines), `_check_loader_from_outside` (23 lines) |
| `dbreader.Reader`, `sql_dbreader.SQLReader` | `_parse_argument_str` (11 lines), `_extract_date_from_cell_name` (28 lines) |

`arbin_sql.py` `get_headers_global` (line 180) is a long `HeaderDict` of SQL column names, copied into `arbin_sql_7.py` and `arbin_res.py`. Epic **P** deletes `BaseLoader` / `AutoLoader` / `TxtLoader` and the `loader()` shell after each loader is a plain `InstrumentLoader`. A drive-by dedup of `get_headers_global` now will be rewritten by P2. The db-reader pair is not part of P.

`pec_csv.py` is 921 code lines. `DataLoader` is 668 of them (41 methods) and `ChunkedRead` is another 156. `CURRENT.md` records the growth from 693 physical lines at v2.1.6 to 1,189. P3 says port `pec_csv` last, after P0 and #827, because all three edit this file.

Manual check functions live in the loader modules and import matplotlib (`maccor_txt.py` `c_heck_loader` line 160, `arbin_sql.py` `_check_loader_from_outside` line 580) or hard-code Windows paths (`C:\scripts\...` in `_check_query`). They are not under `tests/`. They are why the category heuristic says those modules "plot".

### Plotting has two facades

`plotting/collected.py` is 1,712 code lines and no class. `sequence_plotter` (line 389) takes about 35 parameters, 476 code lines, complexity 90. `summary_plotter` is 206 lines, complexity 49. `utils/plotutils.py` `summary_plot` (line 926) is still the public single-cell entry and still owns `SummaryPlotInfo` (line 716) and `partition_summary_cv_steps` (line 1192), which `prepare/summary.py` imports back.

`MatplotlibBackend` is 1,108 code lines and 19 methods, one of them public (`render`). The class is one responsibility (draw a `FigureSpec`). The size is the problem, and `mpl.py` line 960 says `_render_cycles` is a mechanical port of `plotutils._cycles_plotter_matplotlib`. The extraction copied the body and left the old module in the import cycle.

### `helpers.py` and `cli_api.py`

`helpers.concat_summaries` (line 1030, 257 code lines, complexity 58, 33 parameters) and `helpers.concatenate_summaries` (line 699, complexity 30) do the same job. A comment at line 693 says to refactor the second onto the first. Nothing in `src/cellpy` calls either function. `collect/summary.py` is the replacement ("the full rate-filtering / grouping / CV-partition feature set of the legacy `helpers.concat_summaries`"). `tests/test_batch.py` marks the old tests xfail and names Epic C / #706 and `batch.combine_summaries`. `tests/test_helpers.py` still calls `concatenate_summaries`. Deleting the functions without a deprecation would be a public-API break for anyone who imports them; leaving both is two implementations of a job the collect path already owns.

`cli_api.py` is 1,810 code lines. Runtime fan-out is 2 because dependencies sit behind `_LazyModule`. The file is setup (`setup_config`, `_update_paths`), the doctor (`_check_import_pyodbc`, 174 lines), journal batch runs, GitHub pulls, templates (`_new`, 176 lines, complexity 36), and MCP (`mcp_serve`, `mcp_install`, `mcp_check`). A CLI layer is allowed to depend on the library. It does not need to be one module.

### `get` is one function with every policy in its signature

`cellpy.get` (`cellreader.py` line 5814) has 32 named parameters plus `**kwargs`: paths, instrument, mass and units, logging, cycle mode, external metadata source, `chunk_rows`. Unknown keywords fall through to the loader. That is why `CURRENT.md` notes there is no `cell_name` keyword: a new knob collides with loader kwargs. Coupling and the public signature are the same problem. This review does not propose an options object as the next change. The signature is the documented API (`docs/agents/index.md`, `AGENTS.md`). New behaviour should not add a 33rd parameter without a place to put it that is not `**kwargs`.

## 5. What is already good

Keep these. The proposed issues must not undo them.

- **The core seam.** `CellpyCell.__init__` builds `OldCellpyCellCore` or `NativeCellpyCellCore` (`cellreader.py` around line 529). `make_step_table` and `make_summary` delegate. Parity is `tests/test_slim.py` and `tests/test_core_settings_parity.py`, plus `pytest -m essential`. Do not re-port the step engine. Do not require populated metadata on core `Data` (migration guide §4).
- **Dependency injection for the two collaborators that tests replace.** #520: `core=` and `instrument_factory=`. Config stays owned data, not an injected service. The issues below do not reverse that.
- **Lazy package root.** `__getattr__` on `cellpy` so `import cellpy` does not import loaders. The runtime graph's lack of cycles depends on this.
- **`InstrumentLoader` is a Protocol, not a base class** (`readers/instruments/contract.py`). `SupportsIncrementalLoad` is a second protocol. `registry.py` loads third-party entry points without a shared base class. `maccor_txt_native` is the pilot. Epic P is the plan to move built-ins onto that protocol. Do not invent a new base class in the meantime.
- **`config/session.py` overrides are context-local.** Concurrent workers do not mutate one global (#850). New code should use `cellpy.config` and `override()`, not new module globals in `prms.py`.
- **Plotting's shape.** `FigureSpec`, `Backend.render`, `plotting/prepare/*`, `collected_plot`. `Batch.plot` delegates to `plotting.batch_summary` (`facade.py` line 765). The gap is the leftover `plotutils` imports, not the split.
- **`internal_settings` as a stable hub** (fan-in 43, fan-out 3). Shared header names belong in one module until F1 gives them a versioned object. Callers depending on it is coupling of the good kind.
- **`OtherPath`** (518 code lines, 51 methods) is a wide type with one job. Size alone is not a split signal. Same for `exceptions.py` (fan-in 43, 73 lines).

## 6. Proposed issues

Each block is written so it can be pasted as a GitHub issue body. **Do not file the "Wait" items as extra issues** if Stage 6 or the named existing issue is where that work belongs. Stage 6 itself has no tracking issue yet (`stage6-github-issues.md`); when it is cut, P0 / P / X1 / F1 should use that set, not a parallel one.

Order is the order to consider them. "Now" means no cellpycore change and no conflict with an unconfirmed stage. The task list schedules proposals 1–8 as later, and that schedule supersedes the "When: now" lines below.

---

### 1. Stop `plotting` from importing `plotutils`

**Size:** M. **Risk:** medium (public imports of `plotutils` must keep working). **When:** now. **Core / Stage 6:** no. Independent of F1 and of epic P.

**Problem.** The plotting package was split into `prepare`, `spec`, backends, and `collected`, and the old module is still on the cycle.

- `src/cellpy/plotting/prepare/summary.py` line 285 imports `SummaryPlotInfo` from `cellpy.utils.plotutils`, and line 476 imports `partition_summary_cv_steps`.
- `src/cellpy/plotting/backends/plotly.py` lines 379–380, 588, and 881 import `set_plotly_template` from `plotutils`. The comment says the import is inside the function to avoid a circular import.
- `src/cellpy/utils/plotutils.py` lazily imports `plotting.prepare.summary` and `plotting.backends`.
- Together with `plotting/registry.py` → `collect.collector` → `plotting`, the static graph (runtime edges plus function-body imports) puts these modules in one 22-module component. The runtime-only graph has no cycle.

`plotutils.py` is 1,201 code lines. `SummaryPlotInfo` starts at line 716. `partition_summary_cv_steps` is at line 1192. `set_plotly_template` is at line 354.

**Why it matters.** Coupling. The new backend protocol cannot be the only drawing dependency while backends import the facade they replaced. Any change to single-cell summary plotting reloads the prepare step that is supposed to sit underneath it.

**Direction.** Move `set_plotly_template`, `SummaryPlotInfo`, and `partition_summary_cv_steps` into `cellpy.plotting` (theme or prepare, matching the existing modules). Leave wrappers in `plotutils` that call the new homes, so `from cellpy.utils.plotutils import summary_plot` and `set_plotly_template` keep working. Do not fold `sequence_plotter` into this change (issue 7). Do not delete `plotutils`.

**Dependencies.** None. Do this before any further copying of `plotutils` bodies into `mpl.py` (that file already says `_render_cycles` was ported from `plotutils`).

**Verify.** `uv run pytest` on `tests/test_plotutils_summary_plot.py`, `tests/test_plotutils_headers.py`, and the collected-plot tests. A grep of `src/cellpy/plotting` should show no import of `cellpy.utils.plotutils` except comments. `plotutils` may still import `plotting`. One direction is enough.

---

### 2. Split `data_structures.py` along the types it already has

**Size:** M. **Risk:** medium (`list_instruments` and `Data` are public). **When:** now, as a move with re-exports. **Core / Stage 6:** the factory's *deletion* is epic P. This issue only moves code. Do not redesign `InstrumentLoader` here. If P1 starts, this move is the first commit of P1, not a second refactor.

**Problem.** `src/cellpy/readers/data_structures.py` is 1,342 code lines and fan-in 25. `Data` is 315 of those lines. The same module also contains:

- `InstrumentFactory` (line 812) and `generate_default_factory` (line 1279)
- `list_instruments` (line 1101), which imports `cellpy.readers.instruments.arbin_res.mdb_export_unavailable_reason` when `loader_id == "arbin_res"` (line 1154)
- `BaseDbReader` / `BaseSimpleDbReader` (lines 96 and 120)
- interpolation and `collect_capacity_curves` (from line 1450)
- `xldate_as_datetime` (line 1415), used by `CellpyCell._continuation_time_shift` for Arbin Excel dates
- `_check_path_things` and two more manual checks (from line 1889)

**Why it matters.** Cohesion, and then coupling. Every reader that needs `Data` or `FileID` depends on the factory and the interpolation helpers. The Arbin availability check cannot be fixed inside the loader without editing the data-model module.

**Direction.** New modules next to this file, re-exported from `data_structures.py` so existing imports keep working:

- factory and `list_instruments` / `find_all_instruments` beside `readers/instruments/registry.py` (import the registry; do not merge the two discovery mechanisms in this issue)
- interpolation and `collect_capacity_curves` beside `readers/capacity_curves.py` if the signatures match, otherwise a single `readers/interpolate.py`
- database ABCs beside `readers/dbreader.py`

Leave `Data`, `FileID`, and `PickleProtocol` in `data_structures.py`. Delete the `_check_*` functions if nothing in `tests/` calls them; if something does, move those calls into tests. The `arbin_res` branch in `list_instruments` should call a function the loader registers, or catch the import error the loop already handles for other loaders, so `data_structures` does not name `arbin_res`.

**Dependencies.** None for the moves. Do not combine with epic P's deletion of `BaseLoader`.

**Verify.** `uv run pytest -m essential` and the instrument-listing tests (`list_instruments`, `instrument_meta_schema`). Grep `src/cellpy` for `from cellpy.readers.data_structures import InstrumentFactory` and keep a re-export until that grep is empty outside `data_structures.py` itself. Golden cellpy files must be unchanged: this issue moves code and does not change frames.

---

### 3. Loaders should read settings from `cellpy.config` only

**Size:** S. **Risk:** low if behaviour of the Arbin subprocess path is pinned. **When:** now. **Core / Stage 6:** no core change. Stage 6 H3 is the legacy `.cellpy_prms_*.conf` *file* reader. This issue is the in-process globals, not that file format. #520 already decided not to inject the whole config object into `CellpyCell`. Do not do that here.

**Problem.** Shipped loaders import `cellpy.config` and `from cellpy import prms`. `prms.Paths`-style forwarding was removed (#717). The leftover is module globals in `src/cellpy/parameters/prms.py`: `_odbc` (line 391), `_search_for_odbc_driver` (line 392), `_sub_process_path` (line 395), `_sort_if_subprocess` (line 397).

`src/cellpy/readers/instruments/arbin_res.py` binds `ODBC = prms._odbc` at import (line 64) and, when subprocess export is on and the config path is empty, reads `prms.sub_process_path` (line 99). The defined name is `_sub_process_path`. The same function already reads `config.instruments.Arbin.sub_process_path` (line 98) and `config.instruments.Arbin.use_subprocess` (line 67).

`parameters/internal_settings.py` lines 1–11 also import both. Other `from cellpy import prms` sites include `arbin_sql.py`, `arbin_sql_7.py`, `arbin_sql_csv.py`, `arbin_sql_h5.py`, `arbin_sql_xlsx.py`, `custom.py`, `maccor_txt.py`, `neware_txt.py`, `neware_xlsx.py`, `neware_nda.py`, `dbreader.py`, `filefinder.py`.

**Why it matters.** Coupling. Importing a loader reads a private module global and, via `from cellpy import prms`, an edge to the package root. That edge is part of the 19-module static component in §3. Two namespaces for one setting is how line 99 and line 395 diverged.

**Direction.** For each `prms._…` read in a loader, use the existing `cellpy.config` field if one exists, or add the field on the config model in this repo (not in cellpycore). Delete the unused `from cellpy import prms` imports. Do not reintroduce `prms.Paths`. Do not change `config/session.py`.

**Dependencies.** None. Do not wait for F1.

**Verify.** `tests` that load Arbin settings and `tests/test_prms.py` if present. Add one test that the subprocess path used when `config.instruments.Arbin.sub_process_path` is empty is the path the config layer documents, and that `arbin_res` does not attribute-access `prms`. `uv run pytest -m essential`.

---

### 4. Remove manual `_check_*` scripts from loader modules

**Size:** S. **Risk:** low. **When:** now. **Core / Stage 6:** no. These functions are not the epic P shell.

**Problem.** Loader modules contain scratch entry points that are not tests:

- `src/cellpy/readers/instruments/arbin_sql.py` `_check_query` (line 560), `_check_loader` (line 569), `_check_loader_from_outside` (line 579). The last imports matplotlib and writes `C:\scripting\trash\*.csv`. `_check_sql_loader` is duplicated in `arbin_sql_7.py` (structural hash, 46 lines).
- `src/cellpy/readers/instruments/maccor_txt.py` `c_heck_loader` (line 159) imports matplotlib.
- The same pattern shows up in `custom.py`, `arbin_sql_csv.py`, and `arbin_sql_7.py` (matplotlib imported inside functions).
- `data_structures.py` `_check_path_things`, `_check_another_path_things`, `_check_how_other_path_works` (from line 1889).

Nothing in `tests/` is a reason to keep a Windows path and an `input()` call inside the installed package.

**Why it matters.** Cohesion. The installed loader module mixes the parser with a personal script. It is also why a dependency scan thinks `arbin_sql` plots.

**Direction.** Delete the functions if a repo-wide grep shows no callers. If a check encodes a real regression, move that assertion into `tests/` with a fixture and no matplotlib unless the test is already a plot test. Do not touch `DataLoader.parse` or `declarations`.

**Dependencies.** None. Can land with issue 3 or alone.

**Verify.** Grep `src/cellpy` for `def _check_` and `def c_heck_` under `readers/instruments`. `uv run pytest` for the Arbin SQL and Maccor suites. Importing `cellpy.readers.instruments.arbin_sql` must not import matplotlib.

---

### 5. One implementation of the database argument-string parser

**Size:** S. **Risk:** low. **When:** now. **Core / Stage 6:** no. Not issue #306 (Arbin database export), which needs a Windows MSSQL setup and is parked for 2.3.

**Problem.** `Reader._parse_argument_str` (`src/cellpy/readers/dbreader.py` line 185) and `SQLReader._parse_argument_str` (`src/cellpy/readers/sql_dbreader.py` line 546) have the same structure (11 code lines: split on `;`, then on `=`). `_extract_date_from_cell_name` is the same pair (`dbreader.py` line 200, `sql_dbreader.py` line 561, 28 lines). The structural hash matches with names and constants stripped.

**Why it matters.** Cohesion of the "read a lab journal" job, and a coupling trap: a bugfix in one reader will not reach the other. These two functions are not the loader shell, so epic P will not deduplicate them.

**Direction.** One function, imported by both classes. Prefer `dbreader.py` as the owner if `SQLReader` can import it without a cycle (check the runtime graph: `sql_dbreader` already imports config and `prms`; confirm it does not get imported by `dbreader` at module level). No behaviour change: same split rules, including the `None` argument string.

**Dependencies.** None.

**Verify.** `uv run pytest tests/test_dbreader.py`. Add a case with `None`, an empty string, and `"a=1;b=2"` if one is missing, and run it against both readers.

---

### 6. Deprecate the unused summary-concat functions in `helpers`

**Size:** S. **Risk:** medium only because the functions are public. **When:** now. **Core / Stage 6:** the replacement already exists. Do not write a third concat. Epic C / #706 is what `tests/test_batch.py` already points at; this issue only stops the old functions pretending to be current.

**Problem.** `src/cellpy/utils/helpers.py` defines both `concatenate_summaries` (line 699, complexity 30) and `concat_summaries` (line 1030, 257 code lines, complexity 58, 33 parameters). Line 693 is a TODO to rebuild the first on the second. A grep of the repo finds no caller in `src/cellpy`. Callers:

- `tests/test_helpers.py` `test_concatenate_summaries`
- `tests/test_batch.py` `test_concatinator` and `test_concatinator_yanked`, both xfail, reason text naming `helpers.concatenate_summaries` and the move onto `cellpy.batch.combine_summaries` / polars collectors
- comments in `collect/summary.py`, `collect/options.py`, `collect/_summary_ops.py`, and `benchmarks/test_performance.py`

`collect.summary.collect_summaries` is the implementation that replaced them.

**Why it matters.** Cohesion. `helpers.py` is 1,106 code lines with no class: outlier filters, journal paths, rate columns, and two summary mergers. The two mergers duplicate a job that has already moved.

**Direction.** Mark both functions deprecated (the project's existing deprecation helper in `cellpy._deprecation`) with the replacement `cellpy.collect` / `batch.combine_summaries`, whichever the collect docstring names. Do not delete them in the same change. Do not reimplement rate filtering. Update `test_helpers.py` to the replacement or to assert the deprecation warning. Leave the xfail tests as xfail until #706's owner deletes them; do not "fix" them by editing `concatenate_summaries`.

**Dependencies.** Read `collect/summary.py` and `batch` `combine_summaries` before naming the replacement in the warning, so the message matches the real function.

**Verify.** `uv run pytest tests/test_helpers.py tests/test_batch.py`. A warning test that importing the old function and calling it warns once. No golden frame should change: the new path is already what batch uses.

---

### 7. Split `sequence_plotter`

**Size:** M. **Risk:** medium (plotly layout). **When:** now, after issue 1 or alone. **Core / Stage 6:** no. Not #340 (plotly performance), which is a separate triage.

**Problem.** `sequence_plotter` in `src/cellpy/plotting/collected.py` line 389 is 476 code lines, complexity 90, about 35 parameters (`x`, `y`, `z`, `g`, labels, palettes, `method`, `spread`, `facetplot`, `direction`, …). `summary_plotter` in the same file (line 1664) is 206 lines, complexity 49. The module is 1,712 code lines and has no class. The file already has helpers (`_add_direction_toggles`, `_apply_summary_y_ranges`, `_cycles_plotter`). `sequence_plotter` did not get that treatment.

**Why it matters.** Cohesion. One function builds the frame, chooses the backend, draws facets, and styles direction toggles. A change to direction buttons (already specified in `plotting-collected.md`) sits inside the same body as histogram binning.

**Direction.** Extract, in this file, functions that already match the helpers around it: frame filtering, facet layout, backend call. Keep `sequence_plotter(...)` as the public wrapper with the same parameters so callers and `**kwargs` do not change. Do not add a new options type in this issue. Do not move the function to `plotutils`.

**Dependencies.** Issue 1 if both would edit `collected.py`. Otherwise none.

**Verify.** Existing collected-plot tests, under `MPLBACKEND=Agg`. Compare a saved figure's trace count and facet annotations for one summary frame and one cycle frame before and after, using the tests that already exist rather than a new image golden unless those tests only check "did not throw".

---

### 8. Split `cli_api.py` by command group

**Size:** M. **Risk:** low if the click entry points stay. **When:** now, lower priority than 1–3. **Core / Stage 6:** no.

**Problem.** `src/cellpy/cli_api.py` is 1,810 code lines. Runtime fan-out is 2 because `_LazyModule` (line 53) hides `config` and `prmreader`. The file still mixes:

- config setup: `setup_config` (line 1742), `_update_paths` (line 725), `migrate_config` (line 667)
- doctor: `_check_import_pyodbc` (line 914, 174 lines), `_check` (line 1185)
- templates and projects: `_new` (line 1489, 176 lines, complexity 36), `create_project` (line 2057)
- MCP: `mcp_serve`, `mcp_install`, `mcp_check` (from line 2136)
- journal runs and GitHub example pulls (`_pull`, line 1401)

**Why it matters.** Cohesion. A change to the MCP probe reloads config migration and template rendering. The CLI is allowed to depend on the library; that dependency should be per command module, not one module that imports every subsystem through helpers.

**Direction.** Three modules under `cellpy` or `cellpy.cli_parts` (name them to match `cli.py`): setup/doctor, templates/projects, MCP. `cli.py` keeps the command definitions and imports the group it needs. No new behaviour. `_LazyModule` can stay if a group still needs it.

**Dependencies.** None. Do not combine with a config-format change (H3).

**Verify.** `uv run cellpy setup --silent` is not required (it writes a user config). Run the CLI tests that already invoke `setup`, `info --check`, and `mcp check` if they exist, plus `uv run pytest` filtered to `tests/test_cli*.py`. `uv run cellpy --help` must list the same commands.

---

### 9. Chunked read is a protocol, not a `pec_csv` branch

**Size:** M. **Risk:** high (large-file reads). **When:** wait. **This is Stage 6 P0**, proposed 2026-12-03, not confirmed (CURRENT.md decision J5 / stage 6 §9 decision 7). Do not file a second issue. Do not start it before the 2.2.0 tag, and do not edit `pec_csv.py` in parallel with #827.

**Problem.** Measured on this tree, not only in the stage plan:

- `src/cellpy/readers/streaming.py` `_chunked_read` (line 255) imports `ChunkedRead` from `pec_csv`.
- `_check_chunk_rows` (line 264) raises unless `instrument == "pec_csv"`, and it imports `ChunkedRead` even when the instrument is something else.
- `cellreader._get_chunked` (line 5768) imports `build_cellpy_file`.
- `streaming.py` imports `cellreader.get` (lines 294, 368, 534).
- `pec_csv.load_pec_csv_groups_by_lot` imports `CellpyCell` (line 71).

Those four imports are a cycle that exists only because each import is inside a function. `pec_csv.py` is 921 code lines; `ChunkedRead` is 156 of them and knows `DataLoader`'s `parse` / `loader` lifecycle (`fid`, errors on the chunk object). `SupportsIncrementalLoad` in `contract.py` is the pattern for an optional protocol. Chunked read is not on it.

**Why it matters.** Coupling. A second instrument cannot stream without editing `streaming.py` and `cellreader.py`. The string check is the opposite of the loader protocol.

**Direction.** As stage 6 §3 P0: an optional `runtime_checkable` protocol next to `SupportsIncrementalLoad`. `streaming.py` asks the loader for that capability instead of comparing to `"pec_csv"`. Equality oracle: chunked frames equal whole-file frames. `tests/test_pec_chunked.py` already asserts that for PEC. Decide in that issue whether PEC also gains `load_since` so `CellpyCell.update` stops full-reloading PEC cells. Do not implement the protocol by adding another `if instrument ==` branch.

**Dependencies.** Unconfirmed until Stage 6 decision 7 is accepted. `pec_csv.py` is also on the list for #827 (multi-cell) and epic P3. One of those at a time.

**Verify.** `tests/test_pec_chunked.py` and a test that `chunk_rows` with any other instrument still raises `ValueError` and does not import PEC as a side effect of the check. `uv run pytest -m essential`.

---

### 10. Retire the `BaseLoader` shell (do not start a parallel rewrite)

**Size:** L. **Risk:** high. **When:** wait. **This is Stage 6 epic P** (P1–P5), unconfirmed. The measurements below are the evidence pack for that epic. Do not open "deduplicate `get_raw_units`" as a separate refactor: P4 deletes the methods.

**Problem.** `src/cellpy/readers/instruments/base.py` (603 code lines, fan-in 16, fan-out 7) defines `AtomicLoad`, `BaseLoader`, `AutoLoader`, `TxtLoader`. `registry.py` lines 19–23: built-in loaders still use this shell; the registry is for out-of-tree plugins; only `maccor_txt_native` is a plain protocol loader.

`get_raw_units`, `get_raw_limits`, and `loader` are each defined in the Arbin family plus `biologics_mpr`, `ext_nda_reader`, `neware_nda`, `neware_xlsx`, and `pec_csv`. `parse` is in eleven modules too, including `batmo_bdf` and `maccor_txt_native` instead of `ext_nda_reader` and `neware_xlsx`. `get_headers_global` is byte-for-shape identical across `arbin_res.py`, `arbin_sql.py` (line 180), and `arbin_sql_7.py`. `validate` matches across `batmo_bdf`, `maccor_txt`, and `neware_txt`. `set_instrument` on `CellpyCell` (line 970, 50 lines) still builds a `DataLoader` from `InstrumentFactory` in `data_structures.py`.

**Why it matters.** Coupling to a base class the 2.0 contract already replaced with a Protocol, and cohesion of every loader file (vendor parse plus shell methods plus scratch scripts).

**Direction.** Follow stage 6 §3, in that order: P1 one boundary in `cellreader` / `instruments` that calls `can_load` / `load` and returns `LoaderResult`; P2 tier-1 loaders; P3 the rest, `pec_csv` last; P4 delete the shell. Output of `load()` must match today's `loader()` (the #778-style equality oracle the stage doc names). This review's issue 2 (move the factory) can be P1's first commit. Issue 4 (delete scratch functions) can land before P without touching the shell.

**Dependencies.** Stage 6 confirmation. Not cellpycore, except that P must not change the frames the core seam consumes.

**Verify.** Per loader, harmonized raw of the new `load()` equals today's `loader()` on the fixtures that loader already has. `uv run pytest -m essential` after each tier, not only at P4.

---

### 11. Do not split `CellpyCell` again until the two `from_raw` dialects are listed

**Size:** L. **Risk:** high. **When:** wait for Stage 6 **X1**. **Core:** the seam stays. Do not move `make_step_table` or `make_summary` back into this class, and do not re-port them.

**Problem.** `CellpyCell` is 177 methods (99 public), 47 `self` attributes, 3,218 code lines, 82% of `readers/cellreader.py` (3,916 code lines). Largest methods: `from_raw` 154 lines complexity 32, `_make_summary` 132, `save` 102, `_append` 92, `merge` 51. Module-level `get` is 246 lines, complexity 41, 32 named parameters.

`_make_summary` (line 5371) and `make_step_table` (line 3349) already call `self.core`. V2-09 and #520 extracted capacity curves, exporters, slicing, and the `core=` / `instrument_factory=` constructors. The class is still load + merge + save + summary extras + instrument selection.

X1's 2026-12-03 note: multi-file `from_raw` still runs the legacy loader and `to_native` per file, while a single file uses `harmonize(parse())`. `append_raw` follows whichever path built the cell. `native_schema=False` / `OldCellpyCellCore` stays until the v1 sunset (gate 2027-07-26). Splitting `from_raw` now cuts through that inventory.

`_continuation_time_shift` (line 2840) special-cases `self.tester in ["arbin_res"]` for Excel datetimes. That branch is inside the merge path, not in the Arbin loader.

**Why it matters.** Cohesion of the public type, and coupling of every feature to the same class. It is still the wrong moment to pull `from_raw` apart.

**Direction.** When X1 exists, its inventory should name every `native_schema=False` / `to_legacy` / multi-file `from_raw` site (the stage doc's count was 34 `native_schema=False` hits; re-count, do not trust that number). After that list, a separate issue can move continuation merge (`merge`, `_append`, `_continuation_time_shift`) behind one helper, with the Arbin datetime rule as a loader-supplied converter instead of `tester in ["arbin_res"]`. `get`'s signature stays. New parameters are not added in that issue.

**Dependencies.** Stage 6 X1, which itself waits on the 2.2.0 tag (CURRENT.md). Issues 1–6 do not need this.

**Verify.** `uv run pytest -m essential`, `tests/test_slim.py`, and the multi-file / `append_raw` tests. Frames for one-file and multi-file loads of the same fixture must match the current golden, including the legacy column names on the default `native_schema=False` path.

---

### 12. Do not split `internal_settings.py` ahead of SPEED-30

**Not a new issue.** Recorded so the fan-in of 43 is not treated as a bug to "fix" by copying headers into callers.

`parameters/internal_settings.py` is 519 code lines, fan-out 3, fan-in 43, instability 0.07. It holds file-format versions (`CELLPY_FILE_VERSION = 9`) and the header dicts loaders and the file reader share. That is a stable dependency. SPEED-30 **F1** (cellpy-core, header object with value + unit + dtype behind `Schema`) and **F2** (this repo re-points `c.schema` and `units_label()`) are the replacement. F1 has not started; Stage 6 is unconfirmed; CURRENT.md says F1 starts after the 2.2.0 tag.

Duplicated header *strings* inside loaders (`get_headers_global`) are issue 10 / epic P, not a reason to fork `internal_settings`.

**Verify, when F2 happens:** `tests/test_core_settings_parity.py` and the golden parquet oracles, not a local rewrite of this module.
