<!-- BEGIN issue-flow (managed: do not edit this block) -->
# Issue-flow

This project tracks GitHub issues with issue-flow. Each `iflow-*` skill holds its own instructions; read a skill only when it is invoked.

## Running Python

Follow the project's documented toolchain (README, `AGENTS.md`, `pyproject.toml`, `environment.yml`, CI). Never call bare `python`: use the project's runner (`uv run …` by default, `conda run -n <env> …` for conda projects, `poetry run …` for poetry). In a uv project, manage dependencies with `uv add` / `uv remove` / `uv sync`, not `pip`.

## Tracking layout

Under `.issueflows/`:

- `00-tools/` — reusable helper scripts; `README.md` is the index. Check it before writing a one-off helper, and add useful tools back.
- `01-current-issues/` — the focus issue only: `issue<N>_original.md`, `issue<N>_plan.md`, `issue<N>_status.md`.
- `02-partly-solved-issues/` — parked work. `03-solved-issues/` — finished work.
- `04-designs-and-guides/` — durable design docs; `this-project.md` is the project brief.
- `05-epics/` — staged epic plans (`epic<N>_plan.md`).

- After each iteration, update `issue<N>_status.md` (done, current state, remaining work) with an explicit checkbox: `- [x] Done` when fully resolved, `- [ ] Done` otherwise. Other steps route files by that checkbox.
- Finished issues move to `03-solved-issues/`, unfinished ones to `02-partly-solved-issues/`.
- Before planning or building, read `04-designs-and-guides/this-project.md` if present and skim `04-designs-and-guides/` for relevant docs. Record non-trivial design decisions there (context, decision, alternatives, issue link).

## Commands

Invoke as `/iflow-<step>` or in chat as `iflow <step> [args]` (also `iflow-<step>` or `/iflow <step>`). A message that **starts with** one of these forms invokes the `iflow-<step>` skill with the trailing text as its arguments; plain `iflow` runs the dispatcher. Mid-sentence mentions are not invocations.

| Command | Purpose |
|---|---|
| `iflow` | Dispatcher: run the next of capture / plan / build / close. |
| `iflow-setup` | Get a project ready (uv, git, GitHub, scaffold). |
| `iflow-pick` | Choose an issue, branch, and capture it. |
| `iflow-plan` | Write the plan and stop for approval. |
| `iflow-build` | Implement the approved plan. |
| `iflow-pause` | Park unfinished work with resume notes. |
| `iflow-close` | Tests, bump, changelog trailers, commit, push, PR. |
| `iflow-cleanup` | After merge: default branch, pull, delete landed branches. |
| `iflow-run` | Hands-off runs under one up-front confirm. |
| `iflow-issue` | Create and shape GitHub issues. |
| `iflow-status` | Read-only overview of every issue. |
The core loop is `pick → plan → build → close → cleanup`. `/iflow` detects the focus issue's state and dispatches to the next of capture / plan / build / close; it never dispatches to any other command. Never skip the plan confirmation in `/iflow-plan` unless a hands-off mode was confirmed.

Issue labels can route `/iflow-pick`: `yolo` → `/iflow-run yolo`, `ops` → no-PR close (ops wins over yolo). A `publish` label makes `/iflow-close` bump the version and release after merge.

## Branch hygiene

- Work on an issue branch `<N>-<short-slug>`, never on the default branch.
- Before continuing a branch, run `git fetch --prune` and check ahead/behind against `origin/<default>`. PRs are **squash**-merged, so a merged branch looks "ahead" and is stale.
- An issue already under `02-partly-solved-issues/` or `03-solved-issues/` has a stale branch. Re-open it only on purpose with `/iflow-pick <N>`.

## Multi-repo workspaces

When the workspace holds several repos with their own `.issueflows/`, resolve the target repo first (`root:` / `repo:` hints, then `issue-flow agent resolve`, then the `issueflow-workspace.toml` default); ask when ambiguous. Pass `--repo <owner/repo>` to every `gh` call. Lifecycle state is per repository.

## Optional skills

- **caveman** — terse response style. **On by default here**: reply in caveman style from the first message of every session. Off with "stop caveman" / "normal mode". Code, commits, PRs, security warnings, and destructive-action confirmations are always normal prose.
- **grill-me** — relentless one-question-at-a-time planning interview. Off until the user asks ("grill me"). Off with "stop grilling".

