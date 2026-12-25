# Writing an instrument loader

cellpy can load data from an instrument it has never heard of, from a package
you maintain yourself. Your loader imports nothing from cellpy and inherits
from no cellpy class — it just has to have the right shape.

## The shape

```python
from pathlib import Path


class MyCyclerLoader:
    # How the registry finds and routes to you.
    name = "mycycler"                 # unique loader id
    instrument = "mycycler"           # instrument family
    supported_suffixes = (".mcx",)    # lowercase, dotted

    def can_load(self, source: Path) -> bool:
        """Cheap sniff — suffix or magic bytes. Must not parse the file."""
        return Path(source).suffix.lower() in self.supported_suffixes

    def load(self, source: Path, *, instrument_config=None, **kwargs):
        """Return one LoaderResult per test in the file — always a tuple."""
        ...
```

Two rules catch most mistakes:

- **`load()` always returns a tuple**, even when the format holds a single
  test (return a 1-tuple). Callers get one unpacking path, and a format that
  later grows multi-test support does not break its consumers.
- **Fill only what the file knows.** cellpy stamps provenance — where the file
  came from, when it was read, what identity it was given — because your loader
  is not in a position to know it. A draft `TestMeta` arriving with
  `source_uri` set is a contract violation and the conformance kit rejects it.

Failures are exceptions, never partial results: raise `LoaderError` (wrapping
whatever the vendor parser threw) rather than returning an empty tuple. For a
file that you can read but that has no data rows, raise `EmptyRawFile` (a
`LoaderError`), so that `build_cellpy_file(..., skip_empty=True)` can skip it.
`harmonized_result`, below, does this for you.

## The short way: declare the columns, let cellpy harmonize

Most formats are "a table with vendor column names". Then you do not have to
rename and cast anything yourself: read the table, declare which vendor column
is which native column, and hand both to `harmonized_result`. This is how the
built-in loaders work (since cellpy 2.4).

```python
from pathlib import Path

import polars as pl
from cellpycore.metadata.models import TestMeta
from cellpycore.units import CellpyUnits

from cellpy.exceptions import LoaderError
from cellpy.readers.instruments.declarations import LoaderDeclarations
from cellpy.readers.instruments.porting import harmonized_result

DECLARATIONS = LoaderDeclarations(
    column_map={
        "Rec": "datapoint_num",
        "Time_s": "test_time",
        "Cycle": "cycle_num",
        "Voltage_V": "potential",
        "Current_A": "current",
    },
    passthrough={"Timestamp": "date_time"},  # parsed into epoch_time_utc
    datetime_kind="string",
    raw_units=CellpyUnits(current="A", voltage="V", time="sec"),
)


class AwesomeCyclerLoader:
    name = "awesomecycler"
    instrument = "awesomecycler"
    supported_suffixes = (".awe",)

    def can_load(self, source: Path) -> bool:
        return Path(source).suffix.lower() in self.supported_suffixes

    def load(self, source: Path, *, instrument_config=None, **kwargs):
        try:
            vendor = pl.read_csv(source, separator=";")
        except Exception as exc:
            raise LoaderError(f"could not parse {source}: {exc}") from exc
        meta = TestMeta(start_datetime=vendor["Timestamp"][0])
        result = harmonized_result(self.name, source, vendor, DECLARATIONS, test_meta=meta)
        return (result,)
```

`harmonize()` renames, casts to the schema dtypes, parses the timestamp into
`epoch_time_utc` (`datetime_kind` says how it is written: `"string"`,
`"excel_serial"`, `"arbin_epoch"`, ...), drops undeclared columns with a
warning, and raises if a cast would empty a whole column. This exact loader is
run through the conformance kit in cellpy's own tests
(`tests/test_loader_guide_example.py`), on the sample file shown below.

The longer example that follows does the same work by hand, for formats where
you want full control.

## A worked example (by hand)

Say "AwesomeCycler" exports a semicolon-separated `.awe` file:

