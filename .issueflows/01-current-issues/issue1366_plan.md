# Issue #1366: Stage 6 P1, one loading boundary — plan

Status: **waiting for approval.** Step 1 merged (#1364).

## What `from_raw` gets from the legacy shell today

Single file (#560 Phase C): raw comes from `harmonize(parse())`, but the
legacy `DataLoader.loader()` still runs, reusing the cached parse, to build the
`Data` shell. From that shell `from_raw` takes:

| Item | Where it comes from now | Home after P1 |
|---|---|---|
| raw frame | `harmonize(parse())` (single file), `loader()` + `to_native` (multi-file) | `LoaderResult.raw` |
| raw units | `loader_class.get_raw_units()` via `_set_raw_units` | `LoaderResult.raw_units` |
| start time, test id, channel, creator, schedule file | attributes the loader parks on `Data`, copied by `_route_loader_meta_to_boxes` | `LoaderResult.test_meta` (draft; fields exist in core `TestMeta`) |
| `FileID`, `loaded_from`, `raw_data_files` | `AtomicLoad.generate_fid` inside `loader()` | stamped by the framework |
| provenance (`uuid`, `source_*`, `loaded_datetime`) | `from_raw` | unchanged (framework) |
| `raw_limits` | `loader_class.get_raw_limits()` at `set_instrument` | unchanged for now (loader class attribute; not in the contract) |
| pre/post processor hooks | `loader(pre_processor_hook=…)`, then `post_processor_hook(data)` | pre hook passed to `load()` as a kwarg; post hook applied to the built `Data`, as now |

So `load()` must return the metadata too before `from_raw` can stop calling
`loader()`.

## Steps (one PR each)

1. ~~Face over every legacy loader (#1364).~~
2. **Face fills the draft `TestMeta`.** `LegacyLoaderAdapter.load()` runs
   `parse()` and then the legacy `loader()` on the same `DataLoader` instance
   (the parse cache means one vendor read, as in `from_raw` today). It copies
   the file-known fields into `TestMeta`: `start_datetime`, `tester_id`
   (`test_ID`), `channel` (`channel_index`), `creator`, `schedule_file_name`.
   No provenance fields (the conformance kit checks that). Built-ins also
   become reachable by name through `registry.find_loader(instrument=…)`; a
   plugin cannot shadow a built-in name (warn and keep the built-in). Suffix
   routing stays plugin-only for now, because four built-ins share `.csv`.
3. **`from_raw` through `load()`, behind a switch.** New private
   `CellpyCell._from_raw_via_contract(files, …)`: for each file, resolve
   `OtherPath` to a local path (same copy rules as `AtomicLoad`, including
   `refuse_copying`), call `load()`, stamp `FileID` and provenance, and merge
   continuation files on **native** column names. That covers single and
   multi-file, so the two raw dialects become one (most of X1 #1371).
   Switch: `config.reader.use_loader_contract`, default **off** in this PR.
   Tests run the loader goldens, `test_loader_port_parity.py`,
   `test_slim.py` and the multi-file / `append_raw` tests with the switch
   on and off.
4. **Flip the default on**, keep the switch one release as the emergency
   off-switch (like `use_harmonized_raw`). Remove `_try_harmonized_raw_frame`
   and the multi-file `loader()` + `to_native` path when the switch goes
   (2.5, with P4b planning).

## Out of scope

Porting loaders (P2/P3), `get` signature changes, `native_schema=False`
inventory (X1 part 2), database loaders' query path (they keep using the
face; `source` is the test name).

## Risks

- Multi-file merge on native names must give the same frame as today's
  legacy-name merge plus `to_native`; X1's oracle (one-file vs multi-file of
  the same fixture) and the existing multi-file goldens guard it.
- `custom` and `arbin_sql_h5` have non-monotone `datapoint_num` today; the
  framework must not start rejecting them in step 3 (the conformance kit is a
  test-time check, not a runtime one).
- Remote files: the copy-to-temp step moves from `AtomicLoad` to the
  framework; `refuse_copying` and the #901/#902 behaviours must hold.

## Decision asked

Roll out step 3 behind a default-off switch and flip it in a separate PR
(recommended), or switch over directly in step 3.