## Knowledge graph

If `graphify-out/GRAPH_REPORT.md` exists, skim it before grepping. Run `graphify query` / `path` / `explain` only when `graphify-out/graph.json` exists. `/iflow-status graph` rebuilds the graph; nothing runs it automatically.


<!-- END issue-flow (managed) -->

## Using cellpy (for agents)

Coding agents that **call cellpy as a library** (e.g. a researcher’s small
GUI/app around cycling data) should read the usage chapter:

**[`docs/agents/index.md`](docs/agents/index.md)**
(site-root indexes: [`llms.txt`](https://cellpy.readthedocs.io/en/latest/llms.txt),
[`llms-short.txt`](https://cellpy.readthedocs.io/en/latest/llms-short.txt))

To wire Cursor or another MCP client (no Python in the chat), see
[`docs/agents/mcp.md`](docs/agents/mcp.md). Asked to
"install cellpy MCP and test it": follow that page's *Ask your agent to do
it* checklist — `cellpy mcp install --client cursor`, then
`cellpy mcp check --client cursor` proves the registered command answers
MCP (exit 1 = broken, with the reason); the user must restart Cursor after.
Ready-made paste prompts (MCP, load, batch, plot, ICA, …):
[`docs/agents/prompts.md`](docs/agents/prompts.md).

Quick facts:

- Product: Python library + `cellpy` CLI — not a hosted GUI server.
  Third-party CLI commands: `[project.entry-points."cellpy.cli_plugins"]`.
- Portable figure: `from cellpy.plotting.bundle import save_bundle` then
  `save_bundle(c, kind="cycles", path="cell.cfz")` (`summary`, `ica`, `dva`
  too). Needs the `plotting-mpl` or `batch` extra (`cellpy-figure` 0.1.0).
  A coauthor redraws the file with cellpy-figure, not cellpy.
- For local CSV and TXT layout hints, use `from cellpy.readers.csv_inspection import inspect_csv`.
  Inspect `inspect_csv(path).status` before suggesting a model. Keep reader and cell selection explicit.
- Entry: `import cellpy` then `c = cellpy.get(path, mass=..., instrument=...)`.
  `cell_name="SAL_010"` stores that name (empty cell, raw file, or `.cellpy`);
  it wins over the filename and is what a later `get` of the saved file
  reports. Omit it and the name stays the file stem. `get` consumes the
  keyword (not forwarded to the loader). `build_cellpy_file(..., cell_name=)`
  writes a file that opens with that name.
  For raw `.h5`/`.hdf5`, a set `instrument=` wins over native suffix auto-pick.
  Bio-Logic `.mpr` (`instrument="biologics_mpr"`) reads data-module versions
  0, 2 and 3. Version 3 is the version-2 record layout plus one byte before
  the data array. The longer EC-Lab 11.50 module header is still unread.
- Defaults profiles (#1248): without `cycle_mode=` / `nom_cap_specifics=`, a
  raw PEC/Neware/Maccor load is `full_cell` + absolute (mAh) nominal capacity
  (profile `cell`); other loaders `anode` + gravimetric (`material`).
  `config.defaults.profile = "material"` restores 2.3 for all. Missing
  nominal capacity (or mass/area the specifics need) ⇒
  `PlaceholderMetadataWarning`. Table: `cellpy.config.profiles`.
- Find by project + number range: `from cellpy import filefinder` then
  `filefinder.find_by_project("SAL", 10, 15, kind="cellpy")` (or `kind="raw"`).
  Uses `cellpydatadir` / `rawdatadir`; empty list if none match.
  MCP: `find_cells` (empty cellpy → `offer_raw`, no silent raw crawl;
  `kind=raw` lists raw and sets `needs_metadata`).
- Metadata peek (no frames): `cellpy.read_meta(path)` → dict with `cell` / `tests`.
- Cheap v9 manifest: `cellpy.peek(path)` → frame column lists, row counts,
  member sizes, summary `cycle_count` (parquet footers only).
- Partial v9 load: `cellpy.read_frames(path, frames=("summary",), columns=,
  cycles=)` loads only those frames (summary-only does not open steps/raw);
  pyarrow column projection and `cycle_num` row filter.
- Ingestion form fields: `cellpy.instrument_meta_schema(instrument)` → `fields` / `units`.
- Live/running test: `c.update()` re-reads only the new raw rows (incremental
  loaders) or reloads fully, returns `True` when frames changed; `False` if
  the raw file did not change on disk. Also works after `cellpy.get(".cellpy")`.
  Follow on an interval: `cellpy.utils.live.poll(c, interval=60, on_update=cb)`;
  batch: `b.refresh()` / `b.poll(interval=, on_update=)`.
- Full cell started with a discharge (tester counts `[D C][D C]…`):
 `cellpy.get(path, cycle_mode="full_cell", cycle_opening="charge")` renumbers
 so each cycle opens with a charge (lone leading D = cycle 1, CE `inf`).
 Default `None` = tester's counter; `"discharge"` mirrors. Stored in `.cellpy`;
 `update()` then full-reloads; `batch.load(..., cycle_opening=)` passes it on;
 streaming continuation / `chunk_rows` raise `ValueError` (#359).
- Combined CCCV steps (#312): `cellpy.get(path, cccv_split=True)` (or a list of
  step numbers) splits them into `charge` + `cv_charge` rows (`sub_step_num` 1
  and 2) and adds summary `cv_share` (%). Kept on the cell (`c.data.cccv_split`), in
  the `.cellpy` and by `update()`; not with `chunk_rows`. Separate CC and CV
  steps: `c.make_summary(calculate_cv_share=True)`.
- New raw file for the same test: `c.append_raw(files)` reads only files not
  yet recorded on the cell (name + size + mtime), continues cycles/time, and
  refreshes steps/summary from the new rows; matches `cellpy.get([f1, ...])`.
  Works after `cellpy.get(".cellpy")`; then `c.save(path)`. Returns appended
  names. A recorded file that changed raises `ValueError`. Files with
  different columns (PEC `[VarN]` variables) give the union, nulls where a
  file has none (also `build_cellpy_file` / `append_to_cellpy_file`, #1319).
- Many raw files / big cell (bounded memory, #1226):
  `from cellpy.readers.streaming import build_cellpy_file, append_to_cellpy_file`;
  `build_cellpy_file(files, "cell.cellpy", instrument=..., mode="continuation")`
  (`mode="campaign"` = one test per file, like `merge`) writes a v9 file without
  holding the merged raw (peak ≈ largest file; no `max_raw_files_to_merge` cap);
  `append_to_cellpy_file("cell.cellpy", files)` adds only unrecorded files and
  copies the stored raw row group by row group. Open big files with
  `cellpy.get(path, load_raw=False)` (steps/summary/meta; raw has 0 rows;
  `save` copies the raw member).
- Header-only raw file ⇒ `cellpy.exceptions.EmptyRawFile` (also `LoaderError`,
  `NoDataFound`, `OSError`). `build_cellpy_file` / `append_to_cellpy_file`
  take `skip_empty=True` (leave them out, warn) and `skipped=[]` (filled with
  the files left out).
- One huge PEC CSV: `passthrough_columns=[]` (with `instrument="pec_csv"`)
  keeps only core raw columns; steps/summary unchanged, peak ≈ 2–2.5× file
  (default ≈ 7.5×). A list keeps named extras. Same value for appends.
  Too big even so: `cellpy.get(path, instrument="pec_csv", chunk_rows=200_000)`
  reads it through the streaming builder. polars parses the CSV once into a
  temporary parquet spool (local files are read in place, not copied), then
  chunks of `chunk_rows` rows are folded in. A chunk can end inside a cycle
  or step: steps come from per-step statistics merged chunk by chunk
  (`cellpycore.step_stats`), so peak memory follows `chunk_rows`, not the
  longest cycle. The default `config.reader.chunk_engine =
  "stream"` (since 2.4.0b2, #1321; `"polars"` = spool engine, `"pandas"` =
  old pandas chunk parse, #1314) reads the csv in blocks with no spool and
  folds polars chunks (same file, ~2x faster for one big export; falls
  back to `"polars"` when its column types guess fails; a `"stream"`
  campaign build reads files biggest first and merges them in batches;
  `config.reader.build_read_workers = 2` reads two at a time, ~25%
  faster for more memory, default 1). The
  returned cell holds the full raw, steps, and
  summary, matching a whole-file `get` for one file (step mean/std within
  float rounding). Several files are one
  continued test, and `max_raw_files_to_merge` does not cap this path.
  `build_cellpy_file([f], out, instrument="pec_csv", chunk_rows=200_000)`
  (also `append_to_cellpy_file(..., chunk_rows=)`) writes the `.cellpy`
  without holding that raw (4.1 GiB synthetic export, core-only,
  `chunk_rows=200_000`: 59 s, 0.9 GiB peak RSS).
  `pec_csv` only. Another instrument, a `.cellpy` file, `step_kwargs`
  (`usteps`), `summary_kwargs` other than `find_ir`, or `cycle_opening`
  raises `ValueError`. Rows with no cycle number or cycles that go back ⇒
  `LoaderError`. Not a `batch.load` argument. Without `chunk_rows`, a local
  `pec_csv` file ≥ `config.reader.auto_chunk_mib` (256 MiB) is chunked
  automatically (`auto_chunk_rows`, 200 000) by `get`, `build_cellpy_file`,
  `append_to_cellpy_file` (so also `batch.load`); a refused file is read
  whole with a `UserWarning`; `auto_chunk_mib = None` turns it off. Big synthetic PEC files for
  tests/benchmarks: `benchmarks/synthetic_pec.py` (never commit big CSVs).
- Multi-cell PEC CSV (cells side by side, headers repeated, #827):
  `cellpy.get(path, instrument="pec_csv", cell="TestCell-03")` (or a
  position from 0) loads one cell, named after it; no `cell=` ⇒
  `ValueError`. All cells: `pec_csv.load_pec_csv_cells(path, mass=...)` →
  `{name: CellpyCell}`; names: `pec_csv.list_pec_csv_cells(path)`. The
  loader contract gives one `LoaderResult` per cell. Not with `chunk_rows`.
- External metadata (lab DB / BatBase): `c.fetch_meta("batbase", key=None,
  kind="cell_name")` pulls mass / area / nominal capacity / project onto the
  cell like a journal row and records `c.external_links["batbase"]`;
  unreachable source ⇒ `()` and no change (`strict=True` raises). Sources:
  `cellpy.readers.metadata_sources.names()`; the BatBase adapter is in
  `cellpy-connectors`. No filename needed when the source knows the files:
  `cellpy.get(source="batbase", key="SAL_010", kind="tag")` opens the
  record's file pointers (`filefinder` only as fallback);
  `batch.from_source("batbase", "SAL_010")` does the same for a whole tag.
  Raw pointers with `size`/`mtime` stay on `external_links[src].file_refs`;
  `update()` / `refresh()` skip the remote `stat` while they match what was
  loaded (`force=True` or a differing value → stat/reload as usual).
  Other way (#1438): `c.push_meta("batbase", dry_run=True)` shows, and without
  `dry_run` sends, which files the cell was loaded from; only on this call.
  `b.push_meta("batbase")` → `{label: MetaRecord | exception}`. A source
  without `register(record)` ⇒ `MetadataPushNotSupported` (BatBase today).
 Stored share URIs (`smb://…`) → local mount per machine:
 `CELLPY_URI_MAP="smb://lab-share/pec=/mnt/pec;…"` (or `config.paths.uri_map`;
 env wins, longest whole-segment prefix). Opens the mapped path; `files`
 keeps the stored URI; unmapped unsupported scheme ⇒ `ValueError` naming it.
- Remote `scp://` / `sftp://` / `ssh://` short names: a `Host` alias in
  `~/.ssh/config` is rewritten at connect time to `HostName` (plus `User`,
  `Port`, and `IdentityFile` when `CELLPY_KEY_FILENAME` / `CELLPY_PASSWORD`
  are unset). The path string stays the alias. `Include` is followed;
  `ProxyJump` / `ProxyCommand` are not. Diagnose with
  `cellpy.utils.helpers.check_connection(uri)`. (#687)
- Frames: `c.data.raw` / `.steps` / `.summary`; columns via `c.schema.*`.
  After a raw load, each cycle's raw capacity starts at 0. A forgotten tester
  reset that 1.x plotted as doubled capacity is rebased on load for every
  loader; a `UserWarning` names the columns and how many cycles carried over
  (#989). `.cellpy` files written by cellpy ≤ 2.1.5 keep the un-rebased raw;
  regenerate them from raw (`batch.load(..., force_raw_file=True)`).
  A counter that the tester zeroes once inside a cycle and that counts nothing
  more there keeps its value; if it counts on, cellpy only warns
  (`ResetGranularityWarning` names cycle and data point). Not for PEC csv.
- One step versus time: `c.get_step_data(cycle=1, step="charge", pick=0)` →
  `time` (from 0; `time_start=None` = raw test time), `potential`, `current`,
  `step_time`, `test_time`, ids. `step` = exact type, `"ocv"`, step number or
  a list; `pick` = one of the matching steps per cycle (#155).
- Opt-in SOC: `c.add_soc()` adds `soc_start` / `soc_end` and `ah_balance_*`
  (Ah) on the summary from per-cycle charge−discharge vs `nom_cap_abs`
  (default anchor `first_full_state`; resets per `test_id`).
  `carry_across_tests=True` is one Ah window in summary row order, anchored
  once (no re-zero on a later capacity check). A numeric `anchor=` is that
  window's starting Ah (manual override; pass the previous cell's last
  `ah_balance_end` when cells stay separate). Continuation files are already
  one `test_id`. Raw capacity is unchanged. Not in default `make_summary`.
  Long campaigns drift: `reanchor="deep_discharge"` (or `"full_charge"`,
  `[(test_id, cycle), ...]` — never bare cycles — or an RPT recipe /
  `"rpt:<name>"`) resets at more points, with knobs `reanchor_fraction` /
  `_reference` (`nominal`/`previous`/`rolling`) / `_min_gap` / `_state`;
  the correction per anchor is `ah_balance_reanchor_offset`. Default
  `reanchor=None` anchors once (#1276).
- Opt-in step-jump IR (#313): `c.add_step_ir()` or
  `make_summary(calculate_ir=True)` estimates ohms from the potential and
  current jump between a charge/discharge (including CV/taper) and the
  neighbouring rest (`rest` / `ocvrlx_*`). Steps get `ir_start` / `ir_end`;
  the summary gets `ir_{start,end}_{charge,discharge}` plus relaxation and
  open-circuit potentials. Default `make_summary` is unchanged, and so are
  `ir_charge` / `ir_discharge` from `find_ir`.
- Opt-in pulse DCIR (#1292): `from cellpy.utils.dcir import pulse_resistance`
  then `pulse_resistance(c, times=(10.0, 30.0), min_rest=60, max_pulse=60)`
  → one row per rest-then-pulse step: `r_first`, `r_<t>s`, `censored_<t>s`
  (pulse ended or went CV before t), `r_end`, `v_rest_end`, `i_pulse`, in Ω
  from the rest-end voltage. Raw-row based; `add_step_ir` is step-table based.
  HPPC: `soc=True` adds `soc` (%) before each pulse, `area=True` (or cm²) adds
  `r_*_areal` (Ω cm²). Select the HPPC cycles (`cycles=[3]`) and lower
  `min_rest` for 40 s rests. Default SOC assumes the selection spans full to
  empty; else pass `capacity=` (Ah) and `soc_start=` (%).
- GITT: `from cellpy import gitt` then `gitt.pulses(c, cycles=5,
  radius=1.8e-6)` (radius in m) → one row per pulse: `capacity` (Ah), `v_eq`
  (last rest voltage before it), `diffusivity` (m²/s), `d_over_r2` (also
  without `radius`), quality columns `t_over_tau`, `r_squared`, `n_fit`,
  `rest_drift`. Current-based, needs rests ≥ `min_rest` (300 s) on both sides.
- Clean raw data (#1436): `c.clean.remove_spikes(threshold=0.05, column=None,
  window=5)`, `c.clean.interpolate(every=10)`, `c.clean.downsample(every=60)`
  (seconds) each return a **new** cell with remade steps/summary; the original
  raw stays in memory. `c.history()` (recipe), `c.is_original()`,
  `c.revert_to_original()` (new cell). `update()` / `append_raw()` add rows to
  the original and apply the recipe again. `save()` on a cleaned cell raises:
  revert, or `save(path, only_processed=True)` under a new `.cellpy` name (that
  file has no original raw: no revert, update or more cleaning). `merge`,
  `reset_counters_at` and `cycle_opening` go before cleaning.
- Pulse loop that never resets the counter (#1297): opt-in
  `c.reset_counters_at(cuts=[(test_id, cycle_num, step_num[, visit])],
  columns=("discharge",))` restarts the raw capacity and energy counters at
  0 at each named step visit (all visits unless `visit`, from 1), rewrites
  raw in place, rebuilds steps/summary (`refresh=True`) and warns
  `CounterResetWarning` with totals before → after. Stored in
  `c.data.counter_resets` and v9 `meta.json`. `update()` re-applies them to
  the cycles it reads again (`reapply_counter_resets=False` or
  `config.reader.reapply_counter_resets = False` drops them, with a warning).
  A new `cellpy.get` of the raw does not: `c.apply_counter_resets(records)`.
- Opt-in energy (#1291): `c.add_energy_columns()` or
  `make_summary(calculate_energy=True)` adds `charge_energy` /
  `discharge_energy` (raw energy unit), `potential_{charge,discharge}_mean_cw`
  (E/Q in V), `energy_efficiency` and `voltage_efficiency` (discharge over
  charge, %, every `cycle_mode`) and `potential_hysteresis_cw` (V). Uses the
  raw energy counters, else integrates V dQ from raw rows. Zero direction ⇒
  NaN. `steps.potential_mean` is a plain row mean, not E/Q.
- Opt-in rated check-ups: `checkup_readings(c, rates=("3c4", "c4", "c20"))`
  matches peak step `c_rate` within absolute `rate_tolerance` (default `0.05`)
  and returns `capacity_c4`-style names (`cellpy.utils.rate_token` /
  `rate_match`). Default `rates=None` unchanged; `cycle_policy="balanced"`
  still available for single-series. `checkup_readings` is the last cycle
  only. A reference performance test is the lifetime series, rates are
  absolute C, and the recipe is an argument (`fetch_meta` does not load it):
  `from cellpy.utils.rpt import find_slow_cycles, plot_rpt, rpt_values` then
  `find_slow_cycles(c, discharge_rate="c20", temperature=25)`,
  `c.get_cap(rpt="c20_25c")` (roles with `curves=True`),
  `c.get_cycle_summary(rpt="c20_25c")` (member rows, `rpt_block`),
  `rpt_values(c, "c20_25c")` (one row per checkup),
  `plot_rpt(c, "c20_25c")` (capacity vs cycle, blocks marked;
  `cellpy[plotting-mpl]`). `get_summary` was removed in 2.4 (use `c.data.summary`).
- Example data: `from cellpy.utils import example_data` → `example_data.raw_file()`.
- EIS inside a cycling file (Bio-Logic Modulo Bat): `from cellpy import eis`
  then `eis.get_eis(c)` → one row per frequency (`spectrum`, `frequency` Hz,
  `z_real`, signed `z_imag` Ohm) and `eis.get_eis_spectra(c)` → one row per
  sweep (cycle, step, state before, model-free numbers). Such steps get step
  type `eis`. No fitting: `cellpy.exporters.to_eis_arrays(c, spectrum=1)` →
  `(frequencies, z)` for impedance.py / pyimpspec; `to_eis_csv(c, folder)`.
  EIS-only files and spectra from another instrument are not read yet.
- PyBaMM: `from cellpy.exporters import ...`, all in PyBaMM's units and signs
  (discharge current positive): `to_pybamm_drive_cycle(c, cycles=2)` → array
  (s, A) for `pybamm.step.current(...)`; `to_pybamm_steps(c, cycles)` → one
  tuple of step texts per cycle, read from the data (a guess at the protocol);
  `to_pybamm_experiment(c, cycles, **kwargs)` → `pybamm.Experiment` (the only
  one that imports pybamm); `to_pybamm_data(c, cycles)` → frame (`Time [s]`,
  `Current [A]`, `Voltage [V]`, `Discharge capacity [A.h]`, `Cycle`, `Step`);
  `to_pybamm_ocp(half_cell, cycle, direction, stoichiometry=(start, end))` →
  array (stoichiometry, V).
- ICA/DVA: `from cellpy import ica` then `ica.dqdv(c)` / `ica.dvdq(c)`.
  Recipe: `opts = ica.IcaOptions(...)` then `options=opts` (or one-off kwargs).
  Noisy voltage: `increment_method="hist"` bins the measured charge
  (`voltage_resolution` = bin width, default 5 mV) instead of differentiating.
  Plot: `from cellpy.plotting import ica_plot, dva_plot`.
  Multi-cell: `collect_ica(batch, options=opts, cycles=...)` — same recipe.
  A cell with no cycle curve is skipped: `UserWarning` names it, and
  `meta.cells_included` / `meta.cells_skipped` record who stayed and who
  dropped (`collect_dva` too). `dqdv` / `dvdq` on that cell alone still raises.
  Peaks: `fit = ica.fit_peaks(c, cycles=..., direction="charge")` (needs
  `cellpy[fit]`) → `fit.peaks` (center, area, fwhm + `_se`), `fit.report`
  (`n_peaks`, `identifiable`, `restarted`), `fit.curves`. Fits Q(V), not
  the smoothed dQ/dV, by default (`domain="dqdv"` for that); finds the peak
  count unless `n_peaks=`; follows peaks from `reference_cycle=`.
  Silicon half-cell: `ica.fit_silicon_delithiation(c, cycles=...)` (Huld et
  al. 2023, #889) → `.phases` (capacity, share per phase I/II), `.report`
  (`capacity_model`, `reservoir`, `at_bound`); `zero_at_start=True` fits
  the function minus its value at the first voltage.
  How-to: [`docs/guides/ica.md`](docs/guides/ica.md).
- Batch: `batch.load(name=..., project=...)`; `executor="threads"` speeds up
  reopening local `.cellpy` files (first remote load stays serial on the wire).
  `progress=None` auto-shows tqdm (TTY / Jupyter); `False` off.
  An existing `cellpy_batch_<name>.json` in cwd/`journal_dir` is reused and
  the db is not re-read (warns when db args were passed);
  `allow_from_journal=False` rebuilds from the db. A configured `db_cols`
  header missing from the sheet warns once (values become empty).
  After load: `b.summaries`, `b.cells[label]`, `b.plot()`, `b.result.report()`.
  Text in the cellpy_db `group` column becomes journal `group_label` (default
  legend for `summary_collector(..., group_it=True)`); `custom_group_labels=`
  still overrides. Numeric group ids stay unlabeled.
  `b.plot(ir=True, direction="discharge")` uses `ir_discharge`, or `ir_charge`
  with a warning if that column is missing. A normal `cellpy.get` /
  `batch.load` summary includes those columns (`find_ir=True`).
  `summary_collector(b, family=...).plot()` puts charge and discharge of one
  quantity in the same panel. Both on that panel: charge solid, discharge
  dashed. Charge and Discharge buttons hide that direction (click again to
  show it). The series legend still hides the whole series. Only one of
  them: solid line, no Direction buttons. `combine_directions=False` gives
  one facet per variable.
  First rest (the wetting hold) for a batch:
  `from cellpy.collect import first_rest_collector` then
  `first_rest_collector(b).plot()`. One curve per cell: the earliest step
  whose type is exactly `rest` (`ocvrlx_*` is not that step). X defaults to
  `step_time`; `plot(x="test_time")` switches. `backend="matplotlib"` needs
  `cellpy[plotting-mpl]`; the plotly default needs `cellpy[batch]`. A cell
  with no rest is skipped and named in a `UserWarning`
  (`meta.cells_skipped`). One cell: `c.get_first_rest()`.
  Any step type: `step_type_collector(b, step_type="charge").plot()`. It and
  `get_first_rest` take `step_type=` (a type in `c.list_of_step_types`, several, or
  `"ocv"` = both `ocvrlx_*`; the earliest of them is the first) and
  `all_steps=True` (every such step, numbered in `step_order`).
  `step_type=("rest", "ocv")` = first hold whatever its label;
  `plot(color="cycle_num")` colours by cycle.
  `mark_as_bad` is a session flag (unknown cell name → `ValueError`); `drop` /
  `drop_cells_marked_bad` remove now
  (plot/summaries work without `update()`). `save()` then next `load` (default
  `drop_bad_cells=True`) drops marked cells before update. Journal JSON has a
  top-level `version` (missing means 1; this cellpy writes 1). Missing raw files
  (filefinder miss) mark the cell `FAILED` and warn; see `b.result.report()`.
- In-memory batch: `from_cells({label: cell})` takes cells, not paths — a
  non-cell value raises `ValueError` naming the offending keys. When
  `collect_summaries` leaves a cell out (no summary, or filtered away) it
  warns and names it; `collection.meta.cells_included` is authoritative.
- Persist: `c.save("out.cellpy")`, `c.to_csv("out_dir")`.
    Collected figure bytes: `collection.to_image("png")` / `cellpy.plotting.write_image(fig, "svg")` (needs `cellpy[batch]` / kaleido). Matplotlib plots need `cellpy[plotting-mpl]` (#937).
- A v9 `.cellpy` reopen restores `c.cellpy_units` from `meta.json`.
  `cellpy.get(..., units={...})` still overrides those keys afterwards.
  `raw_units` round-trip is unchanged (#1256).
- Prefer schema-resolved names over hard-coded 1.x header strings.
- When changing public get/save/schema/CLI surface, update
  `docs/agents/index.md` and this section in the same PR.

## Local toolchain

Day-to-day: `uv sync`, then `uv run pytest` / `uv run pytest -m essential` /
`uv run cellpy …`. Do **not** use conda for local pytest unless the issue is
specifically conda-forge install, `environment*.yml`, or scheduled CI conda
jobs. That overrides the generic issue-flow "if conda is documented" block
above. Detail: `.issueflows/04-designs-and-guides/this-project.md`.

## Cursor Cloud

Default branch is `master`. For Cursor Project agents, use the Project multi-repo
env (primary `cellpy-core`, CreateAgent `base_branch=main`), then create the
feature branch from `origin/master` here. Do not use architecture-plan–primary
envs for pushes to this repo (org token 403). Placement detail lives in the
Project store doc `docs/cloud-agent-placement.md`.

## Cursor Cloud specific instructions

Environment is already provisioned on cloud VM startup: `uv` (on PATH via
`~/.local/bin`), the `mdbtools` system package (needed to read Arbin `.mdb`/`.res`
files on Linux), and the startup update script runs `uv sync`, which installs
Python 3.13 and the project + `dev` dependency group from `uv.lock` (`cellpycore`
resolves from PyPI). No manual install is normally needed.

- **Product:** `cellpy` is a Python library + `cellpy` CLI for battery/cell cycling
  data (no web/GUI server; `cellpy serve` only launches Jupyter). There is nothing
  long-running to "start" — you exercise it via the CLI or by importing the library.
- **Run everything through `uv run`** (e.g. `uv run cellpy ...`, `uv run pytest`,
  `uv run python ...`, `uv run issue-flow …`) so the `.venv` interpreter and deps
  are used. The `issue-flow` CLI is in the `dev` dependency group (no separate
  `uv tool install` needed after `uv sync`). Standard commands are in
  `CONTRIBUTING.md`, `.github/workflows/ci.yml`, and `pyproject.toml`.
- **Tests:** `uv run pytest -m essential` is the fast CI merge gate. Plotting tests
  run under `MPLBACKEND=Agg` (no file `--ignore` in Tier 1 / scheduled / release).
  Full suite is `uv run pytest` (default `addopts` deselects slow/local/unfinished
  markers).
- **Lint/format:** `uv run flake8 src/cellpy` and `uv run black --check src/cellpy` (line
  length 120). These are not wired into the Tier-1 CI gate, and the repo currently
  has pre-existing `black` reformat suggestions and some `flake8 F821` findings —
  do not treat those as regressions from your change.
- **Build:** `uv build` (hatchling; version derived from git tags via
  `uv-dynamic-versioning`, so a shallow/tagless checkout reports a `0.0.0`-style dev
  version — harmless for dev).
- **CLI smoke check:** `uv run cellpy setup --silent` then `uv run cellpy info --check`.
  `cellpy setup` writes a runtime `.env_cellpy` and a user `cellpy.toml`
  (legacy installs may still have `~/.cellpy_prms_*.conf`) and creates any
  missing configured local folders (remote path URIs are skipped) — these
  are local runtime files, do not commit them.
- **Example data** (`cellpy.utils.example_data`, e.g. `raw_file()`) downloads small
  fixtures from GitHub on first use, so those helpers need network access.
- **Dual-repo dev** with a sibling `../cellpy-core` checkout is optional (see
  `CONTRIBUTING.md`): `uv sync --no-sources` then `uv pip install -e ../cellpy-core`.
  The default `uv sync` uses the PyPI `cellpycore` pin and is sufficient for most work.