```text
Rec;Time_s;Timestamp;Voltage_V;Current_A;Cycle
1;0.0;2024-01-01 10:00:00;3.400;0.500;1
2;5.0;2024-01-01 10:00:05;3.412;0.500;1
3;10.0;2024-01-01 10:00:10;3.424;0.500;1
4;15.0;2024-01-01 10:00:15;3.436;-0.500;2
```

A conforming loader for it — no cellpy base class, just the vendor-column
mapping onto the native `RawCols` names:

```python
from __future__ import annotations

from pathlib import Path

import polars as pl
from cellpycore.config import default_schema
from cellpycore.metadata.models import TestMeta
from cellpycore.units import CellpyUnits

from cellpy.exceptions import LoaderError
from cellpy.readers.instruments.contract import LoaderResult

_SCHEMA = default_schema().raw


class AwesomeCyclerLoader:
    name = "awesomecycler"
    instrument = "awesomecycler"
    supported_suffixes = (".awe",)

    def can_load(self, source: Path) -> bool:
        return Path(source).suffix.lower() in self.supported_suffixes

    def load(self, source: Path, *, instrument_config=None, **kwargs):
        try:
            frame = pl.read_csv(source, separator=";")
        except Exception as exc:
            raise LoaderError(f"could not parse {source}: {exc}") from exc

        raw = frame.rename(
            {
                "Rec": _SCHEMA.datapoint_num,
                "Time_s": _SCHEMA.test_time,
                "Cycle": _SCHEMA.cycle_num,
                "Voltage_V": _SCHEMA.potential,
                "Current_A": _SCHEMA.current,
            }
        ).with_columns(
            pl.col(_SCHEMA.datapoint_num).cast(pl.Int64),
            pl.col(_SCHEMA.test_time).cast(pl.Float64),
            pl.col(_SCHEMA.cycle_num).cast(pl.Int64),
            pl.col(_SCHEMA.potential).cast(pl.Float64),
            pl.col(_SCHEMA.current).cast(pl.Float64),
            pl.col("Timestamp")
            .str.strptime(pl.Datetime, "%Y-%m-%d %H:%M:%S")
            .dt.replace_time_zone("UTC")
            .dt.epoch(time_unit="ns")
            .alias(_SCHEMA.epoch_time_utc),
        ).drop("Timestamp")

        raw_units = CellpyUnits(current="A", voltage="V", time="sec")
        test_meta = TestMeta(cell_name=source.stem, test_type="cycling")
        return (LoaderResult(raw=raw, raw_units=raw_units, test_meta=test_meta),)
```

Points worth calling out:

- Only the vendor columns that map onto a `RawCols` name get renamed and kept;
  anything else in the file is simply not selected. Cast every mapped column to
  the dtype the schema expects (`RawCols.dtype_map()` if you want to look it
  up rather than hard-code it) — `harmonize()` and the conformance kit are both
  strict about this.
- `epoch_time_utc` is int64 nanoseconds since the Unix epoch, UTC — not the raw
  `Timestamp` string and not a naive local time. Vendors that report local time
  need a timezone before `.dt.epoch(time_unit="ns")`.
- `raw_units` describes the units this loader actually emits (here plain SI:
  amperes, volts, seconds); cellpy converts from there, so get this right
  rather than pre-converting inside the loader.
- `test_meta` carries only what the file told you (a name, a type). No
  `source_uri`, no `loaded_datetime` — the framework fills those in once the
  file is on its way into a `CellpyCell`.

## Registering it

Declare an entry point; there is no registration call and no plugin API to
call into:

```toml
# your package's pyproject.toml
[project.entry-points."cellpy.loaders"]
awesomecycler = "my_package.loader:AwesomeCyclerLoader"
```

Install your package and cellpy finds it. Check with:

```python
import cellpy
cellpy.print_instruments()      # your loader appears under "installed by other packages"
```

Discovery is lazy and failure-tolerant: a plugin that cannot be imported is
reported as a warning and skipped, it does not stop cellpy from working. A
plugin that loads but does not satisfy the contract is rejected when it is
registered, with a message naming what is missing — rather than failing later,
mid-load, with something obscure.

## Proving it conforms

