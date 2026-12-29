# cellpy tests

## Settings used by the tests

The tests do not read your own cellpy settings. [`_isolated_config.py`](_isolated_config.py)
gives the test run an empty, temporary home folder and removes the `CELLPY_*` environment
variables, so `cellpy.toml`, an old `.cellpy_prms_*.conf` and `.env_cellpy` in your home
folder have no effect (#242). The start of the pytest output says which settings are used.

To run the tests with a config file of your choice (`.toml` or `.conf`), name it in
`CELLPY_TEST_CONFIG`:

```bash
CELLPY_TEST_CONFIG=my_settings.toml uv run pytest          # Linux and macOS
$env:CELLPY_TEST_CONFIG="my_settings.toml"; uv run pytest  # Windows PowerShell
```

Many tests check values that follow from the packaged defaults, so expect failures with
other settings. A `cellpy.toml` in the repository folder, or in a folder above it, is a
project file and is still read.

## Golden fixtures

Characterization and parity oracles for cellpy 2 Stage 0 live under
[`data/goldens/`](data/goldens/). Files there are **committed snapshots** — regenerate
them only with:

```bash
uv run python dev/regenerate_goldens.py
uv run python dev/regenerate_goldens.py --verify   # assert byte-identical re-runs
```

Never edit golden files by hand; review diffs intentionally when re-running the script
after an expected behaviour change.

The ``date_time`` column is compared with ``pytest.approx`` (1 µs absolute tolerance in
epoch nanoseconds) because parquet round-trip can differ by 1 ns across platforms; all
other summary columns must match exactly.

### Layout

| Kind | Path pattern | Format |
|------|--------------|--------|
| DataFrame snapshot | `data/goldens/<suite>/<name>.parquet` | parquet (`index=False`, pyarrow) |
| Scalars / metadata | `data/goldens/<suite>/<name>.json` | UTF-8 JSON, sorted keys |

Legacy fixture locations are unchanged: `../testdata/` (raw instrument inputs),
[`fixtures/`](fixtures/) (older JSON helpers).

### Config stack (`test_config.py`, issue #452)

Parallel pydantic-settings package under `cellpy/config/` — not wired into legacy
`prms` yet (#453). Essential gate:

- `test_config_inventory_parity` — field defaults match #430 inventory (minus SQL→secrets)
- `test_units_defaults_match_cellpycore`
- `test_config_override_fixture` / `test_secrets_read_legacy_env`

Full loader/precedence/migrate coverage: `uv run pytest tests/test_config.py`.

Philosophy (loader-free core vs loaderful cellpy): see
[`cellpy-core/.issueflows/04-designs-and-guides/test-data-and-fixtures.md`](../../cellpy-core/.issueflows/04-designs-and-guides/test-data-and-fixtures.md).

### Adding a suite

1. Register a function with `@register_golden_suite("my_suite")` in
   [`dev/regenerate_goldens.py`](../dev/regenerate_goldens.py).
2. Add tests that read from `tests/data/goldens/my_suite/` (skip if files missing).
3. Document the suite in [`data/goldens/README.md`](data/goldens/README.md).

## File-format compatibility matrix (Stage 3.16 / #573)

Release-contract suite: [`test_file_format_compat_matrix.py`](test_file_format_compat_matrix.py)
(all `@pytest.mark.essential`). Asserts read v8/v9, write v9/v8, default reject of
v&lt;8 (message names `cellpy convert` on 1.x), convert rewrite escape, and v8→v9
value parity. Deeper HDF5 characterization stays below.

## Cellpy-file characterization (Stage 0.2)

HDF5 load/save behavior is locked in [`test_cellpy_file_roundtrip.py`](test_cellpy_file_roundtrip.py)
before the cellpy-file module extraction. The primary v8 oracle is the committed fixture
`../testdata/hdf5/20160805_test001_45_cc_v8_with_fids.h5` (built from the canonical Arbin
`.res` with populated fid table).

Regenerate that file only when v8 **write** semantics change intentionally:

```bash
uv run python -c "
from pathlib import Path
from cellpy import cellreader
res = Path('testdata/data/20160805_test001_45_cc_01.res')
out = Path('testdata/hdf5/20160805_test001_45_cc_v8_with_fids.h5')
c = cellreader.CellpyCell()
c.from_raw(res); c.mass = 1.0; c.make_step_table(); c.make_summary(); c.save(out)
"
```

Three tests are marked `@pytest.mark.essential` (v8 round-trip, limits-prefix trap,
`max_cycle` selector). Legacy version matrix and corrupt-file tests run in the full suite only.

```bash
uv run pytest tests/test_cellpy_file_roundtrip.py -v
```

## Configuration characterization (Stage 0.3)

`prms` / `prmreader` / `cellpy setup` behavior is locked in
[`test_prms.py`](test_prms.py) with helpers in [`prms_support.py`](prms_support.py).
The frozen `EXPECTED_PRMS_INVENTORY` tuple list is the Step 2 pydantic parity contract —
update it intentionally when dataclass defaults change.

Five tests are marked `@pytest.mark.essential` (inventory, full-section round-trip,
precedence, OtherPath coercion smoke, `.env_cellpy` pickup). Non-dry-run `cellpy setup`
dir/file creation lives in [`test_cellpy_cmd.py`](test_cellpy_cmd.py) (full suite only).

Code defaults are authoritative when they differ from
`cellpy/parameters/.cellpy_prms_default.conf` (e.g. `Materials.cell_class` is `Li-Ion` in
code, `LIB` in the template YAML).

```bash
uv run pytest tests/test_prms.py -v
```

## Unit-handling characterization (Stage 0.4)

Legacy↔cellpycore converter parity and registry-interop groundwork live in
[`test_unit_handling_stage0.py`](test_unit_handling_stage0.py) with helpers in
[`unit_parity_support.py`](unit_parity_support.py). Golden floats mirror
`cellpy-core/tests/test_units_converters.py` (hand-computed oracles, not parquet).

Four tests are marked `@pytest.mark.essential` (gravimetric / areal / absolute
`get_converter_to_specific` parity plus gravimetric `nominal_capacity_as_absolute`).
`test_cellpy_and_cellpycore_quantities_interoperate` is a strict `xfail` until unit-plan
Phase 1 unifies pint registries (`architecture-plan/unit-handling-cellpy2-plan.md`).

cellpy-core STEP-12 pint-optional guard is already covered in the sibling checkout:
`cellpy-core/tests/test_units_optional.py` and `test_units_converters.py` (issue #40) —
no core changes required for Stage 0.4 unless that preflight regresses.

Update `GOLDEN_*_CASES` in `unit_parity_support.py` intentionally when converter math
changes on either side.

```bash
uv run pytest tests/test_unit_handling_stage0.py -v
```

## Value-parity oracle (Stage 0.7)

Legacy↔native column comparison through `cellpycore.legacy.mapping` lives in
[`parity.py`](parity.py) (`assert_value_parity`) with pipeline helpers in
[`parity_support.py`](parity_support.py). Trivial-pass bridge tests are in
[`test_value_parity.py`](test_value_parity.py) (raw / steps / summary on the canonical
Arbin `.res`, including `{col}_{mode}` specific summary columns).

Pass explicit exception column names (legacy or native) when a mapped column is
allowed to differ; unlisted mismatches always fail.

```bash
uv run pytest tests/test_value_parity.py -m essential
```

## Incremental-update golden equality (L6, #778)

[`test_incremental_update.py`](test_incremental_update.py) loads a truncated head of
`testdata/data/neware_uio.csv`, appends the tail through
`CellpyCellCore.update_core_data`, and asserts `raw` / `steps` / `summary` equal a
single full `cellpy.get` (all columns, order-insensitive, dtype-insensitive). Helpers in
[`incremental_support.py`](incremental_support.py); `incremental_update` is a test-side
prototype of the future `CellpyCell.update()` (L3, #164) — it also re-applies the
cellpy-side summary extras and scaled columns.

Cut points are derived from the full step table (mid-step, step end, cycle end).
Gap-append mid-step (cellpy/cellpy-core#148) and empty-tail no-op
(cellpy/cellpy-core#147) pass on `cellpycore>=0.2.6`.

```bash
uv run pytest tests/test_incremental_update.py
```

## `essential` marker

Fast smoke tests — read → step table → summary pipeline and cellpy/cellpy-core parity —
are marked `@pytest.mark.essential`. Run them locally with:

```bash
uv run pytest -m essential
```

Tier 1 CI runs the same subset on every PR to `master`. See
[`.issueflows/04-designs-and-guides/ci-tiers.md`](../.issueflows/04-designs-and-guides/ci-tiers.md)
and [`.github/workflows/ci-scheduled.yml`](../../.github/workflows/ci-scheduled.yml) for the
full conda/platform matrix (weekly + manual).

## Running the full suite

See [`.issueflows/04-designs-and-guides/testing-and-coverage.md`](../.issueflows/04-designs-and-guides/testing-and-coverage.md).

```bash
uv run pytest
```

Default `addopts` in `pyproject.toml` deselects slow/local/unfinished markers.