cellpy ships the conformance kit it uses on its own loaders:

```python
from pathlib import Path
from cellpy.readers.instruments.testing import check_loader

def test_my_loader_conforms():
    check_loader(AwesomeCyclerLoader, Path("tests/data/sample.awe"))
```

It checks the return shape, the frame schema and dtypes, the units, that your
draft metadata carries no provenance, that `can_load()` is fast enough to be
called during routing, and that two loads of the same file agree.

Commit a small real sample file as the fixture — a loader test with a
synthesised file mostly tests the synthesiser.

## Optional capabilities

A loader can offer more than `load()`. cellpy checks for these by shape
(`typing.Protocol`), so you only add the methods:

- **`load_since(source, marker)`** (`SupportsIncrementalLoad`): return only
  the rows added since the last read. `c.update()` uses it for live tests.
  See `maccor_txt`, `neware_txt` or `arbin_res` for examples.
- **`chunked_reader(chunk_rows)`** (`SupportsChunkedRead`, a classmethod):
  stream one huge file in chunks (`pec_csv`).
- **`parse(source)` / `declarations()`**: the two halves of `load()` exposed
  on their own. Streaming builds and `append_raw` use them when present.

A few class attributes are read by the framework when present (not part of
the contract):

- `raw_limits`: resolution limits for the step table (a dict; cellpy's
  defaults are used otherwise).
- `raw_units`: the units before any file is read.
- `is_db = True`: the source is a database key, not a file (no path
  handling; see `arbin_sql`). `source_label(source, result)` can then give the
  text stored as `loaded_from`.
- A `keep_passthrough` keyword in `__init__`: cellpy passes `True` so columns
  without a native name (the `date_time` shim, vendor extras) stay on the raw
  frame of a cell. The conformance kit uses the default (`False`).

### Configuration-driven text formats

For delimited text exports, cellpy's own `ConfigTxtLoader`
(`cellpy.readers.instruments.config_txt`) reads a configuration module
(formatters, renaming dict, units, limits, states) and does the rest,
including delimiter detection and `load_since`. `maccor_txt` is the whole
example:

```python
from cellpy.readers.instruments.config_txt import ConfigTxtLoader


class MaccorTxtLoader(ConfigTxtLoader):
    name = "maccor_txt"
    instrument = "maccor"
    supported_suffixes = (".txt",)
    supported_models = {"ONE": "maccor_txt_one", "TWO": "maccor_txt_two"}
    default_model = "ONE"
```

The models name modules in `cellpy.readers.instruments.configurations`.

## Status

Since cellpy 2.4 every built-in loader is a contract loader like the ones
above. The old base classes (`AtomicLoad`, `BaseLoader`, `AutoLoader`,
`TxtLoader`) and the `processors.pre_processors` / `processors.post_processors`
modules are deprecated in 2.4 and removed in 2.6: subclassing one of the
classes, or importing one of the modules, gives a `DeprecationWarning`.
Write new loaders against this contract, and move vendor clean-up into
`parse()` or a `hooks` post hook.

## Harmonize / declaration notes (2.0)

These matter if your loader goes through `harmonize(parse())` (the default
single-file raw path when `Reader.use_harmonized_raw` is true):

- **Empty-column cast:** if casting a declared column to its schema dtype would
  null **every** row, `harmonize()` **raises** instead of returning an all-null
  column. Partial loss still warns and coerces to null (legacy
  `pd.to_numeric(errors="coerce")` shape). Point declarations at the right
  vendor column / dtype, or convert first.
- **`LoaderDeclarations.duration_columns`:** use for vendors that write elapsed
  times as strings (`"00:01:00"`, `"0d 00:01:00.00"`). Shipped configurations
  derive this from their `convert_*_to_timedelta` flags; out-of-tree loaders
  should set it explicitly when needed.
- **Deliberate drops:** undeclared vendor columns are dropped with a one-shot
  warning. Silence intentional discards via `LoaderDeclarations.dropped`.

End-user migration notes live in
[`migration_v1_to_v2.md`](../getting_started/migration_v1_to_v2.md).
